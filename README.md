# FurnAI IoT — Makine verisi ve Vision mimarisi

> Durum: **tasarım + çalışır iskelet**. FurnAI web/masaüstü koduna dokunulmadı. FurnAI'ye bağlanan her adım
> (iş manifestosu, panel, abonelik kapısı) ayrı ADR ve iş paketi ister (§10).

Bu klasör üç şeyi içerir:

| Klasör | Ne | Dil |
|---|---|---|
| `edge/` | Raspberry Pi 5 üzerinde çalışan veri toplama ve uç işleme ajanı | Python 3.11+ (asyncio) |
| `controllers/` | CNC PC'de çalışan küçük ajanlar (Mach3 COM, Mach4 Lua) | Python (Windows), Lua |
| `vision/` | Global shutter kamera ile parça muayenesi + tetik/flaş için Pico yazılımı | Python, MicroPython |
| `server/` | MQTT, ingest, TimescaleDB şeması, görsel yükleme API'si, takım ömrü/bakım analitiği | Python, SQL |
| `deploy/` | systemd birimleri, cihaz sertifikası üretimi | sh |
| `docs/` | Donanım, devre şemaları, vision ayrıntısı | — |

---

## 1. Önce gerçekler: hangi veri nereden gelir?

İstenen verilerin bir kısmı makineden **ölçülür**, bir kısmı kontrol yazılımından **okunur**, bir kısmı ise makinenin
hiçbir yerinde yoktur ve **iş bilgisinden** (FurnAI) gelir. Bu ayrım mimarinin temelidir.

| Veri | Kaynak | Yöntem | Not |
|---|---|---|---|
| Anlık şebeke gücü, akım, gerilim, cosφ, kWh | Harici enerji analizörü (Eastron SDM630MCT, Siemens PAC2200…) | Modbus RTU / TCP | Makine ana beslemesine, elektrikçi takar. Pi şebekeye hiç dokunmaz. |
| İş mili gücü, akımı, torku, frekansı, DC bara gerilimi | Sürücü (Siemens SINAMICS V20 / G120 / V90) | V20/V90: Modbus RTU (RS-485). G120/S120: PROFINET → SINUMERIK OPC UA veya S7 PLC veya PN→Modbus ağ geçidi | **RS-485 hattında tek master olur.** Hat kontrolcü tarafından kullanılıyorsa Pi master olamaz → §1.1 |
| Sürücü modeli, firmware sürümü, nominal güç, seri no | Sürücü parametreleri (r0018 firmware, r0206 nominal güç, r0964 cihaz kimliği) | Açılışta bir kez okunur → `identity` | |
| Hangi takım takılı (T no) | Kontrolcü | SINUMERIK: OPC UA `actTNumber` · Mach4: `mc.mcToolGetCurrent` · Mach3: COM `GetCurrentTool` · Syntec: Remote API | Kontrolcü kapalıysa (DSP/Richauto): ATC sıkma/bırakma sinyali + iş manifestosundaki takım sırası |
| Takımın **ne olduğu** (spiral yukarı/aşağı, kompresyon, Ø, ağız sayısı, PCD/karbür) | **Hiçbir makinede yok** | FurnAI takım kütüphanesi: (müşteri, makine, T no) → takım tanımı | Sahada bir kez eşlenir, takım değişince operatör onaylar |
| Kontrol yazılımı ve sürümü (Mach3, Mach4, SINUMERIK, Syntec, NcStudio) | Kontrolcü ajanı | Ajan kendini ve sürümü bildirir | |
| Programlanan / gerçek ilerleme (feed), override % | Kontrolcü | OPC UA / Lua / COM | Gerçek ilerleme yoksa eksen konumunun türevi alınır |
| G-code satırı, program adı, **dosya SHA-256** | Kontrolcü + CNC PC ajanı | Ajan dosyanın hash'ini hesaplar | İşi tanımanın anahtarı (§4) |
| **Malzeme kalınlığı, malzeme, parça listesi, beklenen süre** | **Makinede yok** | FurnAI iş manifestosu (G-code hash → proje, parça, kalınlık, segment) | FurnAI dışı G-code'da en derin Z'den sezgisel tahmin |
| Sıcaklık | Sürücü soğutucusu (r0037), PT100 iş mili gövdesi, DS18B20 pano/ortam | Modbus, SPI (MAX31865), 1-Wire | |
| Titreşim (rulman sağlığı) | IEPE ivmeölçer iş mili gövdesinde | MCC 172 DAQ HAT, 25,6 kS/s | Takım aşınması ve rulman için en değerli sensör |
| Vakum masası basıncı, hava basıncı, kapı, acil stop, ATC sinyalleri | 4–20 mA / 24 V dijital | ADS1115 + şönt / optokuplör | Yalnız **okunur** |
| Baud rate, parite, Modbus adresi | **Ölçülen veri değil**, haberleşme ayarı | Yapılandırmadan `identity`'ye yazılır | Edge iletişim hata oranını ayrıca raporlar |
| Çalışma süresi | Sürücü çalışma sayacı + edge'in kendi sayaçları | Açık kalma, iş mili dönme, **kesim** süreleri ayrı tutulur | Bakım için anlamlı olan kesim süresidir |
| Alarm / hata kodları | Sürücü (r0947), kontrolcü | Olay olarak gönderilir | |

### 1.1 RS-485 tek master kuralı (çok önemli)

Modbus RTU hattında tek master bulunur. İki durum vardır:

1. **Sürücü analog (0–10 V) + dijital girişle sürülüyor** (Çin menşeli ATC router'ların çoğu böyledir) → RS-485 boştur,
   Pi master olur. En iyi senaryo.
2. **Kontrolcü sürücüyü Modbus ile sürüyor** → Pi asla ikinci master olmaz (çarpışma iş milini durdurabilir).
   Seçenekler: (a) hattı pasif dinleyen yüksek empedanslı yalıtımlı alıcı ile **dinleme modu** (master'ın sorduğu
   register'ları cevaplarıyla birlikte çözersiniz), (b) Modbus ağ geçidi, (c) veriyi kontrolcüden okumak.

Kod yalnız okuma fonksiyonlarını (FC03/FC04) içerir; yazma fonksiyonu bilerek yoktur. **Edge hiçbir koşulda makineyi
sürmez, parametre değiştirmez, G-code göndermez.** Bu, FurnAI'nin "native katman G-code üretmez/değiştirmez" kuralının
IoT karşılığıdır.

### 1.2 Kontrolcüye göre okuma yolu

| Kontrolcü | Yol | Zorluk |
|---|---|---|
| SINUMERIK 828D / 840D sl / ONE | OPC UA sunucusu (opsiyon lisansı: *Access MyMachine / OPC UA*) → `asyncua` | Kolay, en zengin veri (yük, takım, blok, alarm) |
| SINUMERIK 808D | OPC UA yok; sınırlı | Sürücü + enerji + sensörle çalışılır |
| Mach4 | Lua PLC betiği → localhost UDP → CNC PC ajanı → Pi | Orta |
| Mach3 | COM (`Mach4.Document` nesnesi, tarihî ad) → CNC PC ajanı | Orta; DRO numaraları sürüme göre doğrulanır |
| Syntec | Syntec Remote API / yeni sürümlerde MQTT | Orta |
| Weihong NcStudio, Richauto DSP | Dış API yok | Sürücü + enerji + sensör + ATC sinyali + manifesto |
| S7-1200/1500 PLC'li makineler | `python-snap7` (PUT/GET açık olmalı) | Kolay |

---

## 2. Genel mimari

```
 ATÖLYE (müşteri sahası)                                          SUNUCU (FurnAI IoT)
 ┌───────────────────────────────────────────────────────┐        ┌──────────────────────────────────────────┐
 │ CNC PC (Windows)                                      │        │                                          │
 │  Mach3/Mach4 ── Lua/COM ──► cnc_pc_agent.py ──UDP+HMAC─┐       │  Mosquitto/EMQX (MQTT 5, mTLS, ACL=CN)   │
 │                                 (dosya SHA-256)        │       │        │ $share/ingest/furnai/v1/#       │
 │ SINUMERIK ──── OPC UA (salt okunur kullanıcı) ─────────┤       │        ▼                                 │
 │                                                        │       │  ingest.py ──► TimescaleDB               │
 │ Sürücü V20 ─┐                                          ▼       │   (dedupe: cihaz+epoch+seq)  (hypertable,│
 │ Enerji ölç. ├─ RS-485 (yalıtımlı) ──► Raspberry Pi 5 EDGE      │                              sıkıştırma, │
 │ Titreşim ───┼─ MCC 172 (IEPE) ──────►  furnai-edge            │  api.py (FastAPI, Caddy mTLS)  1 dk agg) │
 │ PT100/DS18B20, 24V DI, 4-20mA ──────►  · durum makinesi        │   · /manifests/{sha256}                  │
 │                                       · segment (iş×takım)    │   · /uploads/presign ──► S3/MinIO        │
 │                                       · özellik çıkarımı      │   · /machines/{id}/health ◄── FurnAI     │
 │                                       · kenar anomali         │                                          │
 │                                       · SQLite outbox ─MQTT/TLS──────────►                               │
 │                                                        ▲       │  analytics/ (cron)                       │
 │ Konveyör: foto sensör, enkoder ─► Pico (tetik+flaş)   │       │   · tool_wear.py → tool_health           │
 │ GS kamera (CSI) ─► Raspberry Pi 5 VISION + AI HAT+    │       │   · maintenance.py → maintenance_alerts  │
 │                    furnai-vision: QR → beklenen ölçü ─┘       │  Grafana (iç izleme)                     │
 │                    ölçü/kenar/delik/anomali → kusur kanıtı ──HTTPS PUT (presigned)──► nesne deposu      │
 └───────────────────────────────────────────────────────┘        └──────────────────────────────────────────┘
                                                                     ▲ FurnAI Worker (sunucudan sunucuya token)
```

Neden bu seçimler:

- **MQTT + TLS + istemci sertifikası**: kesintili saha bağlantısında QoS1, son vasiyet (LWT) ile çevrimiçi durumu,
  cihaz başına sertifika ile ACL. Görseller MQTT'den **geçmez** (broker yükü); presigned HTTPS PUT ile doğrudan nesne
  deposuna gider, MQTT'de yalnız olay + nesne anahtarı + SHA-256 taşınır.
- **TimescaleDB (PostgreSQL)**: zaman serisi + ilişkisel müşteri/makine/takım modeli aynı veritabanında; sıkıştırma ve
  sürekli toplama yerleşik. FurnAI'nin bugünkü D1 deposu yüksek frekanslı zaman serisi için uygun değildir; uzun
  vadeli .NET/PostgreSQL hedefiyle de uyumludur.
- **Python (edge ve analitik)**: Pi'de `pymodbus`, `asyncua`, `picamera2`, OpenCV, Hailo, `daqhats` gibi bütün
  kütüphaneler birinci sınıf Python desteğine sahip. Darboğaz olursa (olası değil) yalnız ilgili adaptör Rust/Go'ya taşınır.

---

## 3. Uç (edge) işleme — Pi'de ne hesaplanır?

Ham veriyi sunucuya akıtmak yerine Pi şu indirgemeleri yapar (bant genişliği ~%95 azalır, kesintide veri kaybolmaz):

1. **Örnekleme** (10 Hz): sürücü, enerji ölçer, kontrolcü, sensörler tek bir anlık görüntüde (`snapshot`) birleşir.
   3 sn'den eski değer "yok" sayılır.
2. **1 sn pencereler**: sürekli büyüklükler için ort/min/maks, ayrık olanlar (takım, satır, program) için son değer.
   10 sn'de bir paket halinde `telemetry` konusuna gider.
3. **Durum makinesi**: `OFF → IDLE → SPINDLE_IDLE → AIR_CUT / CUTTING → TOOL_CHANGE → ALARM`.
   - `SPINDLE_IDLE` sırasında (iş mili dönüyor, eksen duruyor) **devire göre rölanti gücü** öğrenilir (EWMA, 1000 dev/dk
     kovaları). Kesim gücü = toplam güç − o devirdeki rölanti gücü. Bu, takım aşınmasının asıl sinyalidir.
4. **Segment** = (iş G-code hash'i × takım). Her segment kapanınca özet çıkar: kesim süresi, yol uzunluğu,
   net enerji, **özgül kesme enerjisi (J/mm)**, ortalama ilerleme ve override, beklenen süreye oran, titreşim, sıcaklık.
5. **Kenar anomalisi**: takım örneği başına ilk 5 segmentin medyan/MAD tabanı → sağlam z-skoru. Üst üste 3 segment
   z>4 ise anında `event` (örn. kırık/aşırı aşınmış takım). Olay anında son 60 sn'lik 10 Hz ham veri de `raw` olarak gider.
6. **Titreşim**: 10 sn'de bir 1 sn'lik 25,6 kS/s ölçüm → RMS, tepe, crest faktörü, basıklık, 10–1000 Hz hız RMS (mm/s,
   ISO 20816 yaklaşımı), 1×/2× devir harmonik genlikleri, yüksek frekans bant enerjisi (rulman). Ham dalga gönderilmez.
7. **Outbox (SQLite WAL)**: her mesaj önce diske, sonra MQTT'ye. Sunucu `(cihaz, epoch, seq)` ile tekrarı ayıklar.
   Disk kotası dolarsa önce telemetri, en son olay/segment silinir.

---

## 4. İş bilgisi: FurnAI ile bağ (malzeme kalınlığı, takım tipi buradan gelir)

FurnAI G-code'u kendisi üretir; yani her satırda hangi takımın, hangi ilerlemeyle, hangi kalınlıkta hangi parçayı
kestiğini bilir (`gcode-engine.js` zaten satır bazlı takım/hareket olayları çıkarıyor, parça kaydı
`FAI1;…;d=<en>x<boy>x<kal>;m=<malzeme>…` taşıyor).

**Önerilen bağ: G-code dosyasının SHA-256'sı.** G-code'a iş kimliği yorumu eklemek golden `.nc` çıktılarını bozar;
hash ise formatı değiştirmeden işi tanır.

```
FurnAI dışa aktarım ─► manifest { sha256, proje, malzeme, kalınlık,
                                  segments:[{line_from,line_to,tool,tool_type,diameter,feed,rpm,depth,
                                             cut_length_mm,expected_s,part_uids}] } ─► IoT API
CNC PC ajanı: yüklü dosyanın SHA-256'sı ─► Pi: GET /manifests/{sha256} ─► satır → segment eşlemesi
```

FurnAI dışı G-code için ajan dosyayı yükler, sunucu `server/ingest/manifest.py` ile yaklaşık manifest çıkarır
(takım değişimleri, F/S, yol uzunluğu, en derin Z).

---

## 5. Sunucu veri modeli (özet — tam şema `server/sql/001_schema.sql`)

```
customers (FurnAI tenant, bayi) ─┬─ sites ── machines ─┬─ machine_components (sürücü, ölçer, kontrolcü: model, fw, baud…)
                                 │                      ├─ devices (edge/vision, sertifika CN)
                                 │                      ├─ tool_instances (fiziksel takım ömrü: takıldı/söküldü/neden)
                                 ├─ tools (takım kütüphanesi: T no → tip, Ø, ağız, malzeme)
                                 └─ jobs (G-code sha256 → manifest)
Zaman serisi: telemetry (1 sn, hypertable) · telemetry_1m (sürekli toplama) · events (hypertable)
Özetler:      segments (iş×takım) · tool_health (aşınma indeksi, kalan ömür) · maintenance_alerts · maintenance_log
Vision:       vision_inspections · vision_defects (görseller nesne deposunda, anahtarları burada)
```

Saklama: ham 1 sn telemetri 90 gün (7 günden sonra sıkıştırılır), 1 dk toplama 3 yıl, segment/olay/vision süresiz.
Bu, veri madenciliği için gereken asıl birim olan **segment** tablosunu kalıcı ve küçük tutar.

Müşteri izolasyonu: her sorgu `customer_id` ile süzülür; bayi yalnız `dealer_id` eşleşen müşterileri görür
(FurnAI `dealer_customers` ilişkisiyle aynı). Cihaz, MQTT konusundaki kimliğini sertifikasından alır; müşteri/makine
eşlemesi sunucudaki kayıttan gelir (cihaz kendi müşterisini "söyleyemez").

---

## 6. Takım ömrü ve bakım — hangi sinyalden ne çıkar?

| Belirti | Fizik | Ölçü | Sonuç |
|---|---|---|---|
| Net kesim gücü ↑ (aynı malzeme, kalınlık, devir, ilerleme) | Körelen ağız daha çok kuvvet ister | Özgül kesme enerjisi J/mm | **Aşınma indeksi** = J/mm ÷ taze takım tabanı |
| Operatör override'ı ↓, kesim süresi ↑ | Kötü yüzey/yanık nedeniyle yavaşlatma | override ort., gerçek/beklenen süre | Aşınmanın insan tarafındaki izi |
| Titreşim 1×/2× ↑ | Dengesizlik, salgı, kırık ağız | harmonik genlik | Takım/pens/somun sorunu |
| Ani güç sıçraması + düşüş | Kırılma | kenar z-skoru | Anında olay |
| Rölanti gücü (aynı devirde) yavaş artış | Rulman sürtünmesi, yağlama | rölanti W @ devir | İş mili bakımı |
| Yüksek frekans bant enerjisi ↑, basıklık ↑ | Rulman hasarı başlangıcı | 5–12 kHz bant | İş mili rulman uyarısı |
| Sürücü soğutucu − ortam sıcaklığı ↑ | Fan/filtre tozlanması | ΔT trendi | Pano temizliği |
| Kesim saatleri | Üretici planı | sayaç | Planlı yağlama/bakım |

Kalan ömür (RUL): takım örneği boyunca `aşınma = 1 + a·L^b` (L: kümülatif kesim yolu, m) uydurulur, eşik (varsayılan
1,35) için L çözülür. Az veride aynı (takım tipi, Ø, malzeme) filosunun eğimi önsel olarak kullanılır. **Etiket** en
değerli veridir: operatör takımı söktüğünde nedeni (aşınma/kırılma/planlı) FurnAI'de seçer → `tool_instances.removal_reason`.
Birkaç yüz etiketten sonra LightGBM ile denetimli model kurulur (`analytics/tool_wear.py` bunun için özellik tablosu üretir).

---

## 7. Vision özeti (ayrıntı `docs/VISION.md`)

Konveyör → foto sensör → Pico (enkoderle konum, µs hassas tetik + LED flaş) → GS kamera dış tetik →
Pi 5: düzeltme (kalibrasyon) → **parça QR'ını oku** → FurnAI'den beklenen ölçü/kenar bandı/delik sayısı →
ölçü (alt piksel kenar uydurma), kenar kırığı (kenar çizgisinden sapma), delik sayısı, yüzey anomalisi
(PatchCore, Hailo AI HAT+ üzerinde) → OK / NOK / İNCELE → NOK/İNCELE ise tam görsel + kırpıntılar + ısı haritası
presigned PUT ile depoya, olay MQTT ile sunucuya. OK'lerin %1'i yeniden eğitim için örneklenir.

Kritik sınır: Raspberry Pi Global Shutter Camera 1456×1088'dir. 600 mm görüş alanında ≈0,41 mm/piksel →
ölçüde ±0,3 mm, 1 mm üstü kırıkta güvenilir. 2800 mm plaka veya 0,2 mm kusur için 5 MP+ USB3 endüstriyel kamera ya da
birden çok kamera gerekir (§VISION).

---

## 8. Güvenlik ve işletme

- Cihaz başına X.509: anahtar cihazda üretilir, hiçbir zaman dışarı çıkmaz; CSR sunucu CA'sı ile imzalanır
  (`deploy/provision.sh`). MQTT ve HTTPS aynı sertifika. İptal: CA CRL + `devices.status='revoked'`.
- Ağ: Pi'nin makine tarafı (eth0, CNC/OPC UA) ile internet tarafı (Wi-Fi/LTE/ikinci NIC) arasında **yönlendirme yok**.
  OPC UA için yalnız okuma yetkili kullanıcı.
- İşletim: Raspberry Pi OS Lite 64-bit, salt okunur kök (overlayfs), veri `/var/lib/furnai` (USB SSD önerilir; SD kart
  yazmada yıpranır), donanım watchdog, chrony ile saat (Pi 5'in RTC pil girişine ML-2020 pil takın), JSON log.
- Güncelleme: imzalı paket/konteyner ile OTA; model dosyaları sürümlüdür, her muayene kaydı `model_version` taşır.
- Kişisel veri: telemetri kişisel veri içermez; operatör adı yerine kimlik; kamera yalnız konveyörü görür
  (çalışan görüntüsü kadraja girmeyecek şekilde konumlandırılır — KVKK).
- Elektrik: şebeke tarafı (enerji ölçer, akım trafoları, 24 V besleme) yetkili elektrikçi işidir; acil stop ve güvenlik
  devrelerine dokunulmaz, sinyaller yalnız optokuplörle **dinlenir**.

---

## 9. Yol haritası

| Faz | İş | Çıkış ölçütü |
|---|---|---|
| 0 | Pilot makinede envanter: kontrolcü/sürüm, sürücü modeli, RS-485 boş mu, OPC UA lisansı var mı | Doldurulmuş `config.yaml`, doğrulanmış register haritası |
| 1 | Edge MVP: enerji ölçer + sürücü + kontrolcü → telemetri/segment; ingest + TimescaleDB + Grafana | 7 gün kesintisiz veri, kesintide kayıp yok |
| 2 | FurnAI manifest bağı (SHA-256), takım kütüphanesi eşleme, takım değişim nedeni girişi | Segmentlerin ≥%95'i manifestle eşleşir |
| 3 | Aşınma indeksi, bakım kuralları, alarmlar, FurnAI panelinde makine sağlığı | İlk 30 etiketli takım değişiminde indeks ↔ neden tutarlılığı |
| 4 | Vision gölge modu (karar vermez, kaydeder) 2–4 hafta; etiketleme; model eğitimi; eşikler | Kaçırma oranı < %2, yanlış alarm < %5 hedefi |
| 5 | Vision aktif mod, RUL modeli (LightGBM), filo karşılaştırması, OTA | — |

---

## 10. FurnAI tarafında gerekecek (ADR + iş paketi ister)

1. Dışa aktarılan her `.nc` için manifest üretimi — saf domain fonksiyonu (`gcode-engine` olaylarından), golden çıktıya
   dokunmadan; sunucuya gönderimi `platform()` portu üzerinden.
2. Makine sağlığı / takım ömrü / vision kusur ekranı; veri Worker → IoT API (sunucudan sunucuya token).
3. Takım değişim nedeni ve muayene kararı (operatör onayı) girişi — modelin etiket kaynağı.
4. Abonelikte zaten bulunan `vision` bayrağının IoT API'de kapı olarak kullanılması.
5. Yeni bağımlılık yok (FurnAI tarafında); IoT servisleri ayrı dağıtımdır.

---

## 11. Hızlı başlangıç

```bash
# Sunucu: kurulum, ekip yetkileri, yedek → server/kurulum/REHBER.md
server/kurulum/gonder.sh SUNUCU_IP YONETICI_ADI

# Edge (Pi 5)
sudo apt install -y python3-venv python3-picamera2 python3-opencv
python3 -m venv --system-site-packages /opt/furnai/venv
/opt/furnai/venv/bin/pip install -r edge/requirements.txt
sudo deploy/provision.sh edge-0001            # anahtar + CSR
cp edge/config.example.yaml /etc/furnai/edge.yaml   # düzenle
sudo cp deploy/furnai-edge.service /etc/systemd/system/ && sudo systemctl enable --now furnai-edge
```

Donanımsız testler (titreşim özellikleri, segment/J/mm, taban, manifest, QR, outbox, Modbus çözümleme, sentetik
görüntüde ölçü + paralaks + kenar kırığı):

```bash
pip install numpy pyyaml pymodbus==3.6.9 opencv-contrib-python-headless
python tests/test_core.py && python tests/test_vision.py
```

Ayrıntılı donanım ve devreler: [`docs/DONANIM.md`](docs/DONANIM.md) · Vision: [`docs/VISION.md`](docs/VISION.md) ·
Bütün mimari ve kod açıklaması (PDF, 31 sayfa): [`docs/FurnAI-IoT-Mimari.pdf`](docs/FurnAI-IoT-Mimari.pdf) —
yeniden üretmek için: `python docs/tools/build_pdf.py . docs/FurnAI-IoT-Mimari.pdf` (reportlab, macOS Arial/Menlo).

---

## Lisans

[MIT](LICENSE)
