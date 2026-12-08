# WattSerra IoT Smart Energy - Backend Collector

Backend server berbasis Flask untuk sistem monitoring energi IoT (sensor PZEM-004T / ESP32) dan aplikasi mobile Flutter **WattSerra**.

---

## Fitur Utama

1. **`POST /api/data`** — Menerima pengiriman data real-time dari mikrokontroler ESP32 (Tegangan, Arus, Daya, Energi kWh, Frekuensi, Power Factor).
2. **`GET /api/data`** — Menyediakan data bacaan terbaru dan riwayat paginasi (`limit`, `before_id`) untuk aplikasi Flutter.
3. **`GET /health`** — Endpoint auto-discovery dengan penanda khusus (`service: "wattserra-collector"`) agar aplikasi Flutter dapat mendeteksi IP server secara otomatis di jaringan lokal (LAN).
4. **`GET /`** — Dashboard web HTML sederhana dengan auto-refresh untuk memantau pembacaan sensor langsung dari browser.
5. **Mode Dataset CSV (`DATASET_CSV=auto`)** — Menyajikan dataset contoh / anomali CSV secara read-only tanpa memerlukan database SQLite aktif.

---

## Struktur Berkas

- `app.py` — Server utama Flask (API endpoints, SQLite, CSV mode).
- `export_csv.py` — Skrip ekspor database SQLite ke format CSV kanonik.
- `run.sh` — Skrip helper untuk menjalankan server dengan variabel lingkungan yang benar.
- `API_CONTRACT.md` — Dokumentasi lengkap kontrak API yang dikonsumsi aplikasi Flutter.
- `ANOMALY_DATASET.md` — Dokumentasi dataset anomali PZEM.
- `pzem_anomaly.csv` — Dataset sampel anomali.
- `Dockerfile` & `requirements.txt` — Konfigurasi container dan dependensi Python.

---

## Cara Menjalankan

### 1. Prasyarat
- Python 3.8+
- Flask (`pip install -r requirements.txt`)

### 2. Konfigurasi Environment (`API_KEY`)
Server memerlukan `API_KEY` saat startup. Aktifkan `REQUIRE_KEY_POST=1` agar collector memeriksa kunci pada setiap `POST` dari ESP32. Gunakan perintah berikut untuk membuat kunci acak.
```bash
export API_KEY=$(python3 -c "import secrets; print(secrets.token_hex(16))")
```

### 3. Menjalankan Server
Gunakan skrip pembantu `run.sh`:
```bash
./run.sh
```
Atau manual:
```bash
export API_KEY="your_secret_key"
export DATASET_CSV=auto   # Opsional: 'auto' untuk mode demo CSV, atau 'off' untuk SQLite (data.db)
python3 app.py
```

Untuk collector live di homelab, masukkan pengaturan berikut ke environment container. Gunakan `API_KEY` yang sama pada ESP32.

```dotenv
REQUIRE_KEY_POST=1
AUTO_EXPORT_CSV=0
DATASET_CSV=off
```

`REQUIRE_KEY_POST` secara default `0` agar firmware lama tetap bisa mengirim. `AUTO_EXPORT_CSV` secara default `1` agar mode SQLite tetap membuat ulang `pzem.csv` saat startup dan setiap sampel diterima. Dengan `AUTO_EXPORT_CSV=0`, ekspor manual lewat `export_csv.py` tetap tersedia. Di mode dataset CSV baca-saja, ekspor otomatis selalu dilewati.

---

## Kontrak API & Integrasi

Lihat [API_CONTRACT.md](./API_CONTRACT.md) untuk spesifikasi respons JSON, parameter kueri (`limit`, `before_id`), dan aturan integrasi dengan aplikasi Flutter.
