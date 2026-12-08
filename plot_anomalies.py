#!/usr/bin/env python3
"""
Plot hasil injeksi anomali + hard-normal tanpa dependency eksternal (stdlib).

Menghasilkan:
    - pzem_anomaly.svg   : timeline daya (standalone)
    - pzem_anomaly.html  : timeline daya/tegangan/energi + zoom per event

Pemakaian:
    python3 server/plot_anomalies.py
"""
import argparse
import csv
import html
import os
from datetime import datetime

HEADER = [
    "id", "waktu", "tegangan_v", "arus_a",
    "daya_w", "energi_kwh", "frekuensi_hz", "pf",
]
COL = {name: i for i, name in enumerate(HEADER)}

TYPE_LABEL = {
    "forgot_iron": "Setrika lupa dimatikan, low heat (durasi panjang)",
    "night_iron": "Setrika jam 2 pagi, low heat",
    "simultaneous_overload": "Setrika + magicom bersamaan (arus ~3,8 A)",
    "night_magicom": "Masak nasi jam 3 pagi lalu dibiarkan warm",
    "normal_tv": "TV/laptop malam (normal)",
    "normal_magicom": "Masak nasi sore (normal, ada fase warm)",
    "normal_iron": "Setrika normal (siklus termostat)",
    "normal_hair_dryer": "Hair dryer pagi (normal)",
    "normal_heavy_combo": "Setrika + magicom bersamaan (normal)",
}
COLORS = {
    "power": "#2563eb",
    "voltage": "#7c3aed",
    "energy": "#059669",
    "anomaly": "#dc2626",
    "normal": "#0891b2",
}
FONT = "Arial, Helvetica, sans-serif"


def parse_num(text):
    text = text.strip()
    if not text:
        return None
    return float(text.replace(",", "."))


def load_csv(path):
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";")
        next(reader)
        for raw in reader:
            if not raw or not any(cell.strip() for cell in raw):
                continue
            rows.append({
                "id": int(raw[COL["id"]]),
                "dt": datetime.fromisoformat(raw[COL["waktu"]]),
                "v": parse_num(raw[COL["tegangan_v"]]),
                "i": parse_num(raw[COL["arus_a"]]),
                "p": parse_num(raw[COL["daya_w"]]),
                "e": parse_num(raw[COL["energi_kwh"]]),
                "pf": parse_num(raw[COL["pf"]]),
            })
    return rows


def load_labels(path):
    labels = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        for row in reader:
            labels[int(row["id"])] = {
                "label": int(row["label"]),
                "type": row["event_type"],
                "event": row["event_id"],
                "role": row["event_role"],
            }
    return labels


def fmt_time(dt, with_date=True):
    if with_date:
        return dt.strftime("%d/%m %H:%M")
    return dt.strftime("%H:%M:%S")


def fmt_value(value, digits=1):
    return ("%%.%df" % digits) % value


def esc(text):
    return html.escape(str(text), quote=True)


def nice_ticks(y_min, y_max, count=5):
    span = y_max - y_min
    if span <= 0:
        span = 1.0
    step = span / (count - 1)
    return [y_min + step * i for i in range(count)]


def event_data(labels, index_by_id):
    events = {}
    for row_id, label in labels.items():
        role = label["role"]
        if role not in ("anomaly", "normal") or not label["event"]:
            continue
        key = (role, label["event"])
        event = events.setdefault(key, {
            "event": label["event"],
            "type": label["type"],
            "role": role,
            "ids": [],
            "indexes": [],
        })
        event["ids"].append(row_id)
        event["indexes"].append(index_by_id[row_id])
    for event in events.values():
        event["indexes"].sort()
        event["start"] = event["indexes"][0]
        event["end"] = event["indexes"][-1]
    return sorted(events.values(), key=lambda item: item["start"])


def x_position(index, count, left, width):
    if count <= 1:
        return left + width / 2.0
    return left + width * index / float(count - 1)


def y_position(value, y_min, y_max, top, height):
    if y_max <= y_min:
        return top + height
    ratio = (value - y_min) / float(y_max - y_min)
    ratio = min(1.0, max(0.0, ratio))
    return top + height * (1.0 - ratio)


def event_color(event):
    if event["role"] == "anomaly":
        return COLORS["anomaly"]
    return COLORS["normal"]


def render_panel(rows, labels, events, value_key, title, y_label, color,
                 y_min, y_max, width=1240, height=300, digits=1):
    left, right, top, bottom = 76, 24, 44, 46
    plot_w = width - left - right
    plot_h = height - top - bottom
    count = len(rows)

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" role="img">' % (width, height, width, height),
        '<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (width, height),
        '<text x="%d" y="24" font-family="%s" font-size="15" font-weight="700" '
        'fill="#111827">%s</text>' % (left, FONT, esc(title)),
    ]

    for event in events:
        if event["end"] <= event["start"]:
            continue
        x0 = x_position(event["start"], count, left, plot_w)
        x1 = x_position(event["end"], count, left, plot_w)
        parts.append(
            '<rect x="%.2f" y="%d" width="%.2f" height="%d" fill="%s" '
            'opacity="0.10"/>' % (
                x0, top, max(1.0, x1 - x0), plot_h, event_color(event))
        )

    for tick in nice_ticks(y_min, y_max, 5):
        y = y_position(tick, y_min, y_max, top, plot_h)
        parts.append(
            '<line x1="%d" y1="%.2f" x2="%d" y2="%.2f" stroke="#e5e7eb" stroke-width="1"/>'
            % (left, y, left + plot_w, y)
        )
        parts.append(
            '<text x="%d" y="%.2f" font-family="%s" font-size="11" fill="#6b7280" '
            'text-anchor="end">%s</text>' % (left - 8, y + 4, FONT, fmt_value(tick, digits))
        )

    parts.append(
        '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#9ca3af" stroke-width="1"/>'
        % (left, top + plot_h, left + plot_w, top + plot_h)
    )
    parts.append(
        '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#9ca3af" stroke-width="1"/>'
        % (left, top, left, top + plot_h)
    )
    parts.append(
        '<text x="18" y="%d" font-family="%s" font-size="11" fill="#6b7280" '
        'transform="rotate(-90 18 %d)" text-anchor="middle">%s</text>'
        % (top + plot_h / 2, FONT, top + plot_h / 2, esc(y_label))
    )

    for tick_index in range(6):
        index = int(round((count - 1) * tick_index / 5.0))
        x = x_position(index, count, left, plot_w)
        parts.append(
            '<line x1="%.2f" y1="%d" x2="%.2f" y2="%d" stroke="#e5e7eb" stroke-width="1"/>'
            % (x, top, x, top + plot_h)
        )
        parts.append(
            '<text x="%.2f" y="%d" font-family="%s" font-size="10" fill="#6b7280" '
            'text-anchor="middle">%s</text>'
            % (x, top + plot_h + 18, FONT, esc(fmt_time(rows[index]["dt"])))
        )

    points = []
    for index, row in enumerate(rows):
        value = row[value_key]
        if value is None:
            continue
        x = x_position(index, count, left, plot_w)
        y = y_position(value, y_min, y_max, top, plot_h)
        points.append("%.2f,%.2f" % (x, y))
    parts.append(
        '<polyline points="%s" fill="none" stroke="%s" stroke-width="1.2" '
        'stroke-linejoin="round" stroke-linecap="round"/>' % (" ".join(points), color)
    )

    for index, row in enumerate(rows):
        label = labels[row["id"]]
        if label["role"] not in ("anomaly", "normal") or row[value_key] is None:
            continue
        x = x_position(index, count, left, plot_w)
        y = y_position(row[value_key], y_min, y_max, top, plot_h)
        radius = 2.6 if label["role"] == "anomaly" else 1.9
        color_point = COLORS["anomaly"] if label["role"] == "anomaly" else COLORS["normal"]
        parts.append(
            '<circle cx="%.2f" cy="%.2f" r="%.1f" fill="%s" stroke="#ffffff" '
            'stroke-width="0.6"/>' % (x, y, radius, color_point)
        )

    parts.append("</svg>")
    return "".join(parts)


def render_event_chart(rows, labels, event, width=620, height=250):
    color = event_color(event)
    margin_before = 12
    margin_after = 12
    start = max(0, event["start"] - margin_before)
    end = min(len(rows) - 1, event["end"] + margin_after)
    subset = rows[start:end + 1]
    values = [row["p"] for row in subset if row["p"] is not None]
    y_max = max(values) * 1.12 if values else 1.0
    y_min = 0.0

    left, right, top, bottom = 58, 18, 54, 40
    plot_w = width - left - right
    plot_h = height - top - bottom
    count = len(subset)

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" role="img">' % (width, height, width, height),
        '<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (width, height),
    ]

    first_event = event["start"] - start
    last_event = event["end"] - start
    x0 = x_position(first_event, count, left, plot_w)
    x1 = x_position(last_event, count, left, plot_w)
    parts.append(
        '<rect x="%.2f" y="%d" width="%.2f" height="%d" fill="%s" opacity="0.14"/>'
        % (x0, top, max(2.0, x1 - x0), plot_h, color)
    )

    for tick in nice_ticks(y_min, y_max, 4):
        y = y_position(tick, y_min, y_max, top, plot_h)
        parts.append(
            '<line x1="%d" y1="%.2f" x2="%d" y2="%.2f" stroke="#e5e7eb" stroke-width="1"/>'
            % (left, y, left + plot_w, y)
        )
        parts.append(
            '<text x="%d" y="%.2f" font-family="%s" font-size="10" fill="#6b7280" '
            'text-anchor="end">%s</text>' % (left - 6, y + 3, FONT, fmt_value(tick, 0))
        )

    parts.append(
        '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#9ca3af" stroke-width="1"/>'
        % (left, top + plot_h, left + plot_w, top + plot_h)
    )
    parts.append(
        '<text x="14" y="%d" font-family="%s" font-size="10" fill="#6b7280" '
        'transform="rotate(-90 14 %d)" text-anchor="middle">Daya (W)</text>'
        % (top + plot_h / 2, FONT, top + plot_h / 2)
    )

    points = []
    for index, row in enumerate(subset):
        if row["p"] is None:
            continue
        x = x_position(index, count, left, plot_w)
        y = y_position(row["p"], y_min, y_max, top, plot_h)
        points.append("%.2f,%.2f" % (x, y))
    parts.append(
        '<polyline points="%s" fill="none" stroke="%s" stroke-width="1.4"/>'
        % (" ".join(points), COLORS["power"])
    )

    for index, row in enumerate(subset):
        label = labels[row["id"]]
        if label["role"] not in ("anomaly", "normal") or row["p"] is None:
            continue
        x = x_position(index, count, left, plot_w)
        y = y_position(row["p"], y_min, y_max, top, plot_h)
        parts.append(
            '<circle cx="%.2f" cy="%.2f" r="3" fill="%s" stroke="#ffffff" stroke-width="0.7"/>'
            % (x, y, color)
        )

    duration = event["end"] - event["start"] + 1
    subset_rows = rows[event["start"]:event["end"] + 1]
    peak = max(row["p"] for row in subset_rows if row["p"] is not None)
    mean = sum(row["p"] for row in subset_rows if row["p"] is not None) / float(duration)
    peak_i = max(row["i"] for row in subset_rows if row["i"] is not None)
    lowest_v = min(row["v"] for row in subset_rows if row["v"] is not None)
    lowest_pf = min(row["pf"] for row in subset_rows if row["pf"] is not None)
    role_text = "ANOMALI" if event["role"] == "anomaly" else "NORMAL"
    title = "%s | %s - %s" % (
        role_text, event["type"], TYPE_LABEL.get(event["type"], event["type"])
    )
    subtitle = "%s | %d baris | Pmax %s W | Pmean %s W" % (
        fmt_time(rows[event["start"]]["dt"]),
        duration,
        fmt_value(peak, 1),
        fmt_value(mean, 1),
    )
    detail = "Imax %s A | Vmin %s V | PFmin %s" % (
        fmt_value(peak_i, 3),
        fmt_value(lowest_v, 1),
        fmt_value(lowest_pf, 2),
    )
    parts.append(
        '<text x="%d" y="18" font-family="%s" font-size="12" font-weight="700" '
        'fill="%s">%s</text>' % (left, FONT, color, esc(title))
    )
    parts.append(
        '<text x="%d" y="33" font-family="%s" font-size="10" fill="#6b7280">%s</text>'
        % (left, FONT, esc(subtitle))
    )
    parts.append(
        '<text x="%d" y="46" font-family="%s" font-size="10" fill="#6b7280">%s</text>'
        % (left, FONT, esc(detail))
    )
    parts.append(
        '<text x="%d" y="%d" font-family="%s" font-size="9" fill="#6b7280" '
        'text-anchor="start">%s</text>'
        % (left, top + plot_h + 22, FONT, esc(fmt_time(rows[start]["dt"])))
    )
    parts.append(
        '<text x="%d" y="%d" font-family="%s" font-size="9" fill="#6b7280" '
        'text-anchor="end">%s</text>'
        % (left + plot_w, top + plot_h + 22, FONT, esc(fmt_time(rows[end]["dt"])))
    )
    parts.append("</svg>")
    return "".join(parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parser.add_argument("--anomaly", default=os.path.join(base_dir, "pzem_anomaly.csv"))
    parser.add_argument("--labels", default=os.path.join(base_dir, "pzem_labels.csv"))
    parser.add_argument("--out-html", default=os.path.join(base_dir, "pzem_anomaly.html"))
    parser.add_argument("--out-svg", default=os.path.join(base_dir, "pzem_anomaly.svg"))
    args = parser.parse_args()

    rows = load_csv(args.anomaly)
    labels = load_labels(args.labels)
    index_by_id = {row["id"]: index for index, row in enumerate(rows)}
    events = event_data(labels, index_by_id)

    power_values = [row["p"] for row in rows if row["p"] is not None]
    voltage_values = [row["v"] for row in rows if row["v"] is not None]
    energy_values = [row["e"] for row in rows if row["e"] is not None]

    power_svg = render_panel(
        rows, labels, events, "p", "Timeline Daya (W)", "Daya (W)",
        COLORS["power"], 0.0, max(power_values) * 1.06, digits=0,
    )
    voltage_svg = render_panel(
        rows, labels, events, "v", "Timeline Tegangan (V)", "Tegangan (V)",
        COLORS["voltage"], min(voltage_values) - 4.0, max(voltage_values) + 2.0, digits=1,
    )
    energy_svg = render_panel(
        rows, labels, events, "e", "Timeline Energi Kumulatif (kWh)", "Energi (kWh)",
        COLORS["energy"], min(energy_values) - 0.05, max(energy_values) + 0.05, digits=2,
    )

    with open(args.out_svg, "w", encoding="utf-8") as handle:
        handle.write(power_svg)

    anomaly_events = [event for event in events if event["role"] == "anomaly"]
    normal_events = [event for event in events if event["role"] == "normal"]
    anomaly_charts = [
        render_event_chart(rows, labels, event) for event in anomaly_events
    ]
    normal_charts = [
        render_event_chart(rows, labels, event) for event in normal_events
    ]

    anomaly_count = sum(1 for label in labels.values() if label["label"] == 1)
    normal_event_rows = sum(1 for label in labels.values() if label["role"] == "normal")
    max_power = max(power_values)
    max_current = max(row["i"] for row in rows if row["i"] is not None)
    anomaly_pct_text = ("%.2f" % (100.0 * anomaly_count / len(rows))).replace(".", ",")

    stat_cards = [
        ("Total baris", "%d" % len(rows)),
        ("Baris anomali", "%d (%.2f%%)" % (anomaly_count, 100.0 * anomaly_count / len(rows))),
        ("Event anomali", "%d" % len(anomaly_events)),
        ("Baris hard normal", "%d" % normal_event_rows),
        ("Event hard normal", "%d" % len(normal_events)),
        ("Daya maksimum", "%s W" % fmt_value(max_power, 1)),
        ("Arus maksimum", "%s A" % fmt_value(max_current, 3)),
    ]
    cards_html = "".join(
        '<div class="card"><div class="card-label">%s</div><div class="card-value">%s</div></div>'
        % (esc(label), esc(value))
        for label, value in stat_cards
    )
    anomaly_charts_html = "".join(
        '<div class="chart">%s</div>' % chart for chart in anomaly_charts
    )
    normal_charts_html = "".join(
        '<div class="chart">%s</div>' % chart for chart in normal_charts
    )

    document = """<!DOCTYPE html>
<html lang="id">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Anomali Sintetis - PZEM Smart Energy</title>
<style>
  body { margin: 0; padding: 28px; background: #f3f4f6; color: #111827;
         font-family: %s; }
  h1 { font-size: 22px; margin: 0 0 6px 0; }
  p.lead { margin: 0 0 20px 0; color: #4b5563; font-size: 13px; line-height: 1.5; }
  .cards { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 22px; }
  .card { background: #ffffff; border: 1px solid #e5e7eb; border-radius: 10px;
          padding: 12px 16px; min-width: 150px; box-shadow: 0 1px 2px rgba(0,0,0,0.04); }
  .card-label { font-size: 11px; color: #6b7280; text-transform: uppercase;
                letter-spacing: 0.04em; margin-bottom: 4px; }
  .card-value { font-size: 18px; font-weight: 700; }
  .panel { background: #ffffff; border: 1px solid #e5e7eb; border-radius: 10px;
           padding: 10px; margin-bottom: 18px; overflow-x: auto;
           box-shadow: 0 1px 2px rgba(0,0,0,0.04); }
  h2 { font-size: 16px; margin: 26px 0 12px 0; }
  .gallery { display: grid; grid-template-columns: repeat(auto-fit, minmax(600px, 1fr));
             gap: 14px; }
  .chart { background: #ffffff; border: 1px solid #e5e7eb; border-radius: 10px;
           padding: 8px; box-shadow: 0 1px 2px rgba(0,0,0,0.04); overflow-x: auto; }
  .legend { display: flex; gap: 18px; align-items: center; flex-wrap: wrap;
            font-size: 12px; color: #4b5563; margin: 0 0 8px 4px; }
  .dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%%;
         background: %s; margin-right: 6px; }
  .dot-normal { display: inline-block; width: 9px; height: 9px; border-radius: 50%%;
                background: %s; margin-right: 6px; }
  .band { display: inline-block; width: 14px; height: 9px; background: %s;
          opacity: 0.25; margin-right: 6px; border: 1px solid %s; }
  .band-normal { display: inline-block; width: 14px; height: 9px; background: %s;
                 opacity: 0.25; margin-right: 6px; border: 1px solid %s; }
  .footer { margin-top: 26px; font-size: 11px; color: #9ca3af; }
</style>
</head>
<body>
<h1>Anomali Sintetis + Hard Normal - Penggunaan Listrik Kos</h1>
<p class="lead">Data PZEM dengan %s%% baris anomali. Titik/pita <b>merah</b> adalah anomali
kontekstual: durasi panjang, jam tidak wajar, beban simultan near-trip, atau
beban low-power yang hanya mencurigakan dari konteks. Bentuk sinyal event
bersiklus (termostat setrika, fase masak-warm magicom). Titik/pita <b>biru</b>
adalah hard normal: pemakaian wajar yang boleh berdaya tinggi, sehingga model
tidak bisa menebak anomali hanya dari ambang daya.</p>
<div class="cards">%s</div>
<div class="legend">
  <span><span class="dot"></span>Baris anomali (label 1)</span>
  <span><span class="band"></span>Event anomali</span>
  <span><span class="dot-normal"></span>Baris hard normal (label 0)</span>
  <span><span class="band-normal"></span>Event normal</span>
</div>
<div class="panel">%s</div>
<div class="panel">%s</div>
<div class="panel">%s</div>
<h2>Zoom Event Anomali</h2>
<div class="gallery">%s</div>
<h2>Zoom Event Normal (Hard Negative)</h2>
<div class="gallery">%s</div>
<div class="footer">Dibuat oleh server/plot_anomalies.py - tanpa dependency eksternal.</div>
</body>
</html>
""" % (
        FONT,
        COLORS["anomaly"],
        COLORS["normal"],
        COLORS["anomaly"],
        COLORS["anomaly"],
        COLORS["normal"],
        COLORS["normal"],
        anomaly_pct_text,
        cards_html,
        power_svg,
        voltage_svg,
        energy_svg,
        anomaly_charts_html,
        normal_charts_html,
    )

    with open(args.out_html, "w", encoding="utf-8") as handle:
        handle.write(document)

    print("SVG timeline  : %s" % args.out_svg)
    print("HTML report   : %s" % args.out_html)
    print("Event anomali : %d" % len(anomaly_events))
    print("Event normal  : %d" % len(normal_events))
    print("Zoom charts   : %d" % (len(anomaly_charts) + len(normal_charts)))


if __name__ == "__main__":
    main()
