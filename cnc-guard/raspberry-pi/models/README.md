# Model dosyaları

Kaggle'da `notebooklar/1_ayrintili_analiz_ve_egitim.ipynb` ile eğitildi (22 Aralık 2026, TensorFlow 2.21).

| Dosya | İçeriği |
|---|---|
| `ae_int8.tflite` | Pi'de çalışan INT8 autoencoder (18 > 16 > 8 > 4 > 8 > 16 > 18) |
| `ae_float.npz` | Aynı modelin ağırlıkları, LiteRT yoksa numpy ile kullanılır |
| `scaler.json` | Özelliklerin ortalaması ve standart sapması |
| `thermal.json` | Yüke göre beklenen sıcaklık modelinin katsayıları |
| `baselines.json` | Program ve G-code satırına göre normal yük, sağlam rulman titreşimi |
| `thresholds.json` | Alarm eşikleri |
| `train_report.json` | Eğitim özeti |

Bu dosyalar bir bütündür: modeli yenilerken yedisini birlikte değiştirin. `guard/features.py` değişirse model yeniden eğitilmelidir.
