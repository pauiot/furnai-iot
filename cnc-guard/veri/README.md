# Veritabanı

`cnc_digital_twin.zip` içinde tek bir SQLite dosyası vardır: `cnc_digital_twin.sqlite` (182 MB). GitHub 100 MB'tan büyük dosya kabul etmediği için sıkıştırılmış olarak durur.

```bash
python3 veri/hazirla.py            # raspberry-pi/data/ klasörüne çıkarır
python3 veri/hazirla.py --kaggle   # ayrıca Kaggle'a yüklenecek paketi hazırlar
```

Veritabanı, tezgâhın 16–28 Kasım 2026 arasındaki çalışmasını tutar. Makine çalışırken her saniye, boştayken 5 saniyede bir satır vardır.

## Ortak anahtar: `ts_ms`

Bütün tablolar aynı zaman damgasını kullanır: UTC, epoch milisaniye. Saniyelik tablolarda tam saniyeye yuvarlıdır (`ts_ms % 1000 = 0`). Atölye saati UTC'den 3 saat ileridir.

## Tablolar

| Tablo | Ne tutar? | Satır |
|---|---|---|
| `controller_telemetry` | Makine hareketi: konum, hız, program, G-code satırı, durum | 237.792 |
| `sensor_telemetry` | Spindle yükü, akım, sıcaklık, vakum, titreşim | 237.486 |
| `labels` | Doğru cevaplar: arıza var mı, türü, takım aşınması | 237.792 |
| `jobs`, `programs`, `tools` | İşler, G-code programları, takımlar | 657, 6, 6 |
| `anomaly_events` | Arıza olayları: tür, başlangıç, bitiş | 25 |
| `machine_events`, `maintenance_log` | Olay günlüğü, bakım kayıtları | 2.757, 9 |
| `vibration_snippets` | Ham titreşim parçaları (6400 Hz, 2048 örnek) | 2.702 |
| `mach3_real_raw`, `mach3_real_vbs_log` | Gerçek Mach3 kayıtları (kişisel bilgiler silinmiştir) | 61.947 |
| `nodes`, `dataset_info`, `doc_*` | Düğümler ve veritabanının kendi açıklamaları | |

`v_ml_features` ve `v_ml_cutting` görünümleri üç ana tabloyu hazır birleştirir.

## Gerçek mi, sentetik mi?

| Veri | Kaynağı |
|---|---|
| Makine hareketi, 28 Kasım (1.523 saniye) | Gerçek Mach3 kaydı |
| Makine hareketi, diğer günler | Simülasyon (3 gerçek, 3 üretilmiş G-code programı) |
| Bütün sensör değerleri | Sentetik |
| Arızalar ve etiketler | Sentetik, bilerek eklendi |

## Bölünme

| Bölüm | Günler | Arızalı saniye |
|---|---|---|
| `train` | 16–19 Kasım | %5,2 |
| `validation` | 20 ve 23 Kasım | %36,0 |
| `test` | 24–28 Kasım | %26,2 |

**`labels` tablosunu modele girdi olarak vermeyin.** `tool_wear` ve `bearing_degradation` gibi sütunlar cevabın kendisidir.

## Örnek sorgu

```python
import sqlite3, pandas as pd
con = sqlite3.connect('raspberry-pi/data/cnc_digital_twin.sqlite')
df = pd.read_sql("""
    SELECT c.ts_ms, c.state, c.gcode_line, s.spindle_load_pct, s.vib_rms_g, l.anomaly_type
    FROM controller_telemetry c
    JOIN sensor_telemetry s USING (ts_ms)
    JOIN labels l USING (ts_ms)
    WHERE c.ts_utc BETWEEN '2026-11-24T11:15:00' AND '2026-11-24T11:16:00'
""", con)          # takım kırılması: 14:15:27 atölye saati
```
