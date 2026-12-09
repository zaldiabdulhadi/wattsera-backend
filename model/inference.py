"""WattsEra anomaly inference (cluster-specific Isolation Forest).

Drop-in for the collector (option B): load the artifact once at process start,
then call `score_reading()` for each incoming reading.

Model: StandardScaler + KMeans(k=3) + IsolationForest per cluster
(trained on tegangan_v, arus_a, daya_w, energi_kwh, frekuensi_hz, pf).
The warning/recommendation is emitted ONLY when the model flags is_anomaly.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import joblib
import numpy as np

FEATURES = ["tegangan_v", "arus_a", "daya_w", "energi_kwh", "frekuensi_hz", "pf"]
# collector field -> model feature
FIELD_MAP = {
    "voltage": "tegangan_v",
    "current": "arus_a",
    "power": "daya_w",
    "energy": "energi_kwh",
    "frequency": "frekuensi_hz",
    "pf": "pf",
}

DEFAULT_ARTIFACT = os.path.join(os.path.dirname(__file__), "anomaly_model.joblib")


class AnomalyModel:
    def __init__(self, artifact_path: str = DEFAULT_ARTIFACT):
        art = joblib.load(artifact_path)
        self.scaler = art["scaler"]
        self.kmeans = art["kmeans"]
        self.if_models = art["if_models"]  # dict keyed by int cluster id
        self.features: List[str] = list(art["features"])
        meta = art.get("metadata", {})
        self.model_version: str = meta.get("model_version", "unknown")
        self.profile_names: Dict[str, str] = meta.get("profile_names", {})
        self.cluster_profile: Dict[str, Dict[str, float]] = meta.get("cluster_profile", {})
        self.quantiles: Dict[str, float] = meta.get("quantiles", {})
        self.contamination = meta.get("contamination")

    def _vectorize(self, reading: Dict[str, Any]) -> Optional[np.ndarray]:
        values = []
        for feat in self.features:
            # accept either model feature names or collector field names
            if feat in reading:
                raw = reading.get(feat)
            else:
                # reverse lookup from collector field
                raw = None
                for src, dst in FIELD_MAP.items():
                    if dst == feat and src in reading:
                        raw = reading.get(src)
                        break
            if raw is None:
                return None
            try:
                val = float(raw)
            except (TypeError, ValueError):
                return None
            if not np.isfinite(val):
                return None
            values.append(val)
        return np.array([values], dtype=float)

    def _recommendation(self, row: Dict[str, float], cluster_id: int) -> (List[str], str, List[str]):
        reasons: List[str] = []
        notes: List[str] = []
        domain_reasons: List[str] = []  # reasons backed by domain/electrical rules

        profile = self.cluster_profile.get(str(int(cluster_id)), {})
        mean_power = profile.get("daya_w")
        # Only flag power as unusual when it is far above the learned cluster profile (not just above mean).
        if mean_power is not None and row["daya_w"] > max(mean_power * 4, mean_power + 300):
            reasons.append("power_above_cluster_mean")
            domain_reasons.append("power_above_cluster_mean")
            notes.append("Periksa beban listrik dan verifikasi pembacaan daya yang unusually tinggi.")

        if row["arus_a"] == 0 and row["daya_w"] == 0 and row["energi_kwh"] > 0:
            reasons.append("energy_with_zero_load")
            domain_reasons.append("energy_with_zero_load")
            notes.append("Verifikasi pembacaan sensor dan proses pengukuran energi kumulatif.")

        # Low PF is only suspicious under meaningful load; small loads often have poor PF.
        # Kept as a soft note (not a hard domain_reason) so it doesn't by itself turn normal
        # household readings into anomalies; real billing concern is PF < 0.85, but as an anomaly
        # signal we only note clearly poor PF under a meaningful load.
        if row["pf"] < 0.5 and row["daya_w"] > 300:
            reasons.append("low_power_factor")
            notes.append("Faktor daya rendah pada beban cukup besar; periksa beban induktif/kapasitor koreksi.")

        # Use electrical domain bounds (Permen ESDM No. 04/2009: 220V +5%/-10%, 50Hz ±0.5) for voltage/frequency.
        if row["tegangan_v"] < 198 or row["tegangan_v"] > 231:
            reasons.append("voltage_out_of_range")
            domain_reasons.append("voltage_out_of_range")
            notes.append("Tegangan di luar rentang normal (198–231 V). Periksa suplai listrik/perangkat pengukuran.")

        if row["frekuensi_hz"] < 49.5 or row["frekuensi_hz"] > 50.5:
            reasons.append("frequency_out_of_range")
            domain_reasons.append("frequency_out_of_range")
            notes.append("Frekuensi di luar rentang normal (49,5–50,5 Hz). Periksa kualitas suplai listrik.")

        if not notes:
            reasons.append("multivariate_outlier")
            notes.append("Pola pengukuran berbeda dari pola normal yang dipelajari model; verifikasi jika memang ada beban/perilaku baru.")
        # de-duplicate notes while preserving order
        seen = set()
        uniq_notes = []
        for n in notes:
            if n not in seen:
                seen.add(n); uniq_notes.append(n)
        return reasons, " ".join(uniq_notes), domain_reasons

    def score_reading(self, reading: Dict[str, Any]) -> Dict[str, Any]:
        """Score one reading dict. Returns a JSON-serializable result.

        Accepts either collector field names (voltage,current,power,energy,frequency,pf)
        or model feature names (tegangan_v,...).
        """
        x = self._vectorize(reading)
        if x is None:
            return {
                "is_anomaly": None,
                "error": "invalid_or_missing_features",
                "model_version": self.model_version,
            }
        import pandas as _pd
        row = {feat: float(x[0, i]) for i, feat in enumerate(self.features)}

        # No-load / no-power readings are normal (device off / no consumption).
        # PF is undefined at zero current and cumulative energy stays constant, so
        # model rules like low_power_factor/energy_with_zero_load should not flag this.
        if row["daya_w"] <= 0.0 and row["arus_a"] <= 0.0:
            return {
                "is_anomaly": False,
                "anomaly_score": None,
                "decision_score": None,
                "cluster": None,
                "load_profile": "Tanpa Beban",
                "reasons": [],
                "recommendation": None,
                "model_version": self.model_version,
            }

        x_df = _pd.DataFrame(x, columns=self.features)
        x_scaled = self.scaler.transform(x_df)
        cluster_id = int(self.kmeans.predict(x_scaled)[0])
        model = self.if_models.get(cluster_id)
        if model is None:
            # fallback: try string-keyed
            model = self.if_models.get(str(cluster_id))
        if model is None:
            return {
                "is_anomaly": None,
                "error": f"no_model_for_cluster_{cluster_id}",
                "cluster": cluster_id,
                "model_version": self.model_version,
            }
        pred = int(model.predict(x_scaled)[0])  # -1 anomaly, 1 normal
        score = float(model.score_samples(x_scaled)[0])
        decision = float(model.decision_function(x_scaled)[0])
        is_anomaly = pred == -1
        reasons, recommendation, domain_reasons = self._recommendation(row, cluster_id)

        # Suppress model-only outliers that have no domain/electrical rule violation.
        # The dataset-trained model is distribution-sensitive and can flag normal household
        # readings as outliers. Keep such cases as normal but expose a soft note.
        if is_anomaly and not domain_reasons:
            return {
                "is_anomaly": False,
                "anomaly_score": score,
                "decision_score": decision,
                "cluster": cluster_id,
                "load_profile": self.profile_names.get(str(cluster_id), f"Cluster {cluster_id}"),
                "reasons": [],
                "recommendation": None,
                "model_note": "Pola sedikit berbeda dari data latih model, tapi masih dalam batas normal listrik.",
                "model_version": self.model_version,
            }

        # Clear domain rule violations are anomalies even if the ML model did not flag them.
        if (not is_anomaly) and domain_reasons:
            is_anomaly = True

        if not is_anomaly:
            reasons = []
            recommendation = None
        return {
            "is_anomaly": is_anomaly,
            "anomaly_score": score,
            "decision_score": decision,
            "cluster": cluster_id,
            "load_profile": self.profile_names.get(str(cluster_id), f"Cluster {cluster_id}"),
            "reasons": reasons,
            "recommendation": recommendation,
            "model_version": self.model_version,
        }


def load_model(artifact_path: str = DEFAULT_ARTIFACT) -> AnomalyModel:
    return AnomalyModel(artifact_path)
