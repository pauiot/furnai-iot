# Entegrasyon rehberi

Modüller birbirine MQTT ile bağlanır, veriler ortak zaman damgasıyla (`ts_ms`) eşleşir.

## 1. Zaman damgası kuralı

- `ts_ms`: UTC, epoch milisaniye, tam sayı.
- `ts_utc`: aynı anın okunabilir hali, `2026-11-24T11:15:25.000Z`.
- Saniyelik veriyle eşleştirmek için kendi zamanınızı saniyeye yuvarlayın: `(ts_ms // 1000) * 1000`.
- Atölye saati = UTC + 3.

**Replay sırasında dikkat:** `ts_ms` verinin Kasım 2026'daki orijinal zamanıdır, mesajın gönderildiği an `replay_wall_ms` alanındadır. Canlı kamera görüntüsünü eski `ts_ms` ile eşleştirmeyin.

## 2. MQTT konuları

Broker: Pi üzerinde Mosquitto, port 1883. Bütün mesajlar JSON.

| Konu | Yayınlayan | İçeriği |
|---|---|---|
| `atolye/cnc01/controller` | replay | Konum, hız, program, G-code satırı, durum |
| `atolye/cnc01/sensors` | replay | Yük, akım, sıcaklık, vakum, titreşim |
| `atolye/cnc01/events` | replay | İş başladı, acil stop, takım değişti |
| `atolye/cnc01/ml` | dedektör | Her saniyenin skoru, göstergeleri, seviyesi |
| `atolye/cnc01/alarms` | dedektör | Alarm başladı veya bitti |
| `atolye/cnc01/replay` | replay | Oynatma durumu ve hızı |
| `atolye/cnc01/control` | panel | Duraklat, devam, hız, arızaya git |

Doğru cevaplar (`labels`) bilerek yayınlanmaz.

### Örnek: `ml`

```json
{"ts_ms": 1795518925000, "ts_utc": "2026-11-24T11:15:25.000Z", "job_id": "J-20261124-0448",
 "program_id": "PRG-RAF", "state": "RUN", "in_cut": true, "ae_score_ema": 0.0419,
 "temp_resid_c": null, "tool_load_ratio": 0.959, "bearing_ratio": 0.678,
 "level": 0, "level_name": "normal", "alarms": [], "top_features": null, "proc_us": 132.7}
```

`level`: 0 normal, 1 bilgi, 2 uyarı, 3 kritik. Değer hesaplanamıyorsa `null` gelir.

### Örnek: `alarms`

```json
{"ts_ms": 1795518931000, "ts_utc": "2026-11-24T11:15:31.000Z", "degisim": "BASLADI",
 "alarm": "KESIM_YUKU_YOK_TAKIM_KIRIK_SUPHESI", "seviye": "kritik",
 "job_id": "J-20261124-0448", "program_id": "PRG-RAF", "bilgi": null}
```

`degisim`: `BASLADI` veya `BITTI`. `ANORMAL_CALISMA` alarmında `bilgi`, en çok sapan sinyalleri taşır.

| Alarm | Anlamı |
|---|---|
| `ANORMAL_CALISMA` | Model yük veya titreşimde anormallik gördü |
| `KESIM_YUKU_YOK_TAKIM_KIRIK_SUPHESI` | Kesim sırasında yük kayboldu |
| `VAKUM_DUSUK` | Plakayı tutan vakum düştü |
| `SPINDLE_SOGUTMA_SORUNU` | Spindle yüke göre fazla ısındı |
| `TAKIM_ASINMASI_OLASI` | Aynı kesim daha fazla yük istiyor |
| `RULMAN_BOZULMASI_OLASI` | Rulman bandında titreşim arttı |
| `TITRESIM_SENSORU_HATA`, `SICAKLIK_SENSORU_DONUK`, `TITRESIM_SIVRI_TEPE_SUPHESI` | Sensör sorunu |
| `SENSOR_VERISI_YOK`, `VERI_BOSLUGU`, `DUGUM_YENIDEN_BASLADI` | Veri veya düğüm sorunu |

## 3. Python ile dinleme

```python
import json
import paho.mqtt.client as mqtt

def on_message(client, userdata, msg):
    d = json.loads(msg.payload)
    if d['degisim'] == 'BASLADI':
        print(d['ts_utc'], d['seviye'], d['alarm'])

c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
c.on_message = on_message
c.connect('localhost', 1883)
c.subscribe('atolye/cnc01/alarms')
c.loop_forever()
```

## 4. Başka bir bilgisayardan bağlanma

Kurulum broker'ı yalnızca Pi'nin kendisine açar. Aynı ağdan bağlanmak için Pi'de `/etc/mosquitto/conf.d/cnc-guard.conf` dosyasındaki satırı `listener 1883 0.0.0.0` yapıp `sudo systemctl restart mosquitto` çalıştırın.

**Bu ayarda parola yoktur:** ağdaki herkes mesaj okuyabilir ve gönderebilir. Yalnızca güvendiğiniz ağda, demo için kullanın. Panelin 8080 portu da parolasızdır.

## 5. Ekiplere göre

| Ekip | Bağlantı noktası |
|---|---|
| Servis | `alarms` ve `ml` konularını dinleyebilir; geçmiş için `jobs`, `tools`, `maintenance_log` tabloları |
| Görüntü işleme | Sonuçlar için `atolye/cnc01/vision` konusu önerilir (henüz kullanılmıyor). Mesajda `ts_ms` ve varsa `job_id` olmalı |
| Düğüm güvenliği | `seq` ve `boot_id` alanlarından kayıp mesaj ve yeniden başlama anlaşılır; broker'a kimlik doğrulama ve TLS eklenebilir |
