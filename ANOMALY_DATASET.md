# Dataset Anomali Sintetis PZEM ("Paket Serius")

Dokumen ini menjelaskan cara membuat dan memakai dataset hasil injeksi anomali
untuk benchmark Isolation Forest pada data penggunaan listrik kos 900 VA.

Tujuannya bukan sekadar menempelkan lonjakan daya. Dataset ini sengaja dibuat
**sulit**:

- ada pemakaian berdaya tinggi yang sepenuhnya wajar (hard normal, label 0);
- ada anomali yang justru berdaya rendah dan hanya terlihat dari jam/durasi;
- bentuk sinyal event dibuat bersiklus, bukan kotak rata.

Jadi model tidak bisa menebak anomali hanya dari ambang daya.

## File

| File | Isi |
|---|---|
| `pzem.csv` | Data asli, tidak diubah |
| `pzem_anomaly.csv` | Data hasil injeksi anomali + hard normal (format sama dengan asli) |
| `pzem_labels.csv` | Ground truth: `id;label;event_type;event_id;event_role;power_add_w` |
| `pzem_anomaly.html` | Laporan visual timeline + zoom per event |
| `pzem_anomaly.svg` | Timeline daya versi SVG |
| `inject_anomalies.py` | Script injeksi (stdlib saja) |
| `validate_pzem.py` | Script validasi hasil injeksi |
| `plot_anomalies.py` | Script plot (stdlib saja, tanpa matplotlib) |

## Cara menjalankan

```bash
python3 server/inject_anomalies.py
python3 server/validate_pzem.py
python3 server/plot_anomalies.py
```

Opsi injeksi:

```bash
python3 server/inject_anomalies.py --ratio 0.02 --seed 42
python3 server/inject_anomalies.py --input pzem.csv --output lain.csv
```

Hasil dengan `--seed 42` reproducible (MD5 file stabil).

## Memakai dataset di aplikasi Flutter

Collector bisa menyajikan `pzem_anomaly.csv` langsung tanpa menyentuh
`data.db`:

```bash
./server/run.sh                    # DATASET_CSV=auto (bawaan)
DATASET_CSV=off ./server/run.sh    # kembali ke data.db
```

Aplikasi akan menyambung seperti biasa, mengimpor seluruh riwayat, dan
menandai jam-jamnya sebagai `is_demo` supaya tidak ikut sinkronisasi Supabase.
Karena tanggal asli dipertahankan (2–4 Desember 2026), pilih periode
**Minggu** di tab Analisis untuk melihat anomali. Lihat juga
[`API_CONTRACT.md`](API_CONTRACT.md) bagian mode dataset CSV.

## Konsep: hard normal + anomali kontekstual

Sampling data adalah 10 detik. Semua event dibuat sebagai **event berdurasi**,
bukan satu titik. Event anomali minimal **4 menit (24 sampel)**; lonjakan satu
sampel lebih mirip inrush current motor yang normal.

Ada dua kelompok event:

1. **Hard normal (label 0)** — pemakaian wajar yang boleh berdaya tinggi:
   masak nasi sore, setrika normal, hair dryer pagi, TV/laptop malam, dan
   setrika + magicom bersamaan secara wajar. Baris ini sengaja diubah (daya
   ditambah) tetapi tetap label 0. Fungsinya sebagai confounder.
2. **Anomali kontekstual (label 1)** — kejadian tidak wajar yang baru terlihat
   dari konteks: durasi kegalan, jam tidak wajar, atau beban simultan yang
   mendekati trip MCB. Sebagian anomali justru berdaya rendah.

TV/laptop adalah **baseload normal** di kos ini, bukan anomali. Yang dibuat
sebagai hard normal adalah sesi TV/laptop malam yang panjang (90 menit).

Batas arus dijaga `MAX_CURRENT = 3,8 A` agar tetap aman untuk MCB 4 A
(900 VA). Jarak antar event minimal 60 sampel (10 menit), dan event tidak
menimpa glitch energi alami.

### Realisme bentuk sinyal

- **Setrika** memakai siklus termostat: nyala-mati dengan periode 40–70 detik
  dan duty cycle 55–75%. Tidak lagi berupa garis rata.
- **Magicom** punya fase masak lalu fase warm dengan daya jauh lebih kecil.
  Untuk anomali jam 3 pagi, 40% awal adalah fase masak, 60% sisanya warm.
- **Beban simultan** = magicom konstan + setrika yang bersiklus.
- **Anomali low-power** ada tiga: `forgot_iron`, `night_iron`, dan
  `night_magicom`. Rata-rata dayanya di bawah 370 W, jadi ambang daya saja
  tidak cukup.

## Event anomali (label 1)

Total **312 baris (2,002%)** dari 15.584 baris, terdiri dari **5 event**.
Semua minimal 4 menit.

| ID | `event_type` | Cerita | Tanggal | Durasi | Baris | Pmax | Pmean | Imax |
|---|---|---|---:|---:|---:|---:|---:|---:|
| E001 | `simultaneous_overload` | Setrika + magicom bersamaan | 2 Des 18:23–18:27 | 4 menit | 24 | 771,9 W | 682,4 W | 3,800 A |
| E002 | `night_magicom` | Masak nasi jam 3 pagi lalu warm | 3 Des 02:38–02:57 | 20 menit | 120 | 514,3 W | 262,4 W | 2,536 A |
| E003 | `simultaneous_overload` | Setrika + magicom bersamaan | 3 Des 18:16–18:20 | 4 menit | 24 | 790,8 W | 661,4 W | 3,800 A |
| E004 | `forgot_iron` | Setrika lupa dimatikan, low heat | 3 Des 20:08–20:24 | 16 menit | 96 | 309,1 W | 195,1 W | 1,552 A |
| E005 | `night_iron` | Setrika jam 2 pagi, low heat | 4 Des 01:46–01:54 | 8 menit | 48 | 345,0 W | 235,0 W | 1,687 A |

Kenapa ini anomali:

- `simultaneous_overload` hanya 4 menit, tetapi arus menembus **3,8 A**
  (95% dari batas 4 A) dan daya ~790 W (~89% dari 900 VA). Ini benar-benar
  near-trip, bukan sekadar "agak besar".
- `night_magicom` terjadi **jam 02:38**, lalu dibiarkan warm sampai selesai.
  Daya rata-ratanya hanya 262 W.
- `forgot_iron` dan `night_iron` berdaya rendah (Pmean 195 W dan 235 W), tetapi
  durasinya panjang / jamnya tidak wajar. Setrika normal di dataset ini hanya
  ~6 menit dan terjadi sore/malam.
- Semua anomali berada di jam yang direncanakan: `forgot_iron` 20–23,
  `night_iron` 01–03, `simultaneous_overload` 17–21, `night_magicom` 02–05.

## Event hard normal (label 0)

Total **1.500 baris** dari **10 event**. Ini pemakaian wajar, bukan anomali.

| ID | `event_type` | Cerita | Tanggal | Durasi | Baris | Pmax | Pmean | Imax |
|---|---|---|---:|---:|---:|---:|---:|---:|
| N001 | `normal_heavy_combo` | Setrika + magicom (normal) | 2 Des 16:05–16:11 | 6 menit | 36 | 648,3 W | 537,5 W | 3,205 A |
| N002 | `normal_magicom` | Masak nasi sore | 2 Des 19:14–19:32 | 18 menit | 108 | 483,5 W | 358,9 W | 2,379 A |
| N003 | `normal_iron` | Setrika normal | 2 Des 21:45–21:51 | 6 menit | 36 | 372,3 W | 261,7 W | 1,845 A |
| N004 | `normal_tv` | TV/laptop malam | 2 Des 22:10–23:40 | 90 menit | 540 | 96,0 W | 92,8 W | 0,479 A |
| N005 | `normal_hair_dryer` | Hair dryer pagi | 3 Des 06:31–06:36 | 5 menit | 30 | 571,7 W | 549,5 W | 2,912 A |
| N006 | `normal_heavy_combo` | Setrika + magicom (normal) | 3 Des 16:36–16:41 | 6 menit | 36 | 701,9 W | 587,6 W | 3,496 A |
| N007 | `normal_magicom` | Masak nasi sore | 3 Des 17:17–17:35 | 18 menit | 108 | 488,4 W | 343,0 W | 2,410 A |
| N008 | `normal_iron` | Setrika normal | 3 Des 19:07–19:13 | 6 menit | 36 | 366,6 W | 244,6 W | 1,793 A |
| N009 | `normal_tv` | TV/laptop malam | 3 Des 20:58–22:28 | 90 menit | 540 | 113,2 W | 103,9 W | 0,570 A |
| N010 | `normal_hair_dryer` | Hair dryer pagi | 4 Des 06:10–06:15 | 5 menit | 30 | 566,4 W | 542,0 W | 2,862 A |

Perhatikan N006: setrika + magicom normal mencapai **701,9 W / 3,496 A**,
lebih tinggi dari anomali low-power E004 (309 W) dan E005 (345 W). Ini bukti
bahwa ambang daya saja tidak cukup.

## Hasil injeksi

- Daya maksimum **790,8 W**, arus maksimum **3,800 A** (95% dari 4 A).
- Tegangan minimum data asli **203,2 V**; saat event berat turun sampai
  ~203,4–208,5 V. Drop tegangan wajar untuk kabel kos.
- Energi akhir naik dari **2,432 → 3,250 kWh** (**+0,818 kWh, +33,6%**).
  Kenaikan ini sebagian besar dari hard normal (TV 2×90 menit, kombo, hair
  dryer); anomali sendiri hanya 52 menit.
- Sebaran event: 2 Des = 4 event (1 anomali, 3 normal), 3 Des = 8 event
  (3 anomali, 5 normal), 4 Des = 3 event (1 anomali, 2 normal).

## Seberapa sulit dataset ini?

Uji cepat dengan aturan daya sederhana pada seluruh baris:

| Aturan | Recall anomali | Precision |
|---|---:|---:|
| `daya ≥ 370 W` | 30,8% | 25,5% |
| `daya ≥ 700 W` | 10,9% | 94,4% |

Aturan yang lebih masuk akal, `daya > 370 W selama minimal 24 sampel
berturut-turut`, hanya menangkap **3 dari 5 event** (E001, E002, E003).
E004 dan E005 lolos karena memang low-power. Aturan itu juga menghasilkan
5 false positive dari hard normal (magicom, setrika, hair dryer, kombo).

Artinya: model yang hanya melihat daya akan kesulitan. Untuk menangkap semua
anomali, model perlu memakai jam, durasi, siklus, dan konteks beban.

## Konsistensi fisik

Untuk setiap baris event (anomali maupun hard normal):

- `P = V × I × PF`
- `V` turun saat arus naik (drop tegangan kabel), tidak di bawah ~203 V
- `energi` kumulatif ikut naik sesuai tambahan daya dan tetap monoton
- `frekuensi` tidak diubah
- `id` dan `waktu` tidak diubah
- arus dibatasi 3,8 A (validator memeriksa batas 4 A)

Fase off termostat tidak mengubah nilai listrik, tetapi barisnya tetap bagian
event dan tetap berlabel sesuai event. Baris di luar event tidak berubah,
kecuali kolom energi kumulatif yang ikut bergeser.

Format file dipertahankan: UTF-8 BOM, delimiter `;`, desimal koma, LF.

## Memakai label

`pzem_labels.csv` memuat semua baris:

| Kolom | Arti |
|---|---|
| `id` | ID baris, sama dengan `pzem_anomaly.csv` |
| `label` | `1` = anomali, `0` = normal (termasuk hard normal) |
| `event_type` | Jenis event, kosong untuk baris biasa |
| `event_id` | `E###` untuk anomali, `N###` untuk hard normal |
| `event_role` | `anomaly`, `normal`, atau kosong |
| `power_add_w` | Tambahan daya sintetis (W), desimal koma; 0 saat fase off |

Contoh evaluasi Isolation Forest:

```python
# contamination disesuaikan dengan rasio anomali baris
model = IsolationForest(contamination=0.02, random_state=42)
model.fit(X)
pred = model.predict(X)  # -1 = anomali
```

## Saran fitur

Karena anomali bersifat kontekstual dan sebagian bersiklus, fitur mentah
`daya_w` saja tidak cukup. Gunakan:

- `hour`, `minute`, `sin/cos` jam (menangkap jam 2–3 pagi)
- `power_mean_1m`, `power_max_1m`, `power_std_1m`, `power_delta_1m`
- `power_cv_1m` atau `power_cv_5m` (menangkap siklus termostat)
- `on_off_count_5m` (jumlah transisi naik/turun)
- `current_mean_1m`, `current_max_1m` (mendekati trip MCB)
- `pf_mean_1m`
- `run_length_above_370` (durasi beban menengah berturut-turut)
- `warm_tail_ratio` (rasio daya akhir event terhadap daya puncak)
- agregasi window 1 menit, lalu evaluasi juga per event

Evaluasi sebaiknya memakai dua sudut:

1. **Per baris** — precision/recall terhadap label 1.
2. **Per event** — satu event dianggap terdeteksi jika ada cukup baris di
   dalamnya yang ditandai (misalnya ≥50% baris event). Ini lebih adil untuk
   anomali berdurasi panjang dan low-power.

Pisahkan juga metrik untuk hard normal: kalau model menandai N006 (kombo
701,9 W) atau N010 (hair dryer 566 W) sebagai anomali, berarti model masih
terjebak ambang daya.

## Batasan

- Data hanya 43,4 jam (2–4 Des 2026) dan 5 event anomali. Evaluasi per event
  masih sensitif; satu event salah sudah menggeser skor banyak.
- Baseline asli relatif bersih (median 42,8 W, maksimum 66,1 W), tanpa
  kulkas/standby yang bervariasi.
- Siklus termostat dan fase warm adalah model sederhana, bukan profil alat
  nyata per merek.
- Dataset ini cocok untuk benchmark dan evaluasi metode, bukan klaim performa
  dunia nyata.

## Catatan

- `server/data.db` tidak diubah. Dataset ini hanya untuk eksperimen berbasis CSV.
- Baris hard normal **sengaja diubah** tetapi berlabel 0. Jangan menganggap
  semua baris yang berubah sebagai anomali; pakai kolom `event_role`.
- Glitch energi alami di `id 12887` dipertahankan dan tidak dihitung sebagai
  anomali sintetis.
