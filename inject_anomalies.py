#!/usr/bin/env python3
"""
Suntik anomali sintetis + hard-normal ke data PZEM (pzem.csv) untuk benchmark
Isolation Forest pada penggunaan listrik kos 900 VA.

Ide utama "paket serius":
- Sebagian event adalah pemakaian alat yang WAJAR (label 0), misalnya masak nasi
  sore, setrika normal, hair dryer pagi, dan TV/laptop malam.
- Sebagian event adalah kejadian TIDAK WAJAR (label 1), dan hanya bisa
  dibedakan dari konteks: durasi kegalan, jam tidak wajar, atau beban simultan
  yang mendekati trip MCB. Bukan sekadar "ada daya besar".

Realisme bentuk sinyal:
- Setrika dimodelkan dengan siklus termostat (nyala-mati), bukan kotak rata.
- Magicom punya fase masak lalu fase warm dengan daya jauh lebih kecil.
- Beban simultan = magicom konstan + setrika yang bersiklus.
- Ada anomali berdaya rendah (low heat / fase warm) supaya ambang daya saja
  tidak cukup.

Dengan begitu, model tidak bisa menebak anomali hanya dari ambang daya.

Konsistensi fisik tetap dijaga:
    P = V * I * PF
    V turun sedikit saat arus naik (drop tegangan kabel)
    energi kumulatif ikut naik sesuai tambahan daya
    arus dibatasi agar tetap aman untuk MCB 4 A (900 VA)

Keluaran:
    - CSV dataset (default: pzem_anomaly.csv)
    - CSV label + metadata event (default: pzem_labels.csv)

Pemakaian:
    python3 server/inject_anomalies.py
    python3 server/inject_anomalies.py --ratio 0.02 --seed 42
    python3 server/inject_anomalies.py --input pzem.csv --output lain.csv
"""
import argparse
import csv
import os
import random
from datetime import datetime

HEADER = [
    "id", "waktu", "tegangan_v", "arus_a",
    "daya_w", "energi_kwh", "frekuensi_hz", "pf",
]
COL = {name: i for i, name in enumerate(HEADER)}
DECIMALS = {
    "tegangan_v": 1,
    "arus_a": 3,
    "daya_w": 1,
    "energi_kwh": 3,
    "frekuensi_hz": 1,
    "pf": 2,
}

# Baris dengan glitch energi alami (energi sempat turun). Jangan diinjeksi.
NATURAL_GLITCH_IDS = {12886, 12887, 12888}

# Batas arus agar aman untuk MCB 4 A (900 VA). 3,8 A ~ 95% dari batas.
MAX_CURRENT = 3.8
# Jarak minimum antar event (sampel). 60 sampel = 10 menit.
EVENT_GAP = 60
# Durasi minimum event anomali: 24 sampel = 4 menit.
MIN_ANOMALY_DURATION = 24

# Definisi setiap jenis event: peran, profil beban, rentang daya, PF, jam, label.
# Profil: constant, thermostat, magicom, combo.
EVENT_TYPES = {
    # --- anomali kontekstual (label 1) ---
    "forgot_iron": {
        "role": "anomaly",
        "profile": "thermostat",
        "power": (240.0, 300.0),
        "duty": (0.55, 0.75),
        "pf": (0.95, 1.00),
        "windows": [(20, 23)],
        "label": "Setrika lupa dimatikan, pemanasan rendah (durasi panjang)",
        "max_per_day": 1,
    },
    "night_iron": {
        "role": "anomaly",
        "profile": "thermostat",
        "power": (220.0, 290.0),
        "duty": (0.55, 0.75),
        "pf": (0.95, 1.00),
        "windows": [(1, 3)],
        "label": "Setrika jam 2 pagi, pemanasan rendah",
        "max_per_day": 1,
    },
    "simultaneous_overload": {
        "role": "anomaly",
        "profile": "combo",
        "magicom_power": (390.0, 450.0),
        "iron_power": (340.0, 400.0),
        "iron_duty": (0.60, 0.80),
        "pf": (0.96, 0.99),
        "windows": [(17, 21)],
        "label": "Setrika + magicom bersamaan (arus ~3,8 A)",
        "max_per_day": 1,
    },
    "night_magicom": {
        "role": "anomaly",
        "profile": "magicom",
        "power": (350.0, 480.0),
        "warm_power": (40.0, 80.0),
        "cook_fraction": 0.40,
        "pf": (0.95, 1.00),
        "warm_pf": (0.90, 0.98),
        "windows": [(2, 5)],
        "label": "Masak nasi jam 3 pagi lalu dibiarkan warm",
        "max_per_day": 1,
    },
    # --- hard normal: pemakaian wajar, label 0 ---
    "normal_tv": {
        "role": "normal",
        "profile": "constant",
        "power": (50.0, 70.0),
        "pf": (0.95, 1.00),
        "windows": [(18, 23)],
        "label": "TV/laptop malam (normal)",
        "max_per_day": 1,
    },
    "normal_magicom": {
        "role": "normal",
        "profile": "magicom",
        "power": (350.0, 480.0),
        "warm_power": (40.0, 80.0),
        "cook_fraction": 0.72,
        "pf": (0.95, 1.00),
        "warm_pf": (0.90, 0.98),
        "windows": [(17, 20)],
        "label": "Masak nasi sore (normal, ada fase warm)",
        "max_per_day": 1,
    },
    "normal_iron": {
        "role": "normal",
        "profile": "thermostat",
        "power": (300.0, 400.0),
        "duty": (0.55, 0.75),
        "pf": (0.95, 1.00),
        "windows": [(19, 22)],
        "label": "Setrika normal (siklus termostat)",
        "max_per_day": 1,
    },
    "normal_hair_dryer": {
        "role": "normal",
        "profile": "constant",
        "power": (450.0, 550.0),
        "pf": (0.90, 0.98),
        "windows": [(6, 9)],
        "label": "Hair dryer pagi (normal)",
        "max_per_day": 1,
    },
    "normal_heavy_combo": {
        "role": "normal",
        "profile": "combo",
        "magicom_power": (330.0, 370.0),
        "iron_power": (280.0, 330.0),
        "iron_duty": (0.55, 0.75),
        "pf": (0.95, 0.99),
        "windows": [(16, 18)],
        "label": "Setrika + magicom bersamaan (normal, bukan near-trip)",
        "max_per_day": 1,
    },
}

# Pola event anomali: (jenis, durasi dalam sampel). Total = 312 baris (2%).
ANOMALY_PATTERN = [
    ("forgot_iron", 96),            # 16 menit - low heat, anomali durasi
    ("night_magicom", 120),         # 20 menit - 8 menit masak + 12 menit warm
    ("simultaneous_overload", 24),  # 4 menit  - near trip (~3,8 A)
    ("simultaneous_overload", 24),  # 4 menit  - near trip (~3,8 A)
    ("night_iron", 48),             # 8 menit  - low heat, jam 2 pagi
]

# Hard normal: pemakaian wajar berdaya tinggi sebagai confounder (label 0).
NORMAL_PATTERN = [
    ("normal_tv", 540),             # 90 menit
    ("normal_tv", 540),             # 90 menit
    ("normal_magicom", 108),        # 18 menit
    ("normal_magicom", 108),        # 18 menit
    ("normal_iron", 36),            # 6 menit
    ("normal_iron", 36),            # 6 menit
    ("normal_hair_dryer", 30),      # 5 menit
    ("normal_hair_dryer", 30),      # 5 menit
    ("normal_heavy_combo", 36),     # 6 menit - pembanding near-trip
    ("normal_heavy_combo", 36),     # 6 menit - pembanding near-trip
]


def fmt(value, decimals):
    return format(value, ".%df" % decimals).replace(".", ",")


def parse_num(text):
    text = text.strip()
    if not text:
        return None
    return float(text.replace(",", "."))


def load_rows(path):
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";")
        header = next(reader)
        if header != HEADER:
            raise ValueError("Header tidak sesuai: %r" % (header,))
        for raw in reader:
            if not raw or not any(cell.strip() for cell in raw):
                continue
            if len(raw) != len(HEADER):
                raise ValueError("Jumlah kolom tidak sesuai: %r" % (raw,))
            rows.append({
                "raw": list(raw),
                "id": int(raw[COL["id"]]),
                "dt": datetime.fromisoformat(raw[COL["waktu"]]),
                "v": parse_num(raw[COL["tegangan_v"]]),
                "i": parse_num(raw[COL["arus_a"]]),
                "p": parse_num(raw[COL["daya_w"]]),
                "e": parse_num(raw[COL["energi_kwh"]]),
                "f": parse_num(raw[COL["frekuensi_hz"]]),
                "pf": parse_num(raw[COL["pf"]]),
                "mods": {},
                "de": 0.0,
                "event_type": None,
                "event_id": None,
                "event_role": None,
                "power_add": 0.0,
            })
    # Jarak waktu dari baris sebelumnya, dipakai untuk menghitung energi.
    for idx, row in enumerate(rows):
        if idx == 0:
            row["dt_s"] = 10.0
        else:
            delta = (row["dt"] - rows[idx - 1]["dt"]).total_seconds()
            row["dt_s"] = delta if 0.0 <= delta <= 300.0 else 10.0
    return rows


def in_windows(hour, windows):
    if not windows:
        return True
    for start, end in windows:
        if start <= end:
            if start <= hour < end:
                return True
        elif hour >= start or hour < end:
            return True
    return False


def find_start(rows, duration, windows, occupied, rng, day):
    """Cari awal event di hari tertentu tanpa melanggar window jam."""
    count = len(rows)
    candidates = []
    last_start = count - duration
    for start in range(0, last_start + 1):
        if rows[start]["dt"].date() != day:
            continue
        if rows[start + duration - 1]["dt"].date() != day:
            continue
        hour = rows[start]["dt"].hour + rows[start]["dt"].minute / 60.0
        if not in_windows(hour, windows):
            continue
        low = max(0, start - EVENT_GAP)
        high = min(count - 1, start + duration - 1 + EVENT_GAP)
        if any(occupied[j] for j in range(low, high + 1)):
            continue
        candidates.append(start)
    if not candidates:
        return None
    return rng.choice(candidates)


def place_specs(rows, specs, occupied, rng):
    """Tempatkan daftar (jenis, durasi) ke hari yang paling sedikit terpakai."""
    day_rows = {}
    for row in rows:
        day = row["dt"].date()
        day_rows[day] = day_rows.get(day, 0) + 1
    day_used = {day: 0 for day in day_rows}
    used_by_type = {}
    placed = []

    for atype, duration in specs:
        meta = EVENT_TYPES[atype]
        ordered_days = sorted(
            day_rows,
            key=lambda day: (day_used[day] + duration) / float(day_rows[day]),
        )
        chosen = None
        for day in ordered_days:
            key = (day, atype)
            if used_by_type.get(key, 0) >= meta["max_per_day"]:
                continue
            start = find_start(rows, duration, meta["windows"], occupied, rng, day)
            if start is not None:
                chosen = (day, start)
                break
        if chosen is None:
            raise RuntimeError(
                "Tidak ada slot untuk %s (%d baris). Longgarkan window atau "
                "kurangi durasi." % (atype, duration)
            )
        day, start = chosen
        for j in range(start, start + duration):
            occupied[j] = True
        day_used[day] += duration
        used_by_type[(day, atype)] = used_by_type.get((day, atype), 0) + 1
        placed.append({
            "type": atype,
            "role": meta["role"],
            "start": start,
            "duration": duration,
        })
    return placed


def build_anomaly_specs(target):
    """Sesuaikan pola anomali agar total baris pas dengan target."""
    if target < MIN_ANOMALY_DURATION:
        raise ValueError(
            "Ratio terlalu kecil: minimal %d baris anomali." % MIN_ANOMALY_DURATION
        )
    specs = list(ANOMALY_PATTERN)
    total = sum(duration for _, duration in specs)
    if total == target:
        return specs

    if total < target:
        # Tambah durasi ke event terpanjang (setrika lupa).
        specs[0] = (specs[0][0], specs[0][1] + (target - total))
        return specs

    # Target lebih kecil: potong event terpanjang, jaga durasi minimum.
    excess = total - target
    specs.sort(key=lambda item: item[1], reverse=True)
    for index, (atype, duration) in enumerate(specs):
        reduce = min(excess, duration - MIN_ANOMALY_DURATION)
        specs[index] = (atype, duration - reduce)
        excess -= reduce
        if excess == 0:
            break
    if excess > 0:
        raise ValueError("Ratio terlalu kecil untuk pola anomali saat ini.")
    return specs


def build_events(rows, ratio, rng):
    target = int(round(len(rows) * ratio))
    anomaly_specs = build_anomaly_specs(target)
    # Anomali ditempatkan lebih dulu agar window sempitnya terpenuhi.
    anomaly_specs.sort(key=lambda item: item[1], reverse=True)
    normal_specs = sorted(NORMAL_PATTERN, key=lambda item: item[1], reverse=True)

    occupied = [False] * len(rows)
    for idx, row in enumerate(rows):
        if row["id"] in NATURAL_GLITCH_IDS:
            for j in range(max(0, idx - 2), min(len(rows), idx + 3)):
                occupied[j] = True

    placed = place_specs(rows, anomaly_specs, occupied, rng)
    placed += place_specs(rows, normal_specs, occupied, rng)

    # ID dibuat urut kronologis, terpisah antara anomali (E) dan normal (N).
    placed.sort(key=lambda item: item["start"])
    counters = {"anomaly": 0, "normal": 0}
    for event in placed:
        counters[event["role"]] += 1
        prefix = "E" if event["role"] == "anomaly" else "N"
        event["event_id"] = "%s%03d" % (prefix, counters[event["role"]])
    return placed


def thermostat_pattern(duration, duty, rng):
    """Pola nyala-mati termostat: periode 40-70 detik, duty cycle acak."""
    pattern = []
    while len(pattern) < duration:
        period = rng.randint(4, 7)
        on = int(round(period * rng.uniform(*duty)))
        on = max(1, min(period - 1, on))
        pattern.extend([True] * on + [False] * (period - on))
    return pattern[:duration]


def build_load_profile(meta, duration, rng):
    """Hasilkan daftar (tambahan_daya_W, PF) per sampel sesuai profil beban."""
    profile = meta.get("profile", "constant")
    pf_low, pf_high = meta["pf"]
    base_pf = rng.uniform(pf_low, pf_high)
    series = []

    if profile == "constant":
        base = rng.uniform(*meta["power"])
        for _ in range(duration):
            series.append((
                base * rng.uniform(0.95, 1.05),
                min(1.00, max(0.85, base_pf + rng.uniform(-0.02, 0.02))),
            ))
    elif profile == "thermostat":
        base = rng.uniform(*meta["power"])
        for on in thermostat_pattern(duration, meta["duty"], rng):
            if on:
                series.append((
                    base * rng.uniform(0.95, 1.05),
                    min(1.00, max(0.85, base_pf + rng.uniform(-0.02, 0.02))),
                ))
            else:
                series.append((0.0, base_pf))
    elif profile == "magicom":
        base = rng.uniform(*meta["power"])
        warm = rng.uniform(*meta["warm_power"])
        warm_pf = rng.uniform(*meta.get("warm_pf", meta["pf"]))
        cook_n = int(round(duration * meta["cook_fraction"]))
        cook_n = max(1, min(duration - 1, cook_n))
        for offset in range(duration):
            if offset < cook_n:
                series.append((
                    base * rng.uniform(0.95, 1.05),
                    min(1.00, max(0.85, base_pf + rng.uniform(-0.02, 0.02))),
                ))
            else:
                series.append((
                    warm * rng.uniform(0.90, 1.10),
                    min(1.00, max(0.85, warm_pf + rng.uniform(-0.02, 0.02))),
                ))
    elif profile == "combo":
        magicom = rng.uniform(*meta["magicom_power"])
        iron = rng.uniform(*meta["iron_power"])
        for on in thermostat_pattern(duration, meta["iron_duty"], rng):
            power = magicom * rng.uniform(0.97, 1.03)
            if on:
                power += iron * rng.uniform(0.95, 1.05)
            series.append((
                power,
                min(1.00, max(0.85, base_pf + rng.uniform(-0.02, 0.02))),
            ))
    else:
        raise ValueError("Profil beban tidak dikenal: %r" % (profile,))
    return series


def apply_event(rows, event, rng):
    meta = EVENT_TYPES[event["type"]]
    sag_k = rng.uniform(0.8, 1.8)  # V/A, drop tegangan kabel kos
    profile = build_load_profile(meta, event["duration"], rng)

    for offset, (power_add, pf_new) in enumerate(profile):
        row = rows[event["start"] + offset]
        row["event_type"] = event["type"]
        row["event_id"] = event["event_id"]
        row["event_role"] = event["role"]

        if row["v"] is None or row["p"] is None:
            continue
        # Fase off termostat: baris tetap bagian event, tetapi tidak diubah.
        if power_add <= 0.05:
            row["power_add"] = 0.0
            continue

        power_total = row["p"] + power_add
        pf_new = min(1.00, max(0.85, pf_new))

        v0 = row["v"]
        i0 = row["i"] if row["i"] is not None else 0.0
        v_new = v0
        i_new = i0
        for _ in range(12):
            i_new = power_total / (max(v_new, 1e-6) * pf_new)
            v_next = min(v0, max(190.0, v0 - sag_k * (i_new - i0)))
            if abs(v_next - v_new) < 1e-7:
                v_new = v_next
                break
            v_new = v_next

        # Batasi arus agar tetap aman untuk MCB 4 A.
        if i_new > MAX_CURRENT:
            i_new = MAX_CURRENT
            v_new = min(v0, max(190.0, v0 - sag_k * (i_new - i0)))
            power_total = v_new * i_new * pf_new

        power_display = round(power_total, 1)
        voltage_display = round(v_new, 1)
        pf_display = round(pf_new, 2)
        current_display = round(power_display / (voltage_display * pf_display), 3)
        if current_display > MAX_CURRENT:
            current_display = MAX_CURRENT
            power_display = round(voltage_display * current_display * pf_display, 1)

        row["mods"]["tegangan_v"] = fmt(voltage_display, DECIMALS["tegangan_v"])
        row["mods"]["arus_a"] = fmt(current_display, DECIMALS["arus_a"])
        row["mods"]["daya_w"] = fmt(power_display, DECIMALS["daya_w"])
        row["mods"]["pf"] = fmt(pf_display, DECIMALS["pf"])
        row["de"] = (power_display - row["p"]) * row["dt_s"] / 3600000.0
        row["power_add"] = power_display - row["p"]


def write_output(rows, path):
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\n")
        writer.writerow(HEADER)
        offset = 0.0
        for row in rows:
            offset += row["de"]
            fields = list(row["raw"])
            for name, value in row["mods"].items():
                fields[COL[name]] = value
            if row["e"] is not None:
                fields[COL["energi_kwh"]] = fmt(
                    round(row["e"] + offset, 3), DECIMALS["energi_kwh"]
                )
            writer.writerow(fields)


def write_labels(rows, path):
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\n")
        writer.writerow([
            "id", "label", "event_type", "event_id", "event_role", "power_add_w",
        ])
        for row in rows:
            if row["event_role"] == "anomaly":
                writer.writerow([
                    row["id"], 1, row["event_type"], row["event_id"],
                    "anomaly", fmt(row["power_add"], 1),
                ])
            elif row["event_role"] == "normal":
                writer.writerow([
                    row["id"], 0, row["event_type"], row["event_id"],
                    "normal", fmt(row["power_add"], 1),
                ])
            else:
                writer.writerow([row["id"], 0, "", "", "", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parser.add_argument("--input", default=os.path.join(base_dir, "pzem.csv"))
    parser.add_argument("--output", default=os.path.join(base_dir, "pzem_anomaly.csv"))
    parser.add_argument("--labels", default=os.path.join(base_dir, "pzem_labels.csv"))
    parser.add_argument("--ratio", type=float, default=0.02)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    rows = load_rows(args.input)
    events = build_events(rows, args.ratio, rng)
    for event in events:
        apply_event(rows, event, rng)
    write_output(rows, args.output)
    write_labels(rows, args.labels)

    anomaly_rows = sum(1 for row in rows if row["event_role"] == "anomaly")
    normal_rows = sum(1 for row in rows if row["event_role"] == "normal")
    anomaly_events = [event for event in events if event["role"] == "anomaly"]
    normal_events = [event for event in events if event["role"] == "normal"]

    print("Input           : %s (%d baris)" % (args.input, len(rows)))
    print("Output          : %s" % args.output)
    print("Labels          : %s" % args.labels)
    print("Anomali         : %d baris (%.3f%%)" % (
        anomaly_rows, 100.0 * anomaly_rows / len(rows)))
    print("Hard normal     : %d baris (%d event)" % (normal_rows, len(normal_events)))
    print("Event anomali   : %d" % len(anomaly_events))
    print()
    print("Rincian anomali:")
    counts = {}
    for row in rows:
        if row["event_role"] == "anomaly":
            counts[row["event_type"]] = counts.get(row["event_type"], 0) + 1
    for atype in sorted(counts):
        print("  %-24s %3d baris  (%s)" % (
            atype, counts[atype], EVENT_TYPES[atype]["label"]))
    print()
    print("Rincian hard normal:")
    counts = {}
    for row in rows:
        if row["event_role"] == "normal":
            counts[row["event_type"]] = counts.get(row["event_type"], 0) + 1
    for atype in sorted(counts):
        print("  %-24s %3d baris  (%s)" % (
            atype, counts[atype], EVENT_TYPES[atype]["label"]))


if __name__ == "__main__":
    main()
