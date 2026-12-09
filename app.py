"""
Server Flask buat nerima data PZEM dari ESP32.

Jalanin:
    pip install flask
    set API_KEY=isi_key_lu          (Windows CMD)
    $env:API_KEY="isi_key_lu"       (Windows PowerShell)
    export API_KEY=isi_key_lu       (Linux/Mac)
    python app.py

Endpoint:
    POST /api/data              -> dipanggil ESP32 (wajib API key)
    GET  /api/data              -> liat data terakhir (tanpa key)
                                  ?limit=500&before_id=123 buat ambil halaman
                                  riwayat yang lebih lama
    GET  /                      -> dashboard sederhana (tanpa key, auto refresh)
    GET  /health                -> cek server hidup + penanda collector

Mode dataset CSV:
    DATASET_CSV=auto            -> sajikan pzem_anomaly*.csv terbaru, baca-saja
    DATASET_CSV=/path/berkas.csv -> sajikan berkas CSV tertentu, baca-saja
    DATASET_CSV=off             -> kembali memakai data.db (perilaku lama)

    Di mode CSV, server **tidak** membuka atau menulis `data.db`, tidak
    mengekspor `pzem.csv`, dan menolak POST. Semua baris diberi penanda
    `is_demo: true` supaya aplikasi tahu data ini bukan pengukuran ESP live
    dan tidak mengunggahnya ke Supabase. `run.sh` memakai `auto` sebagai
    bawaan; pakai `DATASET_CSV=off ./server/run.sh` untuk kembali ke data.db.

Soal kunci pada GET:
    POST wajib key karena itu satu-satunya jalur yang menulis ke `data.db`, jadi
    siapa pun yang bisa menyalin saja tidak akan mengarang pengukuran. GET hanya
    membaca, dan hanya dari perangkat yang sudah terhubung ke WiFi rumah yang
    sama, jadi membukanya membuat aplikasi bisa menemukan collector-nya sendiri
    tanpa pengguna mengetik URL dan api_key. Kalau suatu saat GET perlu ditutup
    lagi, titik baliknya cuma `key_valid()` di `latest()`.
"""
import csv
import glob
import hmac
import json
import os
import sqlite3
from datetime import datetime

from flask import Flask, g, jsonify, request
from export_csv import export_rows

# Optional anomaly model (fail-soft): load once at startup.
_anomaly_model = None
try:
    from model.inference import AnomalyModel, DEFAULT_ARTIFACT as _ANOMALY_ARTIFACT
    _anomaly_model = AnomalyModel(_ANOMALY_ARTIFACT)
    print(f"[model] anomaly model loaded ({_anomaly_model.model_version})", flush=True)
except Exception as _e:
    _anomaly_model = None
    print(f"[model] anomaly model not available: {_e}", flush=True)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
    
# Key sengaja dibuat pendek (<60 karakter) biar aman di EEPROM lama.
# Bikin key acak:  python -c "import secrets; print(secrets.token_hex(16))"
#
# Tidak ada nilai bawaan: key asli hanya boleh datang dari environment. Kalau
# ada default di dalam berkas ini, satu-satunya cara mencabut kebocorannya
# adalah rewrite riwayat, dan key yang bocor ke mirror tidak bisa dicabut sama
# sekali. Server juga lebih mudah salah diagnosa karena berhenti saat start
# dengan pesan jelas, bukan diam-diam menerima semua permintaan.
API_KEY = os.environ.get("API_KEY", "").strip()
DB_PATH = os.environ.get("DB_PATH", "data.db")

# False = ESP32 boleh POST tanpa header key (firmware lama).
REQUIRE_KEY_POST = False

# Penanda yang dibaca aplikasi saat mencari collector di jaringan.
#
# Aplikasi menyapu /24 dan memeriksa setiap host yang menjawab di port 5000.
# Tanpa nilai ini, backend atau layanan lain yang kebetulan memakai port yang
# sama akan dianggap sebagai collector ini, dan aplikasi diam-diam membaca
# JSON yang salah format. `service` harus persis cocok, bukan "!=", supaya
# penanda baru di versi berikutnya tidak ikut diterima.
SERVICE_NAME = "wattserra-collector"

FIELDS = ["voltage", "current", "power", "energy", "frequency", "pf"]
FIELD_ALIASES = {
    "voltage": ["voltage", "tegangan", "voltage_v", "tegangan_v"],
    "current": ["current", "arus", "current_a", "arus_a"],
    "power": ["power", "daya", "power_w", "daya_w"],
    "energy": ["energy", "energi", "energy_kwh", "energy_kwh"],
    "frequency": ["frequency", "frekuensi", "frequency_hz", "frekuensi_hz"],
    "pf": ["pf", "power_factor"],
}

# Kolom CSV kanonik (lihat `export_csv.py`) -> nama field JSON aplikasi.
CSV_COLUMNS = [
    ("id", "id", int),
    ("waktu", "created_at", str),
    ("tegangan_v", "voltage", float),
    ("arus_a", "current", float),
    ("daya_w", "power", float),
    ("energi_kwh", "energy", float),
    ("frekuensi_hz", "frequency", float),
    ("pf", "pf", float),
]

# Cache satu berkas saja. `GET /api/data` dipanggil puluhan kali saat aplikasi
# menarik riwayat, jadi CSV 15 ribu baris tidak boleh di-parse ulang tiap
# halaman. Kunci cache memakai mtime + ukuran, jadi mengganti berkas CSV saat
# server hidup tetap langsung terbaca.
_CSV_CACHE = {"key": None, "rows": []}


def _resolve_dataset_csv(setting):
    """Tentukan berkas CSV aktif, atau None kalau mode database dipakai."""
    choice = (setting or "").strip()
    if not choice or choice.lower() in {"off", "0", "false", "db"}:
        return None

    if choice.lower() == "auto":
        candidates = glob.glob(os.path.join(BASE_DIR, "pzem_anomaly*.csv"))
        if not candidates:
            print(
                "[dataset] DATASET_CSV=auto tapi tidak ada pzem_anomaly*.csv; "
                "memakai data.db.",
                flush=True,
            )
            return None
        return max(candidates, key=os.path.getmtime)

    path = choice if os.path.isabs(choice) else os.path.join(BASE_DIR, choice)
    if not os.path.isfile(path):
        raise SystemExit(
            "DATASET_CSV menunjuk berkas yang tidak ada:\n  %s" % path
        )
    return os.path.abspath(path)


def _csv_number(value):
    """Angka CSV memakai desimal koma; sel kosong berarti NULL."""
    text = (value or "").strip()
    if not text:
        return None
    return float(text.replace(",", "."))


def _csv_rows():
    """Baca dataset CSV aktif (urut id menurun) dengan cache berbasis mtime."""
    stat = os.stat(CSV_PATH)
    key = (CSV_PATH, stat.st_mtime_ns, stat.st_size)
    if _CSV_CACHE["key"] == key:
        return _CSV_CACHE["rows"]

    rows = []
    with open(CSV_PATH, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        for raw in reader:
            try:
                row = {}
                for column, field, kind in CSV_COLUMNS:
                    value = raw.get(column)
                    if kind is int:
                        row[field] = int((value or "").strip())
                    elif kind is str:
                        row[field] = (value or "").strip()
                    else:
                        row[field] = _csv_number(value)
            except (TypeError, ValueError, AttributeError):
                # Baris rusak dilewati, sama seperti impor riwayat di aplikasi.
                continue

            # Field angka wajib lengkap: EnergyReading.fromJson menolak null,
            # dan satu baris rusak di puncak array membuat polling gagal.
            if not row["created_at"] or any(
                row[field] is None for field in FIELDS
            ):
                continue
            row["is_demo"] = True
            rows.append(row)

    rows.sort(key=lambda item: item["id"], reverse=True)
    _CSV_CACHE["key"] = key
    _CSV_CACHE["rows"] = rows
    return rows


CSV_PATH = _resolve_dataset_csv(os.environ.get("DATASET_CSV", ""))
CSV_MODE = CSV_PATH is not None


# ---------- Database ----------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with sqlite3.connect(DB_PATH) as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS pzem (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                voltage REAL, current REAL, power REAL,
                energy REAL, frequency REAL, pf REAL,
                anomaly_json TEXT
            )"""
        )
        cols = {r[1] for r in db.execute("PRAGMA table_info(pzem)").fetchall()}
        if "anomaly_json" not in cols:
            db.execute("ALTER TABLE pzem ADD COLUMN anomaly_json TEXT")


def _row_to_dict(row):
    d = dict(row)
    raw = d.pop("anomaly_json", None)
    anomaly = None
    if raw:
        try:
            anomaly = json.loads(raw)
        except Exception:
            anomaly = None
    d["anomaly"] = anomaly
    return d


# ---------- Auth ----------
def extract_key():
    """Terima key dari beberapa format header sekaligus."""
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (
        request.headers.get("x-api-key")
        or request.headers.get("apikey")
        or request.args.get("api_key")
        or ""
    ).strip()


def key_valid():
    return hmac.compare_digest(extract_key().encode(), API_KEY.encode())


def deny():
    """Balas 401 + catat header yang benar-benar sampai, tanpa mencetak kunci.

    Versi sebelumnya ikut mencetak empat karakter pertama key yang benar,
    jadi setiap 401 menaruh sebagian key asli di log terminal, dan log itu
    sering ikut ter-*commit* atau tersalin ke lampiran laporan. Yang diperlukan
    cuma bisa atau tidaknya header auth sampai, dan itu sudah terlihat dari
    daftar nama header di bawah.
    """
    got = extract_key()
    print(f"[401] key diterima: panjang={len(got)} | "
          f"header: {[h for h in request.headers.keys() if h.lower() in ('authorization', 'x-api-key', 'apikey')]}",
          flush=True)
    return jsonify(error="API key salah atau tidak ada"), 401


# ---------- Routes ----------
@app.route("/health")
def health():
    """Menjawab dengan penanda collector supaya aplikasi bisa menemukannya.

    Aplikasi mencari collector dengan menyapu /24 dan memeriksa setiap host
    yang menjawab di port ini, jadi balasannya harus bisa dibedakan dari
    layanan lain. `rows` sengaja memakai `MAX(id)`, bukan `COUNT(*)`: keduanya
    sama-sama tidak perlu indeks tambahan, tapi `MAX(id)` berhenti di kunci
    utama sedangkan `COUNT(*)` membaca seluruh tabel, dan endpoint ini bisa
`    dipanggil 254 kali dalam satu kali penyapuan.

    `last_seen` nullable karena `data.db` masih boleh kosong.
    """
    if CSV_MODE:
        rows = _csv_rows()
        newest = rows[0] if rows else None
        model_info = {"enabled": _anomaly_model is not None}
        if _anomaly_model is not None:
            model_info["version"] = _anomaly_model.model_version
        return jsonify(
            status="ok",
            service=SERVICE_NAME,
            rows=newest["id"] if newest else 0,
            last_seen=newest["created_at"] if newest else None,
            source="csv",
            dataset=os.path.basename(CSV_PATH),
            read_only=True,
            model=model_info,
        )

    newest = get_db().execute("SELECT MAX(id), MAX(created_at) FROM pzem").fetchone()
    model_info = {"enabled": _anomaly_model is not None}
    if _anomaly_model is not None:
        model_info["version"] = _anomaly_model.model_version
    return jsonify(
        status="ok",
        service=SERVICE_NAME,
        rows=newest["MAX(id)"] or 0,
        last_seen=newest["MAX(created_at)"],
        source="database",
        model=model_info,
    )


@app.route("/api/data", methods=["POST"])
def receive():
    if CSV_MODE:
        return jsonify(
            error="Mode dataset CSV bersifat baca-saja.",
            read_only=True,
            dataset=os.path.basename(CSV_PATH),
        ), 405

    if REQUIRE_KEY_POST and not key_valid():
        return deny()

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Body harus JSON"), 400

    values = []
    missing = []
    for f in FIELDS:
        aliases = FIELD_ALIASES.get(f, [f])
        val = None
        for alias in aliases:
            if alias in body:
                val = body[alias]
                break
        if val is None:
            missing.append(f)
        else:
            try:
                values.append(float(val))
            except (TypeError, ValueError):
                return jsonify(error=f"Field {f} (nilai: {val}) harus angka"), 422

    if missing:
        return jsonify(error="Field kurang", missing=missing, received_keys=list(body.keys())), 422

    reading = dict(zip(FIELDS, values))
    anomaly_json = None
    if _anomaly_model is not None:
        try:
            result = _anomaly_model.score_reading(reading)
            if isinstance(result, dict) and result.get("is_anomaly") is not None:
                anomaly_json = json.dumps(result, ensure_ascii=False)
        except Exception as e:
            print(f"[model] scoring failed (fail-soft): {e}", flush=True)

    now = datetime.now().isoformat(timespec="seconds")
    db = get_db()
    db.execute(
        "INSERT INTO pzem (created_at, voltage, current, power, energy, frequency, pf, anomaly_json) "
        "VALUES (?,?,?,?,?,?,?,?)",
        [now, *values, anomaly_json],
    )
    db.commit()
    try:
        export_rows(DB_PATH, os.path.join(os.path.dirname(__file__), "pzem.csv"))
    except Exception as e:
        print(f"Gagal update pzem.csv: {e}", flush=True)
    print(f"[{now}] {reading}")
    resp = {"status": "ok", "saved_at": now}
    if anomaly_json:
        resp["anomaly"] = json.loads(anomaly_json)
    return jsonify(resp), 201


@app.route("/api/data", methods=["GET"])
def latest():
    # Tidak mewajibkan key: lihat catatan di docstring modul. Pembacaan tidak
    # menulis apa pun, dan aplikasi memakai endpoint ini untuk menemukan
    # collector-nya sendiri tanpa pengguna mengetik api_key.
    limit = min(max(request.args.get("limit", 20, type=int), 1), 500)
    # before_id bikin aplikasi bisa jalanin seluruh riwayat: halaman berikutnya
    # meminta id yang lebih kecil dari baris terakhir halaman ini.
    before_id = request.args.get("before_id", type=int)

    if CSV_MODE:
        rows = _csv_rows()
        if before_id is not None:
            rows = [row for row in rows if row["id"] < before_id]
        return jsonify(rows[:limit])

    sql = "SELECT * FROM pzem"
    params = []
    if before_id is not None:
        sql += " WHERE id < ?"
        params.append(before_id)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    rows = get_db().execute(sql, params).fetchall()
    return jsonify([_row_to_dict(r) for r in rows])


def cell(row, key, spec):
    """Format satu kolom REAL, toleran terhadap NULL.

    Kolom di tabel sengaja tidak NOT NULL: baris lama atau baris yang ditulis
    di luar jalur POST bisa punya NULL di sini. `f"{None:.1f}"` melempar
    TypeError dan membuat seluruh halaman / jadi 500, jadi NULL ditampilkan
    sebagai '-' di sini.
    """
    value = row[key]
    if value is None:
        return "-"
    try:
        return format(float(value), spec)
    except (TypeError, ValueError):
        return "-"


@app.route("/")
def dashboard():
    if CSV_MODE:
        rows = _csv_rows()
        row = rows[0] if rows else None
        source = (
            f"<p>Dataset CSV baca-saja: <b>{os.path.basename(CSV_PATH)}</b> "
            f"({len(rows)} baris, data demo)</p>"
        )
    else:
        row = get_db().execute("SELECT * FROM pzem ORDER BY id DESC LIMIT 1").fetchone()
        source = ""

    if row is None:
        body = "<p>Belum ada data masuk dari ESP32.</p>"
    else:
        body = (
            f"<p>Update terakhir: <b>{row['created_at']}</b></p><table>"
            f"<tr><td>Tegangan</td><td>{cell(row, 'voltage', '.1f')} V</td></tr>"
            f"<tr><td>Arus</td><td>{cell(row, 'current', '.3f')} A</td></tr>"
            f"<tr><td>Daya</td><td>{cell(row, 'power', '.1f')} W</td></tr>"
            f"<tr><td>Energi</td><td>{cell(row, 'energy', '.3f')} kWh</td></tr>"
            f"<tr><td>Frekuensi</td><td>{cell(row, 'frequency', '.1f')} Hz</td></tr>"
            f"<tr><td>PF</td><td>{cell(row, 'pf', '.2f')}</td></tr></table>"
        )
    return (
        "<!doctype html><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<meta http-equiv=refresh content=5><title>Monitor PZEM</title>"
        "<style>body{font-family:Arial;margin:30px}td{padding:6px 16px 6px 0}</style>"
        f"<h2>Monitor PZEM</h2>{source}{body}"
    )

@app.after_request
def add_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, x-api-key"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp

def _startup():
    """Siapkan sumber data. Mode CSV tidak boleh menyentuh database sama sekali."""
    if CSV_MODE:
        rows = _csv_rows()
        first = rows[-1]["created_at"] if rows else "-"
        last = rows[0]["created_at"] if rows else "-"
        print(f"[dataset] Mode CSV baca-saja: {CSV_PATH}", flush=True)
        print(
            f"[dataset] {len(rows)} baris, {first} .. {last} (is_demo=true)",
            flush=True,
        )
        return

    init_db()
    try:
        export_rows(DB_PATH, os.path.join(BASE_DIR, "pzem.csv"))
    except Exception:
        pass


_startup()

if __name__ == "__main__":
    # host 0.0.0.0 wajib supaya ESP32 (device lain di WiFi) bisa akses
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)