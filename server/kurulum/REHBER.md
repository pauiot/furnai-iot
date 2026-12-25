# FurnAI IoT sunucusu — Hetzner kurulum rehberi

Bu paket edge cihazlardan gelen makine verisini toplayan sunucuyu kurar. Uzaktan makine kontrolü içermez; sunucudan cihaza yalnız
cihazın kendi yazılımıyla ilgili dört komut gider (ADR-429). Uzaktan kontrol ayrı karar ister.

| Ne | Nerede |
|---|---|
| Cihazların bağlandığı ad (MQTT 8883, HTTPS 443) | `cihaz.iot.baylivo.com` |
| FurnAI'nin bağlandığı ad (HTTPS 443) | `iot.baylivo.com` |
| Ekranlar (Grafana) ve veritabanı | dışarı kapalı, yalnız SSH tüneliyle |

Alan adları örnektir; kurulumda başka ad da yazılabilir.

## 1. Hetzner hesabı ve sunucu (sen)

1. <https://console.hetzner.com> adresinde hesap aç, ödeme yöntemini gir, **iki adımlı girişi aç**.
2. `FurnAI IoT` adında bir proje oluştur.
3. **Security → SSH keys:** kendi açık anahtarını ekle. Mac'te anahtarın yoksa `ssh-keygen -t ed25519`; açık anahtar
   `~/.ssh/id_ed25519.pub` dosyasındadır.
4. **Firewalls → Create:** yalnız şu gelen bağlantılar açık olsun, kaynak "Any": TCP `22`, `80`, `443`, `8883`.
5. **Servers → Add server:**
   - Konum: Falkenstein ya da Nürnberg
   - İşletim sistemi: **Ubuntu 24.04**
   - Tür: Shared, Regular Performance, **CPX42**
   - IPv4 açık, SSH anahtarın ve güvenlik duvarı seçili
   - Backups: açılması önerilir (ek ücretlidir). Bizim yedeğimizden ayrı, ikinci güvencedir.
6. **Object Storage:** iki özel (private) depo oluştur: `furnai-iot-gorsel` ve `furnai-iot-yedek`. Adlar bütün Hetzner'de tektir;
   alınmışsa sonuna ek yap. **Security → S3 credentials** altında anahtar üret. Gizli anahtar bir kez gösterilir; parola yöneticine kaydet.

## 2. Alan adı (sen)

Cloudflare'de `baylivo.com` → DNS: iki **A** kaydı, ikisi de sunucunun IP'sine. **Proxy kapalı (gri bulut)** olmalı; turuncu bulut
MQTT'yi ve cihaz sertifikasını geçirmez.

| Ad | Değer |
|---|---|
| `iot` | sunucu IP'si |
| `cihaz.iot` | sunucu IP'si |

## 3. Ekip listesi

```bash
cp server/kurulum/ekip.ornek.conf server/kurulum/ekip.conf
```

Her kişi için bir satır: `ad | rol | SSH açık anahtarı`. Kişiler yalnız `.pub` dosyasını gönderir; özel anahtar kimseyle paylaşılmaz.
Bu dosya GitHub'a girmez.

| Yapabildikleri | yönetici | geliştirici | izleyici |
|---|---|---|---|
| Grafana ekranları | hepsini yönetir | ekran düzenler | yalnız görür |
| Durum, log, servis yeniden başlatma | evet | evet | hayır |
| Veritabanı | okur; `sudo furnai-iot psql` ile değiştirir | okur; `calisma` alanında kendi tablosunu açar | hayır |
| Ekip, cihaz, yedek, güncelleme, gizli ayarlar | evet | hayır | hayır |

Hetzner paneli için ayrıca **Security → Members** altından kişi eklenir. Panelde sunucuyu silebilen herkes her şeyi silebilir: panele
yalnız yöneticileri al (Admin), gerekiyorsa başkasına `Restricted` ver. Geliştirici ve izleyicinin panele ihtiyacı yoktur.

## 4. Kurulum

Mac'te, deponun ana klasöründen (IP'yi ve adını yaz):

```bash
server/kurulum/gonder.sh SUNUCU_IP bilal
```

Betik alan adını sorar, sunucuyu kurar, sonra senin hesabınla girişi dener. Giriş çalışırsa root girişini kapatır; çalışmazsa root'u açık
bırakıp ne yapacağını yazar. İlk bağlantıda sorulan sunucu parmak izini Hetzner panelindeki konsoldan doğrulayabilirsin.

Kurulumdan sonra bir kez (sunucuda, `ssh bilal@SUNUCU_IP`):

```bash
sudo furnai-iot ayar
```

Object Storage adresi, iki depo ve anahtarlar burada girilir. Örnek: adres `https://fsn1.your-objectstorage.com`, bölge `fsn1`, yedek deposu
`s3:https://fsn1.your-objectstorage.com/furnai-iot-yedek/restic`.

```bash
sudo furnai-iot kurtarma-bilgisi
```

Çıkan yedek şifresini **parola yöneticine kaydet**. Sunucu tamamen kaybolursa yedek bu şifre olmadan açılamaz.

```bash
sudo furnai-iot yedek-al
```

```bash
sudo furnai-iot yedek-dene
```

```bash
sudo furnai-iot saglik
```

Son komut "Her şey çalışıyor." demeli.

## 5. Ekibin bağlanması

Grafana (herkes; tünel açıkken <http://127.0.0.1:3000>):

```bash
ssh -N -L 3000:127.0.0.1:3000 AD@SUNUCU_IP
```

Veritabanı (geliştirici, yönetici; tünel açıkken `127.0.0.1:5432`, veritabanı `furnai_iot`):

```bash
ssh -N -L 5432:127.0.0.1:5432 AD@SUNUCU_IP
```

Şifreler: geliştirici ve yönetici kendi klasöründeki `furnai-sifreler.txt` dosyasından okur. İzleyicinin şifresi sunucuda
`/root/furnai-iot-sifreler/AD.txt` içindedir; yönetici güvenli yoldan iletir.

Kişi eklemek, çıkarmak ya da rol değiştirmek:

```bash
sudo furnai-iot ekip-duzenle
```

Anahtar yerine `sifre` yazılan kişi SSH'a şifreyle girer. İlk şifresi sunucuda `/root/furnai-iot-sifreler/AD.txt` içindedir; yönetici
güvenli yoldan iletir. Kişi ilk girişte en az 12 karakterlik kendi şifresini belirler, bağlantı kapanır, yeni şifreyle yeniden girer.
Unutulan şifre: `sudo furnai-iot sifre-yenile AD` (veritabanı ve Grafana şifresi de yenilenir). 10 dakikada 5 yanlış deneme adresi 1 saat
engeller; açmak için `sudo fail2ban-client unban ADRES`. Anahtar daha güvenlidir, özellikle yöneticiler için.

Satırı silinen kişinin SSH, veritabanı ve Grafana erişimi aynı anda kapanır. Hetzner panelinden de ayrıca çıkar.

## 6. Cihaz ekleme

1. Cihazda: `sudo deploy/provision.sh edge-0001`. Özel anahtar cihazdan çıkmaz; yalnız `device.csr` sunucuya kopyalanır.
2. Sunucuda makine ve cihaz kaydı. Şirket ve makine kimliği FurnAI'dekiyle **aynı** olmalı (ADR-421):

```bash
sudo furnai-iot makine-ekle SIRKET_KIMLIGI "Şirket adı" MAKINE_KIMLIGI router
```

```bash
sudo furnai-iot cihaz-ekle edge-0001 MAKINE_KIMLIGI edge device.csr
```

3. Yazdığı `device.pem` ve `ca.pem` dosyalarını cihazda `/etc/furnai/` altına koy; `edge.yaml` içinde ad `cihaz.iot.baylivo.com` olsun.

Kaybolan ya da sökülen cihaz: `sudo furnai-iot cihaz-iptal edge-0001 --onayla`. İptal geri alınmaz; cihaz yeni kimlikle eklenir.

## 7. Kendiliğinden yapılanlar

| Ne | Ne zaman |
|---|---|
| Sağlık denetimi; `ayar` içinde uyarı adresi varsa durum değişince mesaj | 10 dakikada bir |
| Şifreli yedek (7 günlük, 5 haftalık, 12 aylık saklanır) | her gece 03:10 |
| Yedeği ayrı veritabanına yükleyip sınama | her ayın 2'si 05:30 |
| Takım aşınması / bakım kuralları | 15 dakikada bir / 6 saatte bir |
| Güvenlik güncellemesi, gerekirse yeniden başlatma | her gün; yeniden başlatma 04:30 |

Uyarı adresi yazılmazsa sorunlar yalnız `sudo furnai-iot saglik` ile görülür. Google Chat ya da Slack webhook adresi girilmesi önerilir.

## 8. Güncelleme ve sunucu kaybı

Güncelleme, kurulumla aynı komuttur: `server/kurulum/gonder.sh SUNUCU_IP bilal`.

Sunucu kaybolursa: yeni sunucu aç, DNS kayıtlarını yeni IP'ye çevir, `gonder.sh` ile kur, `sudo furnai-iot ayar` içinde aynı depoyu ve
**eski yedek şifresini** gir, sonra:

```bash
sudo furnai-iot geri-yukle --onayla
```

Cihaz sertifikaları da yedekten döndüğü için sahadaki cihazlara dokunmak gerekmez. En çok son yedekten sonraki veri (bir gün) kaybolur.

## Bilinen sınırlar

- Tek sunucu: Hetzner'de arıza olursa sunucu dönene kadar ekranlar kapalıdır. Cihazlar bu sırada veriyi kendi diskinde bekletir.
- Kök sertifikanın anahtarı sunucudadır (yalnız root okur). Sunucuyu ele geçiren sahte cihaz sertifikası üretebilir.
- Makine listesi FurnAI'den kendiliğinden gelmez; eşitleme IOT-03, FurnAI ekranları IOT-04 / IOT-08 paketlerindedir.
- `sudo furnai-iot psql` yetkisi olan yönetici her veriyi değiştirebilir; komutlar kişi adıyla sistem günlüğüne yazılır.
