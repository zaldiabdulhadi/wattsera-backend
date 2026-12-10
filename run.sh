#!/usr/bin/env bash
# Menjalankan collector WattSerra dengan konfigurasi yang benar.
#
# Kenapa perlu skrip ini:
# - `app.py` membaca `DB_PATH` relatif terhadap working directory. Kalau
#   dijalankan dari root repo, SQLite membuat `./data.db` yang kosong, bukan
#   `server/data.db`.
# - `API_KEY` harus datang dari environment. `.env.local` milik Flutter tidak
#   dibaca Python secara otomatis, jadi skrip ini yang mengambilnya.
set -euo pipefail

cd "$(dirname "$0")"

if [[ -z "${API_KEY:-}" && -f ../.env.local ]]; then
  API_KEY="$(grep -E '^API_KEY=' ../.env.local | head -n1 | cut -d= -f2- || true)"
fi

if [[ -z "${API_KEY:-}" ]]; then
  API_KEY=""
fi

export API_KEY
export DB_PATH="${DB_PATH:-$PWD/data.db}"
export PORT="${PORT:-5000}"
# Bawaan: mode database (data.db) + inferensi anomali aktif.
# Set DATASET_CSV=auto untuk menyajikan dataset CSV demo (baca-saja).
export DATASET_CSV="${DATASET_CSV:-off}"

if command -v python3 >/dev/null 2>&1; then
  PYTHON=python3
else
  PYTHON=python
fi

ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "Collector: http://${ip:-<ip-lan>}:${PORT}"
echo "Health  : http://${ip:-<ip-lan>}:${PORT}/health"
echo "Data    : http://${ip:-<ip-lan>}:${PORT}/api/data"
echo "DB      : ${DB_PATH}"
if [[ "${DATASET_CSV}" == "auto" ]]; then
  dataset="$(ls -t pzem_anomaly*.csv 2>/dev/null | head -n1 || true)"
  echo "Dataset : ${dataset:-<tidak ada CSV; fallback data.db>} (auto)"
else
  echo "Dataset : ${DATASET_CSV}"
fi
echo

# Backfill otomatis skor anomali untuk baris lama (idempotent, hanya anomaly_json IS NULL).
# Jalan di background supaya server tetap langsung start; log ke backfill.log.
# Data baru yang masuk via POST tetap diskor langsung oleh app.py.
case "${DATASET_CSV:-off}" in
  off|0|false|db|"")
    if [[ -f "${DB_PATH}" && -f "$PWD/backfill_anomalies.py" ]]; then
      echo "Backfill : jalan di background (log: $PWD/backfill.log)"
      "$PYTHON" -u backfill_anomalies.py >> "$PWD/backfill.log" 2>&1 &
    fi
    ;;
esac

exec "$PYTHON" app.py
