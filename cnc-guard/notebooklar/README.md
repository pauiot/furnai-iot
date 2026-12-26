# Notebook'lar

| Dosya | Kime göre? | Durum |
|---|---|---|
| `1_ayrintili_analiz_ve_egitim.ipynb` | Teknik ayrıntı isteyenler. Veri analizi, eğitim, Isolation Forest karşılaştırması, değerlendirme | Kaggle çıktıları kayıtlı |
| `2_sunum.ipynb` | Sunum. Altı soru, sade grafikler | Çıktısız, çalıştırılması gerekir |

Pi'deki model (`raspberry-pi/models/`) birinci notebook'ta eğitildi. İkinci notebook kendi modelini yeniden eğittiği için sayıları biraz farklı çıkar.

## Kaggle'da çalıştırma

1. `python3 veri/hazirla.py --kaggle` ile `veri/cnc_guard_kaggle_data.zip` dosyasını oluşturun.
2. Kaggle'da **Create > New Dataset** ile bu dosyayı yükleyin.
3. **Create > New Notebook > File > Import Notebook** ile notebook'u açın, **Add Input** ile veri setini ekleyin.
4. **Save Version > Save & Run All** seçin.

Birinci notebook sonunda `cnc_guard_models.zip` üretir. İçindekiler Pi'deki `models/` klasörüne kopyalanır.

## Bilgisayarda çalıştırma

```bash
python3 veri/hazirla.py
pip install -r notebooklar/requirements.txt
jupyter lab notebooklar
```

Notebook'lar veritabanını ve `guard/` kodunu kendileri bulur.
