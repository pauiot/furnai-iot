# Raspberry Pi: dedektör ve canlı panel

Bu klasördeki komutlar `raspberry-pi/` içinden çalıştırılır.

## Kurulum ve çalıştırma

```bash
python3 ../veri/hazirla.py   # veritabanı (ilk sefer)
bash setup_pi.sh             # Mosquitto + Python ortamı (ilk sefer)
bash panel.sh                # dedektör + panel, durdurmak için Ctrl+C
```

Tarayıcıda `http://<pi-adı>.local:8080`, Pi'nin kendisinde `http://localhost:8080`. İnternet gerekmez. Panelin kullanımı: [`panel/README.md`](panel/README.md).

Raspberry Pi 5 (2 GB) ve 64 bit Raspberry Pi OS ile denendi.

### Pi olmadan (Linux veya Mac)

Mosquitto'yu kurup başlatın (Ubuntu: `sudo apt install mosquitto`, Mac: `brew install mosquitto && brew services start mosquitto`), sonra:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
bash panel.sh
```

`ai-edge-litert` kurulamazsa `requirements.txt` içinden çıkarın. Dedektör aynı ağırlıklarla numpy'ye geçer. Bu yol Mac'te denenmedi.

## Klasörler

| Yol | Görevi |
|---|---|
| `guard/features.py` | 18 özelliğin hesaplanması (eğitimde de aynı kod kullanılır) |
| `guard/detector.py` | Karar: model, kurallar, ısıl model, sağlık göstergeleri, alarm mantığı |
| `guard/service.py` | Canlı servis: MQTT'den okur, sonucu MQTT'ye ve `results/` klasörüne yazar |
| `replay/replay.py` | Veritabanını MQTT'ye canlı gibi akıtır |
| `panel/` | Web paneli |
| `models/` | Eğitilmiş model ve eşikler, bkz. [`models/README.md`](models/README.md) |
| `tools/` | `monitor.py` akışı izler, `score_results.py` sonucu etiketlerle karşılaştırır, `bench.py` hızı ölçer |
| `ml/` | Modeli komut satırından eğitme (bilgisayarda, TensorFlow ister) |
| `data/` | Veritabanı buraya gelir, git'e eklenmez |

## Panelsiz kullanım

Üç terminalde:

```bash
.venv/bin/python -m guard.service --models models
.venv/bin/python tools/monitor.py --every 10
.venv/bin/python replay/replay.py --start 2026-11-25T05:00 --end 2026-11-25T14:10 --speed 300
```

Replay bitince servisi Ctrl+C ile durdurup `tools/score_results.py` ve `tools/bench.py` çalıştırılabilir.

| replay.py seçeneği | Anlamı |
|---|---|
| `--start`, `--end` | UTC zaman aralığı (atölye saati eksi 3) |
| `--speed` | 1 = gerçek zaman, 60 = 60 kat hızlı, 0 = beklemeden |
| `--max-gap` | Uzun boşlukları en fazla bu kadar saniye bekler |
| `--loop` | Bitince başa döner |
| `--dry-run` | MQTT yerine ekrana yazar |

## Dedektör nasıl karar verir?

| Parça | Neyi yakalar? |
|---|---|
| Veri kuralları | Eksik veri, donuk sıcaklık sensörü, sivri tepe, yeniden başlayan düğüm |
| Autoencoder (TinyML) | Yük ve titreşimdeki anormallikler |
| Isıl model | Yüke göre fazla ısınma |
| Sağlık göstergeleri | Takım aşınması, rulman bozulması |
| Alarm mantığı | Son 10 kesim saniyesinin 7'sinde eşik aşılırsa alarm; seviye bilgi, uyarı, kritik |

Dedektör yalnızca uyarır, makineyi durdurmaz.
