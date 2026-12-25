# Vision — kusurlu/hasarlı parça muayenesi

## 1. Ne denetleniyor?

| Kontrol | Yöntem | Beklenen değer kaynağı |
|---|---|---|
| En × boy | Alt piksel kenar uydurma (`cv2.fitLine`), kalınlık paralaks düzeltmesi | QR `d=<en>x<boy>x<kal>` |
| Diklik (köşe açıları) | Kenar doğruları arası açı | 90° ± tolerans |
| Kenar kırığı / çentik | Kontur noktalarının kenar doğrusundan içeri sapması (mm), uzunluğu | Düz kenar |
| Delik sayısı (A yüzü) | Koyu daire bloğu tespiti, beklenen çaplar (5/8/15/35 mm) | QR `h=A<n>B<n>E<n>` |
| Kenar bandı var/yok | Üst kamerada sınırlı; yan kamera önerilir (kenar şeridi renk farkı) | QR `e=<maske>` |
| Yüzey kusuru (çizik, ezik, yanık, tozlu/lekeli, yırtılma) | Anomali modeli (PatchCore), yalnız iyi parçayla eğitilir | Model |
| Dekor yanlışlığı | Renk histogramı ↔ dekor referansı | QR `c=<dekor>` |

**Önemli tasarım kararı:** FurnAI her parçanın kimliğini, ölçüsünü, bant maskesini ve delik sayısını QR'da zaten
taşıyor. Bu yüzden vision "bu parça ne olmalıydı?" sorusunu tahmin etmez; QR'dan okur ve yalnız sapmayı ölçer.
Bu, klasik makine görmesini (ölçü, kırık, delik) kesin; yapay zekâyı (yüzey) dar ve denetlenebilir kılar.

## 2. Optik hesap

```
mm/piksel = görüş alanı genişliği (mm) / yatay piksel
lens odak (mm) ≈ sensör genişliği (mm) × çalışma mesafesi (mm) / görüş alanı (mm)
IMX296: 1456 px × 3,45 µm = 5,02 mm sensör genişliği
```

| Görüş alanı | IMX296 mm/px | 1 m mesafede lens | Uygun |
|---|---|---|---|
| 400 mm | 0,27 | 12,5 mm | Küçük parça, çekmece elemanı |
| 600 mm | 0,41 | 8,4 mm | Kapak, yan |
| 1000 mm | 0,69 | 5 mm | Yalnız kaba ölçü ve büyük kusur |

Daha uzun parça için: konveyör üzerinde enkoderle eşit aralıklı birden çok kare alınır ve yan yana birleştirilir
(Pico her `n` mm'de bir tetik üretir), ya da 5 MP+ kamera/çizgi tarama kamerası kullanılır.

**Paralaks:** kalibrasyon konveyör düzleminde yapılır. Parçanın üst yüzü kameraya `t` mm daha yakındır; ölçülen
boyut `(H − t) / H` ile düzeltilir (`H`: kamera–bant mesafesi). 1000 mm mesafede 18 mm plakada bu %1,8'lik bir hatadır
(600 mm parçada 10,8 mm!) — atlanırsa bütün ölçüler yanlış çıkar.

## 3. Işık

- **Düşük açılı (10–20°) iki LED bar**, karşılıklı: çizik, ezik, kenar kırığı gölge verir ve parlar.
- **Difüzörlü üst/kubbe ışık**: renk, dekor ve leke için.
- İki ayrı kare (biri düşük açı, biri yaygın) aynı tetikte art arda çekilebilir (Pico iki flaş darbesi üretir).
- Dış ışık kalkanı şarttır; aksi halde gün içindeki ışık değişimi anomali modelini bozar.

## 4. Akış

```
foto sensör ─► Pico: enkoder sayısı kaydı ─► +d mm sonra TETİK + FLAŞ ─► "TRIG seq us hız" (USB seri)
                                                  │
GS kamera (dış tetik) ─► picamera2 capture_request ─► (seq, kare, sensör zaman damgası)
   │
   ▼  inspect.py
 1 bozulma düzeltme + düzleme homografi (kalibrasyon)       → metrik görüntü (px/mm sabit)
 2 parça maskesi (bant arka planı, Otsu + morfoloji)         → en büyük kontur
 3 QR okuma (OpenCV QRCodeDetector, ham karede)            → FAI1 ayrıştır → beklenen
 4 ölçü: her kenara fitLine, köşe kesişimleri, paralaks      → en/boy/diklik
 5 kenar kırığı: kenar doğrusuna içeri sapma > 0,6 mm, ≥ 1 mm boyunca
 6 delik sayısı (bilgi amaçlı, A/B yüzü belirsizliği var)
 7 anomali: 256×256 kaplamalı karolar → Hailo/ONNX → ısı haritası → eşik → kusur blokları (mm²)
 8 karar: OK / NOK / İNCELE (güven aralığı içindeyse insan onayına)
   │
   ▼
 NOK/İNCELE: tam kare JPEG q92 + kusur kırpıntıları PNG + ısı haritası + meta.json
   ─► API /uploads/presign ─► HTTPS PUT (S3) ─► MQTT vision olayı {inspection_id, parça, kararlar, nesne anahtarları, sha256}
 OK: yalnız olay (ölçüler + skor); %1 örnek görsel (veri kayması ve yeniden eğitim için)
 Çevrimdışı: spool klasörü + outbox; bağlantı gelince sırayla yüklenir (kota aşılırsa önce OK örnekleri silinir)
```

## 5. Model yaşam döngüsü

1. **Gölge modu**: 2–4 hafta karar vermeden bütün NOK adayları + %5 OK kaydedilir.
2. **Etiketleme**: CVAT veya Label Studio (kendi sunucunuzda); sınıflar `chip, scratch, dent, burn, tearout,
   edge_band_missing, stain, dimension`.
3. **Eğitim**: GPU sunucuda `anomalib` (Apache-2.0) — yalnız iyi parça görüntüsüyle eğitilir; kusur etiketleri eşik
   seçimi ve doğrulama içindir. Hailo'da çalışacaksa **EfficientAD** (tamamen evrişimli, sorunsuz derlenir); CPU/GPU'da
   PatchCore (kNN bellek bankası Hailo'ya derlenmez — yalnız omurga Hailo'da, kNN CPU'da yapılabilir). Yeterli kusur örneği birikince (sınıf başına ~200+) bir segmentasyon
   modeli eklenebilir. **Lisans uyarısı:** Ultralytics YOLO AGPL-3.0'dır; kapalı kaynaklı ticari ürün için ticari
   lisans gerekir. Alternatif: Apache/MIT lisanslı modeller (RT-DETR türevleri, anomalib).
4. **Dışa aktarma**: ONNX → Hailo Dataflow Compiler (x86 Linux, Hailo geliştirici hesabı) → `.hef`. Hailo'ya
   uymayan katmanlar varsa ONNX Runtime CPU yolu (yavaş, ~1–3 sn/kare) kullanılır.
5. **Dağıtım**: `models/<ad>/<sürüm>/` + SHA-256; vision servisi sürümü her muayeneye yazar.
6. **İzleme**: operatör kararı (`operator_verdict`) ↔ model kararı karışıklık matrisi haftalık; anomali skor dağılımı
   kayarsa (yeni dekor, ışık değişimi) yeniden eğitim.

## 6. Kalibrasyon

`calibrate.py`: ChArUco tahta (A3, 7×5, kare 40 mm) bandın üzerine konur, farklı açılardan 15–25 kare ile iç
parametreler; sonra tahta düz bantta tek kare ile düzlem homografisi. Çıktı `calibration.npz` (K, dist, H, px_per_mm,
kamera yüksekliği). Kamera/lens yerinden oynarsa yeniden yapılır; vision servisi açılışta bilinen bir referans
parçayla ölçek doğrulaması yapar.
