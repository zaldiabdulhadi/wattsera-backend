# Kontrak API collector WattSerra

Dokumen ini adalah bentuk response yang **sedang dikonsumsi** aplikasi Flutter
(`lib/services/energy_api_client.dart` dan `lib/services/energy_server_discovery.dart`).
Kalau `server/app.py` diganti, ditulis ulang, atau dipindah ke backend lain,
semua aturan di bawah harus tetap dipenuhi. Kalau tidak, aplikasi akan gagal
polling, gagal menemukan collector, atau menampilkan data yang salah tanpa
error yang jelas.

Base URL: `http://<ip-lan>:5000` (port 5000, HTTP biasa di jaringan lokal).

Endpoint yang dipakai frontend:

| Endpoint | Pemakai | Fungsi |
| --- | --- | --- |
| `GET /api/data` | `EnergyApiClient.fetch`, `fetchHistory`, `fetchAllHistory` | polling bacaan terbaru + tarik riwayat |
| `GET /health` | `EnergyServerDiscovery._probe` | penanda collector saat scan jaringan |
| `POST /api/data` | ESP32 (bukan Flutter) | simpan satu sampel |
| `GET /` | tidak dipakai frontend (HTML dashboard manual) | — |

Semua response `application/json` UTF-8. Angka dikirim sebagai JSON number,
bukan string.

---

## 1. `GET /api/data`

Response utama frontend. Bentuknya **JSON array, urut `id` DESC** (baris
terbaru di index 0). Tanpa wrapper, tanpa `meta`, tanpa `next_cursor`.

```json
[
  {
    "id": 11416,
    "created_at": "2026-10-05T00:00:35",
    "voltage": 212.5,
    "current": 0.079,
    "power": 7.8,
    "energy": 0.724,
    "frequency": 50.0,
    "pf": 0.46
  },
  {
    "id": 11415,
    "created_at": "2026-10-05T00:00:30",
    "voltage": 212.4,
    "current": 0.08,
    "power": 7.9,
    "energy": 0.723,
    "frequency": 50.0,
    "pf": 0.46
  }
]
```

Schema per baris:

| Field | Tipe JSON | Contoh | Aturan |
| --- | --- | --- | --- |
| `id` | number (integer) | `11416` | unik, naik terus, **wajib ada** — dipakai sebagai cursor paging |
| `created_at` | string | `"2026-10-05T00:00:35"` | ISO-8601 waktu lokal, tanpa `Z`/offset, presisi detik |
| `voltage` | number | `212.5` | Volt |
| `current` | number | `0.079` | Ampere |
| `power` | number | `7.8` | Watt |
| `energy` | number | `0.724` | kWh, **register kumulatif** (frontend menghitung selisih per interval) |
| `frequency` | number | `50.0` | Hz |
| `pf` | number | `0.46` | power factor, **harus 0–1**; nama field harus `pf`, bukan `power_factor` |
| `is_demo` | boolean | `true` | opsional; ada dan bernilai `true` kalau baris berasal dari dataset CSV contoh. Frontend menyimpannya sebagai riwayat simulasi dan tidak mengunggahnya ke Supabase. |

Query params:

- `limit` — default 20, di-clamp maksimal 500. Tarik riwayat selalu memakai
  `limit=500`.
- `before_id` — hanya baris dengan `id < before_id` (halaman yang lebih lama).
  Frontend memakai `id` terkecil dari halaman sebelumnya sebagai `before_id`
  berikutnya.

Database masih kosong:

```json
[]
```

Aturan yang tidak boleh dilanggar:

- Aplikasi memilih `array[0]` sebagai bacaan terbaru. Kalau urutannya dibalik,
  data yang tampil jadi basi.
- Array kosong bukan sukses yang bisa dipakai: `fetch()` melempar
  “Belum ada data yang masuk dari ESP32.”
- Semua field di atas wajib ada dan bertipe JSON number. Nilai `null` atau
  string angka ditolak `EnergyReading.fromJson`. Baris rusak dilewati saat
  impor riwayat, tapi baris teratas yang rusak membuat polling gagal.
- `created_at` dibaca sebagai waktu lokal perangkat. Server dan HP harus satu
  zona waktu. Format ISO tetap wajib supaya `DateTime.tryParse` berhasil.
- Paging berhenti saat halaman kosong, halaman lebih pendek dari `limit`, atau
  baris tanpa `id`. Kalau `before_id` diabaikan server, impor berhenti di guard
  `maxPages=200` sehingga riwayat tidak lengkap.
- Nilai `energy` adalah register kumulatif dari PZEM, bukan energi per interval.

---

## 2. `GET /health`

Wajib untuk auto-discovery. Aplikasi menyapu blok `/24` di port 5000 dan
memanggil endpoint ini di setiap host yang menjawab.

```json
{
  "status": "ok",
  "service": "wattserra-collector",
  "rows": 11416,
  "last_seen": "2026-10-05T00:00:35",
  "source": "database"
}
```

Saat database kosong:

```json
{
  "status": "ok",
  "service": "wattserra-collector",
  "rows": 0,
  "last_seen": null,
  "source": "database"
}
```

Saat server menyajikan dataset CSV:

```json
{
  "status": "ok",
  "service": "wattserra-collector",
  "rows": 27000,
  "last_seen": "2026-12-04T11:11:39",
  "source": "csv",
  "dataset": "pzem_anomaly.csv",
  "read_only": true
}
```

Field `source`, `dataset`, dan `read_only` adalah tambahan yang tidak dipakai
frontend; field lama tetap wajib sama.

Aturan:

- `service` harus **persis** `"wattserra-collector"` (case-sensitive, exact
  match). Ini satu-satunya pembeda dari layanan lain yang kebetulan memakai
  port yang sama.
- `rows` adalah `MAX(id)`, bukan `COUNT(*)`, berupa angka.
- `last_seen` berupa string ISO yang bisa di-parse, atau `null` kalau belum ada
  data.
- HTTP 200, body JSON object, tanpa auth. Endpoint ini bisa dipanggil sampai
  254 kali dalam satu penyapuan, jadi harus cepat.

---

## 3. `POST /api/data`

Dipanggil ESP32, bukan Flutter. Body wajib berisi semua field dan berupa angka:

```json
{
  "voltage": 212.5,
  "current": 0.079,
  "power": 7.8,
  "energy": 0.724,
  "frequency": 50.0,
  "pf": 0.46
}
```

Sukses — **HTTP 201**:

```json
{
  "status": "ok",
  "saved_at": "2026-12-01T14:31:02"
}
```

Error:

| Kondisi | Status | Body |
| --- | --- | --- |
| Body bukan object JSON | 400 | `{"error":"Body harus JSON"}` |
| Field kurang | 422 | `{"error":"Field kurang","missing":["pf"]}` |
| Field bukan angka | 422 | `{"error":"Semua field harus angka"}` |
| Key salah (kalau auth POST diaktifkan) | 401 | `{"error":"API key salah atau tidak ada"}` |

Auth:

- Set `REQUIRE_KEY_POST=1` di environment untuk mewajibkan API key pada POST.
  Default-nya `0` untuk firmware lama.
- Kalau diaktifkan, server menerima `Authorization: Bearer <key>`,
  `x-api-key`, `apikey`, atau `?api_key=`.
- GET sengaja terbuka (tanpa key) supaya aplikasi bisa menemukan collector
  sendiri tanpa pengguna mengetik URL dan key.

Di mode dataset CSV, `POST /api/data` **ditolak** dengan HTTP 405 dan body
`{"error": "Mode dataset CSV bersifat baca-saja.", "read_only": true}`. Server
tidak membuka atau menulis `data.db` sama sekali.

---

## 4. Mode dataset CSV

`server/app.py` bisa menyajikan berkas CSV langsung, tanpa `data.db`:

```bash
DATASET_CSV=auto ./server/run.sh                  # pzem_anomaly*.csv terbaru
DATASET_CSV=/path/berkas.csv python3 server/app.py
DATASET_CSV=off ./server/run.sh                   # kembali ke data.db
```

`run.sh` memakai `auto` sebagai bawaan. Berkas dibaca dengan pemisah `;`,
desimal koma, dan UTF-8 + BOM (format `server/export_csv.py`). Setiap baris
yang disajikan lewat `GET /api/data` ditambahi `"is_demo": true`, sehingga
aplikasi menyimpannya sebagai riwayat simulasi dan tidak menyinkronkannya ke
Supabase. `id`, `created_at`, dan semua field angka tetap mengikuti kontrak di
atas. Paging `limit`/`before_id` bekerja sama seperti mode database.

Konsekuensi yang harus diketahui:

- Data CSV yang dipertahankan tanggal aslinya bisa berada di luar periode
  **Hari** di tab Analisis. Pilih **Minggu** untuk melihatnya.
- `POST` dari ESP32 ditolak selama mode CSV aktif.
- Mengganti isi berkas CSV saat server hidup cukup; cache dibuang otomatis
  berdasarkan mtime dan ukuran berkas.

---

## Checklist kalau server diganti

1. Port `5000`, path persis `/api/data` dan `/health`.
2. `GET /api/data` mengembalikan **array** JSON, `id` DESC, dengan field
   `id, created_at, voltage, current, power, energy, frequency, pf`.
3. `created_at` berformat ISO lokal `YYYY-MM-DDTHH:MM:SS` dan bisa di-parse.
4. `id` integer unik dan monoton, disertakan di setiap baris.
5. Dukung `limit` (cap 500) dan `before_id` dengan `id < before_id`.
6. Database kosong: `[]` untuk data, `null` untuk `last_seen`.
7. `/health` mengembalikan `service: "wattserra-collector"`, `rows`,
   `last_seen`, status 200.
8. Angka dikirim sebagai JSON number, `pf` di rentang 0–1.
9. POST membalas 201 `{status, saved_at}`; error tetap berbentuk
   `{"error": ...}`.
10. Mode CSV boleh menambahkan `is_demo: true` per baris dan menolak POST
    dengan 405, selama field wajib di atas tetap lengkap.
11. CORS: `Access-Control-Allow-Origin: *`, methods `GET, POST, OPTIONS`,
    headers `Content-Type, Authorization, x-api-key`.

## Contoh cepat

```bash
# bacaan terbaru (aplikasi memakai elemen pertama)
curl http://192.168.1.19:5000/api/data

# halaman riwayat paling lama dari id 11416
curl "http://192.168.1.19:5000/api/data?limit=500&before_id=11416"

# cek collector
curl http://192.168.1.19:5000/health

# kirim sampel seperti ESP32
curl -X POST http://192.168.1.19:5000/api/data \
  -H "Content-Type: application/json" \
  -d '{"voltage":212.5,"current":0.079,"power":7.8,"energy":0.724,"frequency":50.0,"pf":0.46}'
```
