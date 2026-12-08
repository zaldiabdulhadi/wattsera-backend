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
  cat >&2 <<'EOF'
API_KEY belum di-set.
Jalankan:
  export API_KEY=$(python3 -c "import secrets; print(secrets.token_hex(16))")
atau isi baris API_KEY di .env.local.
EOF
  exit 1
fi

export API_KEY
export DB_PATH="${DB_PATH:-$PWD/data.db}"
export PORT="${PORT:-5000}"
# Bawaan: sajikan dataset anomali CSV terbaru supaya aplikasi langsung memuat
# contoh data yang punya anomali. `DATASET_CSV=off` mengembalikan mode data.db.
export DATASET_CSV="${DATASET_CSV:-auto}"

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

exec "$PYTHON" app.py
