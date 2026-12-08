#!/usr/bin/env python3
"""
Validasi hasil injeksi: pzem.csv asli vs pzem_anomaly.csv + pzem_labels.csv.

Yang dicek:
- jumlah baris, id, waktu, dan frekuensi tidak berubah
- baris normal biasa tidak berubah
- baris event (anomali maupun hard-normal) konsisten: P ~= V * I * PF
- fase off termostat boleh tidak menambah daya, tetapi event tetap menambah daya
- event anomali minimal 4 menit dan berada di jam yang wajar
- anomali low-power rata-rata di bawah 370 W
- simultan near-trip mencapai arus minimal 3,5 A
- arus tidak melebihi batas MCB 4 A (900 VA)
- energi kumulatif tetap konsisten dan monoton (kecuali glitch alami id 12887)
- jumlah label anomali sama dengan target rasio
- hard-normal berlabel 0, anomali berlabel 1
- tidak ada event yang menimpa glitch alami

Pemakaian:
    python3 server/validate_pzem.py
"""
import argparse
import csv
import os
from datetime import datetime

HEADER = [
    "id", "waktu", "tegangan_v", "arus_a",
    "daya_w", "energi_kwh", "frekuensi_hz", "pf",
]
COL = {name: i for i, name in enumerate(HEADER)}
LABEL_HEADER = [
    "id", "label", "event_type", "event_id", "event_role", "power_add_w",
]
NATURAL_GLITCH_IDS = {12887}
MAX_CURRENT = 4.0
MIN_EVENT_DURATION = 24  # 4 menit @10 detik

ANOMALY_WINDOWS = {
    "forgot_iron": [(20, 23)],
    "night_iron": [(1, 3)],
    "simultaneous_overload": [(17, 21)],
    "night_magicom": [(2, 5)],
}
# Anomali ini harus tetap "low power" secara rata-rata, bukan lewat ambang daya.
LOW_POWER_ANOMALY_TYPES = {"forgot_iron", "night_iron", "night_magicom"}
LOW_POWER_LIMIT = 370.0
# Simultan harus benar-benar mendekati trip MCB 4 A.
NEAR_TRIP_MIN_CURRENT = 3.5
NEAR_TRIP_MIN_POWER = 700.0


def parse_num(text):
    text = text.strip()
    if not text:
        return None
    return float(text.replace(",", "."))


def load_csv(path):
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";")
        header = next(reader)
        if header != HEADER:
            raise ValueError("%s: header tidak sesuai" % path)
        for raw in reader:
            if not raw or not any(cell.strip() for cell in raw):
                continue
            rows.append({
                "raw": raw,
                "id": int(raw[COL["id"]]),
                "waktu": raw[COL["waktu"]],
                "v": parse_num(raw[COL["tegangan_v"]]),
                "i": parse_num(raw[COL["arus_a"]]),
                "p": parse_num(raw[COL["daya_w"]]),
                "e": parse_num(raw[COL["energi_kwh"]]),
                "f": parse_num(raw[COL["frekuensi_hz"]]),
                "pf": parse_num(raw[COL["pf"]]),
            })
    for idx, row in enumerate(rows):
        if idx == 0:
            row["dt_s"] = 10.0
        else:
            delta = (datetime.fromisoformat(row["waktu"])
                     - datetime.fromisoformat(rows[idx - 1]["waktu"])).total_seconds()
            row["dt_s"] = delta if 0.0 <= delta <= 300.0 else 10.0
    return rows


def load_labels(path):
    labels = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        if reader.fieldnames != LABEL_HEADER:
            raise ValueError(
                "%s: header label tidak sesuai: %r" % (path, reader.fieldnames)
            )
        for row in reader:
            labels[int(row["id"])] = {
                "label": int(row["label"]),
                "type": row["event_type"],
                "event": row["event_id"],
                "role": row["event_role"],
                "power_add": parse_num(row["power_add_w"]),
            }
    return labels


def fmt_num(value, digits=3):
    if value is None:
        return "-"
    return ("%%.%df" % digits) % value


def describe(values):
    values = [value for value in values if value is not None]
    if not values:
        return "n=0"
    ordered = sorted(values)
    mid = ordered[len(ordered) // 2]
    return "min=%s median=%s max=%s" % (
        fmt_num(min(values)), fmt_num(mid), fmt_num(max(values))
    )


def hour_in_windows(hour, windows):
    for start, end in windows:
        if start <= end:
            if start <= hour < end:
                return True
        elif hour >= start or hour < end:
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parser.add_argument("--original", default=os.path.join(base_dir, "pzem.csv"))
    parser.add_argument("--anomaly", default=os.path.join(base_dir, "pzem_anomaly.csv"))
    parser.add_argument("--labels", default=os.path.join(base_dir, "pzem_labels.csv"))
    parser.add_argument("--ratio", type=float, default=0.02)
    args = parser.parse_args()

    original = load_csv(args.original)
    anomaly = load_csv(args.anomaly)
    labels = load_labels(args.labels)
    errors = []
    warnings = []

    if len(original) != len(anomaly):
        errors.append("Jumlah baris berubah: %d -> %d" % (len(original), len(anomaly)))
        print("GAGAL: %s" % errors[-1])
        return 1

    for idx, (old, new) in enumerate(zip(original, anomaly)):
        label = labels.get(new["id"])
        if label is None:
            errors.append("id %d tidak ada di file label" % new["id"])
            continue

        if old["id"] != new["id"]:
            errors.append("id baris %d berubah: %d -> %d" % (idx + 1, old["id"], new["id"]))
        if old["waktu"] != new["waktu"]:
            errors.append("waktu id %d berubah" % new["id"])
        if old["f"] != new["f"]:
            errors.append("frekuensi id %d berubah" % new["id"])

        modified = label["role"] in ("anomaly", "normal")
        if old["id"] in NATURAL_GLITCH_IDS and modified:
            errors.append("glitch alami id %d ikut diinjeksi" % new["id"])

        if not modified:
            for key in ("v", "i", "p", "pf"):
                if old[key] != new[key]:
                    errors.append(
                        "baris normal id %d kolom %s berubah: %r -> %r"
                        % (new["id"], key, old[key], new[key])
                    )
                    break
        else:
            if label["type"] == "" or label["event"] == "":
                errors.append("id %d event tanpa tipe/event_id" % new["id"])
            if new["p"] is None or new["v"] is None or new["i"] is None or new["pf"] is None:
                errors.append("id %d event punya nilai kosong" % new["id"])
                continue
            actual_add = new["p"] - (old["p"] or 0.0)
            if label["power_add"] is not None:
                if abs(actual_add - label["power_add"]) > 0.15:
                    errors.append(
                        "id %d power_add tidak sesuai: label=%.2f aktual=%.2f"
                        % (new["id"], label["power_add"], actual_add)
                    )
            # Fase off termostat: baris tetap bagian event, tetapi tidak diubah.
            if actual_add <= 0.05:
                for key in ("v", "i", "p", "pf"):
                    if old[key] != new[key]:
                        errors.append(
                            "id %d fase off termostat berubah kolom %s"
                            % (new["id"], key)
                        )
                        break
                continue
            product = new["v"] * new["i"] * new["pf"]
            tolerance = max(0.5, 0.02 * new["p"])
            if abs(product - new["p"]) > tolerance:
                errors.append(
                    "id %d P tidak konsisten: P=%.3f V*I*PF=%.3f"
                    % (new["id"], new["p"], product)
                )
            if new["i"] > MAX_CURRENT:
                errors.append(
                    "id %d arus %.3f A melebihi batas %.1f A"
                    % (new["id"], new["i"], MAX_CURRENT)
                )

    # Energi kumulatif harus ikut bergeser sebesar integral tambahan daya.
    cumulative_delta = 0.0
    for idx, (old, new) in enumerate(zip(original, anomaly)):
        if idx > 0:
            delta_power = (new["p"] or 0.0) - (old["p"] or 0.0)
            if delta_power > 0:
                cumulative_delta += delta_power * old["dt_s"] / 3600000.0
        if old["e"] is None or new["e"] is None:
            continue
        expected = old["e"] + cumulative_delta
        if abs(expected - new["e"]) > 0.0021:
            errors.append(
                "id %d energi tidak sesuai: file=%.3f harapan=%.3f"
                % (new["id"], new["e"], expected)
            )
        if idx > 0 and new["e"] < original[idx - 1]["e"] - 1e-9:
            if new["id"] not in NATURAL_GLITCH_IDS:
                errors.append(
                    "energi turun di id %d: %.3f -> %.3f"
                    % (new["id"], original[idx - 1]["e"], new["e"])
                )

    expected_count = int(round(len(original) * args.ratio))
    actual_count = sum(1 for item in labels.values() if item["label"] == 1)
    normal_event_count = sum(
        1 for item in labels.values() if item["role"] == "normal"
    )
    if actual_count != expected_count:
        errors.append("Jumlah anomali %d, seharusnya %d" % (actual_count, expected_count))
    if set(labels) != {row["id"] for row in original}:
        errors.append("File label tidak memuat semua id")

    # Kumpulkan event (anomali + hard normal).
    events = {}
    id_to_row = {row["id"]: row for row in anomaly}
    original_by_id = {row["id"]: row for row in original}
    for row in anomaly:
        label = labels[row["id"]]
        if label["role"] not in ("anomaly", "normal") or not label["event"]:
            continue
        key = (label["role"], label["event"])
        event = events.setdefault(key, {
            "role": label["role"],
            "type": label["type"],
            "event_id": label["event"],
            "ids": [],
        })
        if event["type"] != label["type"]:
            errors.append(
                "Event %s punya tipe campur: %s vs %s"
                % (label["event"], event["type"], label["type"])
            )
        if label["role"] == "anomaly" and label["label"] != 1:
            errors.append("Event anomali %s berisi label 0" % label["event"])
        if label["role"] == "normal" and label["label"] != 0:
            errors.append("Hard-normal %s berisi label 1" % label["event"])
        event["ids"].append(row["id"])

    for key, event in events.items():
        role, event_id = key
        ids = sorted(event["ids"])
        event["start_id"] = ids[0]
        event["end_id"] = ids[-1]
        event["count"] = len(ids)
        event["start_row"] = id_to_row[ids[0]]
        event["end_row"] = id_to_row[ids[-1]]
        if ids != list(range(ids[0], ids[0] + len(ids))):
            errors.append("Event %s tidak kontigu" % event_id)
        if role == "anomaly":
            if len(ids) < MIN_EVENT_DURATION:
                errors.append(
                    "Event anomali %s terlalu pendek: %d baris" % (event_id, len(ids))
                )
            windows = ANOMALY_WINDOWS.get(event["type"])
            if windows:
                hour = event["start_row"]["waktu"][11:13]
                hour = int(hour) + int(event["start_row"]["waktu"][14:16]) / 60.0
                if not hour_in_windows(hour, windows):
                    errors.append(
                        "Event anomali %s mulai di luar jam wajar (%s)"
                        % (event_id, event["start_row"]["waktu"][11:16])
                    )

        added_values = [
            id_to_row[row_id]["p"] - original_by_id[row_id]["p"]
            for row_id in ids
        ]
        power_values = [id_to_row[row_id]["p"] for row_id in ids]
        current_values = [id_to_row[row_id]["i"] for row_id in ids]
        event["mean_power"] = sum(power_values) / float(len(power_values))
        event["peak_power"] = max(power_values)
        event["peak_current"] = max(current_values)
        event["mean_add"] = sum(added_values) / float(len(added_values))
        event["on_fraction"] = (
            sum(1 for value in added_values if value > 10.0) / float(len(added_values))
        )

        if max(added_values) <= 1.0:
            errors.append("Event %s tidak menambah daya sama sekali" % event_id)
        if event["mean_add"] < 20.0:
            errors.append(
                "Event %s rata-rata tambahan daya terlalu kecil (%.1f W)"
                % (event_id, event["mean_add"])
            )
        if event["on_fraction"] < 0.2:
            errors.append(
                "Event %s hanya %.0f%% sampel yang menyala"
                % (event_id, 100.0 * event["on_fraction"])
            )
        if role == "anomaly" and event["type"] in LOW_POWER_ANOMALY_TYPES:
            if event["mean_power"] >= LOW_POWER_LIMIT:
                errors.append(
                    "Anomali low-power %s rata-rata %.1f W (harus < %.0f W)"
                    % (event_id, event["mean_power"], LOW_POWER_LIMIT)
                )
        if role == "anomaly" and event["type"] == "simultaneous_overload":
            if (event["peak_current"] < NEAR_TRIP_MIN_CURRENT
                    or event["peak_power"] < NEAR_TRIP_MIN_POWER):
                errors.append(
                    "Simultan %s tidak near-trip: Imax=%.3f A Pmax=%.1f W"
                    % (event_id, event["peak_current"], event["peak_power"])
                )

    sorted_events = sorted(events.values(), key=lambda item: item["start_id"])
    for first, second in zip(sorted_events, sorted_events[1:]):
        if second["start_id"] <= first["end_id"] + 1:
            warnings.append(
                "Event %s dan %s terlalu berdekatan"
                % (first["type"], second["type"])
            )

    anomaly_events = [event for event in sorted_events if event["role"] == "anomaly"]
    normal_events = [event for event in sorted_events if event["role"] == "normal"]

    print("=== RINGKASAN DATASET ===")
    print("Baris asli      : %d" % len(original))
    print("Baris anomali   : %d (%.3f%%)" % (
        actual_count, 100.0 * actual_count / len(original)))
    print("Baris hard norm : %d" % normal_event_count)
    print("Event anomali   : %d" % len(anomaly_events))
    print("Event hard norm : %d" % len(normal_events))
    print()
    print("%-14s %-38s %-38s" % ("Kolom", "SEBELUM", "SESUDAH"))
    for key, name in [
        ("v", "tegangan_v"), ("i", "arus_a"), ("p", "daya_w"),
        ("e", "energi_kwh"), ("f", "frekuensi_hz"), ("pf", "pf"),
    ]:
        print("%-14s %-38s %-38s" % (
            name,
            describe([row[key] for row in original]),
            describe([row[key] for row in anomaly]),
        ))
    print()
    print("=== EVENT ANOMALI (label 1) ===")
    for event in anomaly_events:
        print("%-5s %-24s %4d baris  %s .. %s  Pmax=%s W Pmean=%s W Imax=%s A" % (
            event["event_id"], event["type"], event["count"],
            event["start_row"]["waktu"][:16].replace("T", " "),
            event["end_row"]["waktu"][11:16],
            fmt_num(event["peak_power"], 1),
            fmt_num(event["mean_power"], 1),
            fmt_num(event["peak_current"], 3),
        ))
    print()
    print("=== EVENT NORMAL / HARD NEGATIVE (label 0) ===")
    for event in normal_events:
        print("%-22s %4d baris  %s .. %s  Pmax=%s W Pmean=%s W Imax=%s A" % (
            event["type"], event["count"],
            event["start_row"]["waktu"][:16].replace("T", " "),
            event["end_row"]["waktu"][11:16],
            fmt_num(event["peak_power"], 1),
            fmt_num(event["mean_power"], 1),
            fmt_num(event["peak_current"], 3),
        ))

    if warnings:
        print()
        print("Peringatan:")
        for warning in warnings:
            print("  - %s" % warning)
    print()
    if errors:
        print("HASIL: GAGAL (%d masalah)" % len(errors))
        for error in errors[:30]:
            print("  - %s" % error)
        if len(errors) > 30:
            print("  ... dan %d masalah lain" % (len(errors) - 30))
        return 1
    print("HASIL: LULUS semua pemeriksaan.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
