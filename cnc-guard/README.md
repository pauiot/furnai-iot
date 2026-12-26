# CNC-Guard: CNC tezgâhı için TinyML tabanlı dijital ikiz

Mobilya atölyesindeki Mach3 kontrollü bir CNC router'ın verisini izleyen, anormal çalışmayı fark eden ve sonucu canlı bir panelde gösteren ders projesi. Karar Raspberry Pi 5 üzerinde, 7 KB'lık bir yapay zekâ modeli ve onu tamamlayan kurallarla verilir.

![Canlı panel: takım kırılması](dokumanlar/gorseller/panel_takim_kirilmasi.png)

> **Önemli:** Makinede henüz sensör yok. Makine hareketi gerçek kayıtlara ve gerçek G-code dosyalarına dayanır; yük, titreşim, sıcaklık ve vakum değerleri **sentetiktir**. Sonuçlar yöntemin çalıştığını gösterir, sahadaki başarıyı göstermez.

## Nasıl çalışır?

```mermaid
flowchart LR
  A[Veritabanı<br/>kayıtlı makine verisi] -->|replay.py| B((MQTT))
  B --> C[Dedektör<br/>TinyML + kurallar]
  C -->|skor ve alarm| B
  B --> D[Canlı panel<br/>tarayıcı]
  B --> E[Diğer ekipler<br/>servis, görüntü, güvenlik]
```

Kayıtlı veri, makine o anda çalışıyormuş gibi MQTT'ye akar. Gerçek sensörler takıldığında yalnızca verinin kaynağı değişir.

## Klasörler

| Klasör | İçinde ne var? |
|---|---|
| [`veri/`](veri/) | SQLite veritabanı (sıkıştırılmış) ve tabloların açıklaması |
| [`notebooklar/`](notebooklar/) | Veri analizi, model eğitimi ve sunum notebook'ları |
| [`raspberry-pi/`](raspberry-pi/) | Pi'de çalışan dedektör, veri akışı ve canlı panel |
| [`veri-uretimi/`](veri-uretimi/) | Veritabanını üreten kod |
| [`dokumanlar/`](dokumanlar/) | Raporlar ve ekipler için [entegrasyon rehberi](dokumanlar/ENTEGRASYON.md) |

## Nereden başlamalı?

- **Projeyi anlamak için:** [`notebooklar/1_ayrintili_analiz_ve_egitim.ipynb`](notebooklar/1_ayrintili_analiz_ve_egitim.ipynb). Çıktıları kayıtlı, çalıştırmadan okunabilir.
- **Kendi modülünü bağlamak için:** [`dokumanlar/ENTEGRASYON.md`](dokumanlar/ENTEGRASYON.md).
- **Paneli çalıştırmak için:** aşağıdaki adımlar.

## Hızlı kurulum (Raspberry Pi 5)

```bash
git clone -b cnc-guard --single-branch https://github.com/pauiot/furnai-iot.git cnc-guard
cd cnc-guard
python3 veri/hazirla.py          # veritabanını zip'ten çıkarır
cd raspberry-pi
bash setup_pi.sh                 # Mosquitto ve Python paketleri (yalnızca ilk sefer)
bash panel.sh                    # dedektör + panel
```

Aynı ağdaki bir tarayıcıda `http://<pi-adı>.local:8080` adresini açın. Ayrıntılar ve Pi olmadan çalıştırma: [`raspberry-pi/README.md`](raspberry-pi/README.md).

## Sonuçlar

| Ölçüm | Değer |
|---|---|
| Model | Autoencoder, 966 parametre, INT8, 7.000 bayt |
| Ayırt etme başarısı (test, saniye bazında AUC) | 0,935 (1 = kusursuz, 0,5 = yazı tura) |
| Yakalanan arıza olayı | 25 olayın 25'i |
| Takım kırılması | yaklaşık 4 saniyede |
| Vakum pompası arızası | yaklaşık 2 saniyede |
| Soğutma fanı arızası | yaklaşık 84 dakikada (ısınma yavaş) |
| Rulman bozulması | arıza etiketinden 6 saatten fazla önce ilk uyarı |
| Yanlış alarm (test günleri) | günde 4,8 |
| Raspberry Pi 5'te model süresi / bellek | 6,6 µs / 50 MB |

Model her eğitildiğinde sayılar biraz değişir. Yanlış alarm sayısı gerçek bir atölye için hâlâ yüksektir.

## Sınırlar

- Model, veriyi üretirken kullanılan fiziği öğrenmiştir. Gerçek sensör verisiyle yeniden eğitilmeli, eşikler yeniden seçilmelidir.
- Takım aşınması tek bir saniyeden zor anlaşılır; bunun için ayrı bir yük göstergesi vardır.
- Titreşim özellikleri veri setinde hazır gelir. Gerçek sensörde FFT adımının eklenmesi gerekir.
