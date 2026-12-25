# Donanım, bağlantı ve devreler

> Şebeke gerilimi (230/400 V) ile yapılan her bağlantı **yetkili elektrikçi** işidir. Pi ve sensör devreleri yalnız
> 24 V DC ve altında çalışır. Makinenin güvenlik devrelerine (acil stop, kapı kilidi) **bağlanılmaz**, yalnız
> optokuplörle dinlenir.

## 1. Malzeme listesi

### 1.1 CNC veri kutusu (makine başına)

| # | Parça | Örnek | Neden |
|---|---|---|---|
| 1 | Raspberry Pi 5, 8 GB | — | Edge ajanı |
| 2 | Aktif soğutucu + IP54 DIN ray kutu, filtreli fan | — | Atölye tozu ve 40 °C üstü pano |
| 3 | 24 V DIN güç kaynağı 60 W | Mean Well HDR-60-24 | Pano 24 V'u yoksa |
| 4 | 24 V → 5 V 5 A DIN buck | Mean Well DDR-30G-5 veya eşdeğeri | Pi 5 tam USB akımı için 5 A ister |
| 5 | USB SSD (128 GB+) | — | Outbox ve log; SD kart yıpranır |
| 6 | ML-2020 RTC pili | — | Elektrik kesintisinden sonra doğru zaman damgası |
| 7 | Yalıtımlı USB–RS485 dönüştürücü (FTDI + 2,5 kV yalıtım) | Waveshare USB TO RS485 (B), Moxa UPort 1150I | Sürücü gürültüsünden Pi'yi korur |
| 8 | Enerji analizörü + 3 ayrık çekirdek akım trafosu | Eastron SDM630MCT V2 Modbus / Siemens PAC2200 | Makinenin toplam gücü, cosφ, kWh |
| 9 | IEPE ivmeölçer 100 mV/g, mıknatıslı taban | Endüstriyel IEPE (PCB, Wilcoxon, Hansford…) | Rulman ve takım titreşimi |
| 10 | MCC 172 DAQ HAT (2 kanal IEPE, 51,2 kS/s, 24 bit) | Digilent/MCC 172 | IEPE beslemesi dahili; `daqhats` Python kütüphanesi |
| 11 | PT100 (3 telli, yapışkan/vidalı) + MAX31865 kartı | Adafruit MAX31865 | İş mili gövde sıcaklığı |
| 12 | DS18B20 (×2) | — | Pano ve ortam sıcaklığı |
| 13 | 4 kanal 24 V dijital giriş, IEC 61131-2 | ISO1212 tabanlı kart veya PC817 modülü | ATC sıkma, hava basıncı, kapı, acil stop dinleme |
| 14 | ADS1115 16 bit ADC + 150 Ω hassas şönt | — | 4–20 mA vakum/hava basınç sensörü |
| 15 | Ekranlı bükümlü çift kablo (RS-485), 120 Ω sonlandırma | Belden 3105A eşdeğeri | |
| 16 | Ferrit, TVS (SMBJ26A 24 V hattı için), 1 A sigorta | — | Sürücü (VFD) gürültüsü |

### 1.2 Vision istasyonu (hat başına)

| # | Parça | Örnek | Neden |
|---|---|---|---|
| 1 | Raspberry Pi 5, 8 GB + aktif soğutucu | — | |
| 2 | Raspberry Pi AI HAT+ (Hailo-8, 26 TOPS) | — | PatchCore/YOLO gerçek zamanlı. PCIe'yi kullanır → depolama USB SSD |
| 3 | Raspberry Pi Global Shutter Camera (IMX296, 1456×1088, C/CS) | — | Hareketli parçada bulanıklıksız görüntü |
| 3b | (Yüksek çözünürlük gerekirse) USB3 GS kamera 5 MP (IMX264/IMX250) | Basler ace 2, IDS uEye | 0,2 mm/piksel ve geniş alan |
| 4 | C-mount lens, düşük bozulmalı | 6 / 8 / 12 mm (çalışma mesafesine göre, §VISION) | |
| 5 | Pi 5 için 22→15 pin CSI kablo | — | Pi 5 mini CSI konnektörü |
| 6 | Raspberry Pi Pico (RP2040) | — | µs hassas tetik, flaş, enkoder sayımı |
| 7 | Yansımalı foto sensör 24 V PNP | — | Parça girişini algılar |
| 8 | Konveyör enkoderi 24 V HTL veya 5 V TTL, 1000 p/r | — | Parçanın konumu ve hızı |
| 9 | 24 V LED bar ışık ×2 (düşük açı) + difüzörlü üst ışık | — | Çizik/kırık için yatay ışık, renk için yaygın ışık |
| 10 | Flaş sürücü: lojik seviyeli N-MOSFET (IRLB8721) veya hazır strobe kontrolcü | Gardasoft eşdeğeri | Kısa pozlamada yeterli ışık |
| 11 | 6N137 hızlı optokuplör ×2, PC817 ×1 | — | Enkoder ve sensör yalıtımı |
| 12 | Kamera ve ışık tutucu alüminyum profil, ışık kalkanı (dış ışığı keser) | — | Tekrarlanabilir görüntü için şart |

Fiyatlar tedarikçi ve kura göre çok değiştiği için listede yok; en pahalı kalemler enerji analizörü, IEPE sensör + MCC 172
ve (seçilirse) endüstriyel kameradır.

## 2. Güç dağıtımı

```
Pano 24 V DC ──F1 1A──┬──TVS SMBJ26A──GND
                      ├──► 24V→5V 5A buck ──► Pi 5 USB-C (veya 5V GPIO pin 2/4 + GND, PD müzakeresi yok)
                      ├──► Dijital giriş kartı (saha tarafı)
                      ├──► Foto sensör, enkoder
                      └──► LED ışık (flaş MOSFET üzerinden)
```

Pi 5'i 5 V GPIO pininden besliyorsanız `/boot/firmware/config.txt` içine `usb_max_current_enable=1` ekleyin
(yalnız kaynak gerçekten 5 A veriyorsa). USB SSD + Hailo ile toplam ~12–15 W.

## 3. RS-485 hattı

```
 Pi (USB-RS485, yalıtımlı)      Enerji ölçer (ID 2)         Sürücü V20 (ID 1, hattın sonu)
   A(+) ─────────────────────────── A ─────────────────────────── P+
   B(−) ─────────────────────────── B ─────────────────────────── N−
   GND(yalıtımlı) ───────────────── GND ───────────────────────── 0V
 [120 Ω]                                                        [120 Ω] (V20'de dahili, DIP/parametre)
 Ekran: yalnız Pi tarafında toprağa (tek nokta)
```

- Papatya zinciri, yıldız yok. İki uçta 120 Ω. Hat boştayken bias (çoğu yalıtımlı dönüştürücüde dahili).
- A/B adlandırması üreticiler arasında terstir. Haberleşme yoksa önce A/B'yi çaprazlayın.
- SINAMICS V20 Modbus ayarı (sürücü kılavuzundan doğrulayın): `P0700=5`, `P1000` (setpoint kaynağı mevcut düzende
  kalmalı — biz yalnız okuyoruz), `P2010` baud, `P2021` Modbus adresi, `P2014` telegram kesme süresi. **Sürücü analog
  girişten sürülüyorsa komut/setpoint kaynağını değiştirmeyin**; Modbus erişimi okuma için yeterlidir.
- Aynı hattaki bütün cihazlar aynı baud/pariteyi kullanır (örn. 9600 8E1 veya 19200 8E1).

## 4. 24 V dijital giriş (dinleme) devresi

ISO1212 kartı önerilir. Ayrık kurulum için kanal başına:

```
 Saha sinyali 24V ──R1 4k7──┬──► PC817 anot (1)          Pi 3V3
                            │                             │
                     D1 1N4148 (ters, koruma)            R2 10k
                            │                             │
 Saha 0V ───────────────────┴──► PC817 katot (2)   PC817 kolektör (4) ──┬──► GPIO (örn. 17)
                                                   PC817 emiter (3) ──── Pi GND
```

LED akımı ≈ (24 − 1,2) / 4700 ≈ 4,9 mA. Sinyal varken GPIO **LOW** olur (ters lojik) → yazılımda
`DigitalInputDevice(pin, pull_up=True)` aktif-düşük okur. Acil stop gibi güvenlik sinyalini dinlerken mevcut
kontağa paralel değil, **ayrı yardımcı kontaktan** alın.

## 5. Sıcaklık

- DS18B20: veri → GPIO4, 4,7 kΩ pull-up 3V3'e. `config.txt`: `dtoverlay=w1-gpio,gpiopin=4`.
- MAX31865 (PT100, 3 telli, referans 430 Ω): SPI0 — SCLK GPIO11, MOSI GPIO10, MISO GPIO9, CS GPIO5. Kart üzerindeki
  3 telli köprüleri lehimleyin.

## 6. 4–20 mA sensör

```
 Sensör + ── 24V                 ADS1115 (VDD 3V3, I2C 0x48)
 Sensör − ──┬── A0
           R 150 Ω (%0,1)  →  4 mA = 0,60 V, 20 mA = 3,00 V
            └── GND (ortak)
```

Yazılımda 0,6 V altı "kablo kopuk" sayılır.

## 7. Titreşim

- IEPE sensör iş mili gövdesine, rulmana yakın, radyal yönde. Mıknatıslı taban düz ve boyasız yüzeye; mümkünse
  yapışkan ped veya M6 saplama (yüksek frekans için daha iyi).
- Kablo motor kablosundan ayrı kanalda; MCC 172 IEPE beslemesini (yazılımda açılır) verir.
- Sabit referans ölçüm: her gün aynı devirde (örn. 18000 dev/dk) kesimsiz 10 sn çalıştırma → rulman trendi
  bu referanstan çıkarılır (`maintenance.py`).

## 8. Vision tetik ve flaş devresi

```
 Foto sensör 24V PNP ── 6N137/PC817 ──► Pico GP2 (giriş, kesme)
 Enkoder A/B (HTL 24V) ── 6N137 ×2 ──► Pico GP4, GP5 (PIO sayaç)
 Pico GP15 ── R 1k ──┬──► GS kamera XTR pedi (1,8 V lojik, aktif düşük)
                     R 1k2
                     └── GND          → 3,3 V × 1,2/2,2 ≈ 1,8 V
 Pico GP14 ── R 47 Ω ──► MOSFET kapısı (IRLB8721), kapı–GND 10 kΩ
                          Drain ── LED bar (−);  LED bar (+) ── 24 V;  Source ── GND
 Pico USB ── Pi 5 USB (seri: "TRIG <seq> <us> <mm/s>")
```

- Raspberry Pi GS kamerada dış tetik için kart üzerindeki XTR pedine tel lehimlenir ve Raspberry Pi belgelerinde
  belirtilen direnç sökülür; ardından `imx296` sürücüsünün `trigger_mode` parametresi açılır. Pozlama süresi tetik
  darbesinin genişliğiyle belirlenir. (Kartı değiştirmeden önce güncel Raspberry Pi kamera belgesindeki adımları
  doğrulayın; değişiklik garanti dışı bırakabilir.)
- LED darbesi pozlamayı kapsamalı: flaş tetikten ~20 µs önce başlar, pozlamadan ~20 µs sonra biter.
- Bulanıklık sınırı: `hız × pozlama ≤ 0,5 × piksel boyu`. 0,5 m/s ve 0,4 mm/piksel → pozlama ≤ 400 µs. Bunun için
  kısa süreli aşırı sürülen (overdrive) flaş ışığı gerekir.

## 9. EMC ve yerleşim

- Pi kutusunu sürücüden (VFD) ve motor kablolarından en az 30 cm uzağa koyun; sinyal ve güç kabloları ayrı kanalda.
- Bütün saha arayüzleri yalıtımlı (RS-485, dijital giriş, enkoder). Pi'nin GND'si saha 0V'una doğrudan bağlanmaz.
- Ekranlar tek noktadan topraklanır.
- Aktif soğutucu olmadan Pi 5 + Hailo sürekli yükte kısıtlanır (throttling).
