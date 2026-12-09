# Model deteksi anomali (WattsEra)

Pipeline: **KMeans (k=3) + Isolation Forest per-cluster** (scikit-learn), dilatih di `DETEKSIANOMALI.ipynb`.

## Fitur (urutan terkunci)
`tegangan_v, arus_a, daya_w, energi_kwh, frekuensi_hz, pf`  
Mapping dari collector: `voltage, current, power, energy, frequency, pf`.

## Artefak
- `anomaly_model.joblib` — scaler, kmeans, model IF per cluster, profil cluster, kuantil, metadata.
- `inference.py` — modul inferensi (load sekali, panggil `score_reading()` per bacaan). Dipakai collector (opsi B).
- `score.py` — CLI untuk skor satu bacaan / JSONL / batch CSV (backfill).
- `reference_predictions.csv`, `golden_cases.csv` — referensi paritas vs notebook.

## Regenerasi artefak
```bash
python model/export_model.py   # (atau jalankan sel export) -> menghasilkan anomaly_model.joblib
python /tmp/test_parity.py     # verifikasi paritas dengan reference_predictions.csv
```

## Cara pakai di collector (opsi B, scoring saat ingest)
```python
from model.inference import AnomalyModel
model = AnomalyModel("/path/to/model/anomaly_model.joblib")  # load sekali saat start

# saat POST /api/data masuk:
result = model.score_reading({
    "voltage": 220.1, "current": 0.5, "power": 110.0,
    "energy": 1.234, "frequency": 50.0, "pf": 0.92,
})
# simpan result bersama baris; kembalikan sebagai field `anomaly` di GET /api/data
```

Contoh output:
```json
{"is_anomaly": true, "anomaly_score": -0.61, "decision_score": -0.02,
 "cluster": 1, "load_profile": "Medium Load",
 "reasons": ["power_above_cluster_mean"],
 "recommendation": "Periksa beban listrik ...", "model_version": "wattsera-ad-v1"}
```

## Catatan penting
- `energi_kwh` diperlakukan **apa adanya (register kumulatif)**, konsisten dengan data latih. Jika definisi fitur berubah, model harus dilatih ulang.
- `contamination=0.02` per cluster => model secara desain menandai ~2% data per cluster sebagai anomali; hasil adalah **indikasi untuk diverifikasi**, bukan kepastian gangguan.
- Rekomendasi hanya muncul ketika `is_anomaly == true` (berbasis hasil model + deviasi terhadap profil cluster/kuantil model).
