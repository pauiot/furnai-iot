#!/usr/bin/env bash
# FurnAI IoT sunucusunu kurar ya da günceller. Tekrar çalıştırmak zararsızdır. Mac'ten gonder.sh çağırır.
#   sudo IOT_ALAN=iot.baylivo.com bash kur.sh
set -euo pipefail
umask 077
KAYNAK=$(cd "$(dirname "$0")/.." && pwd)
KOD=/opt/furnai-iot; AYAR=/etc/furnai-iot; VERI=/var/lib/furnai-iot
export DEBIAN_FRONTEND=noninteractive
hata() { echo "HATA: $*" >&2; exit 1; }
adim() { echo; echo "== $*"; }
[ "$(id -u)" = 0 ] || hata "root gerekli."
# shellcheck disable=SC1091
. /etc/os-release; [ "$ID" = ubuntu ] && [ "${VERSION_ID%%.*}" -ge 24 ] || hata "Ubuntu 24.04 ya da yenisi gerekli (bulunan: $PRETTY_NAME)."

adim "Ayarlar"
install -d -m 0700 "$AYAR"; install -d -m 0700 "$VERI" "$VERI/yedek"
if [ ! -f "$AYAR/ekip.conf" ]; then
  [ -f "$KAYNAK/kurulum/ekip.conf" ] || hata "kurulum/ekip.conf yok. ekip.ornek.conf dosyasını kopyalayıp doldurun."
  install -m 0600 "$KAYNAK/kurulum/ekip.conf" "$AYAR/ekip.conf"
fi
if [ ! -f "$AYAR/ayar.env" ]; then
  ad='^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$'
  [ -n "${IOT_ALAN:-}" ] || read -rp "Sunucunun adı (örn. iot.baylivo.com): " IOT_ALAN
  CIHAZ_ALAN=${CIHAZ_ALAN:-cihaz.$IOT_ALAN}
  [[ "$IOT_ALAN" =~ $ad && "$CIHAZ_ALAN" =~ $ad ]] || hata "Alan adı geçersiz."
  s() { openssl rand -hex 24; }
  {
    printf "IOT_ALAN='%s'\nCIHAZ_ALAN='%s'\nKAMU_TLS='%s'\n" "$IOT_ALAN" "$CIHAZ_ALAN" "${KAMU_TLS:-}"
    printf "YEDEK='%s'\n" "${YEDEK:-}"   # 'kapali': yedek alınmaz, sağlık denetimi de sormaz
    # Veritabanına belleğin yarısı (en az 1 GB).
    printf "DB_BELLEK='%sm'\n" "$(awk '/MemTotal/ {m=int($2/2048); print (m<1024)?1024:m}' /proc/meminfo)"
    printf "POSTGRES_PASSWORD='%s'\nUYGULAMA_DB_SIFRE='%s'\nGRAFANA_DB_SIFRE='%s'\nGRAFANA_ADMIN_SIFRE='%s'\nSERVICE_TOKEN='%s'\nYEDEK_SIFRE='%s'\n" "$(s)" "$(s)" "$(s)" "$(s)" "$(s)" "$(s)"
  } > "$AYAR/ayar.env.yeni"
  mv "$AYAR/ayar.env.yeni" "$AYAR/ayar.env"
fi

adim "Paketler"
apt-get update -q >/dev/null
paketler=(jq curl openssl ufw fail2ban unattended-upgrades nano libpam-pwquality)
docker compose version >/dev/null 2>&1 || paketler+=(docker.io docker-compose-v2 docker-buildx)
apt-get install -yq "${paketler[@]}" >/dev/null
systemctl enable -q --now docker fail2ban
# Şifreyle giren kişi varsa: kendi belirlediği şifre en az 12 karakter; 10 dakikada 5 yanlış deneme adresi 1 saat engeller.
install -d -m 0755 /etc/security/pwquality.conf.d; echo "minlen = 12" > /etc/security/pwquality.conf.d/furnai.conf; chmod 0644 /etc/security/pwquality.conf.d/furnai.conf
printf '[sshd]\nenabled = true\nmaxretry = 5\nfindtime = 10m\nbantime = 1h\n' > /etc/fail2ban/jail.d/furnai.local; chmod 0644 /etc/fail2ban/jail.d/furnai.local
systemctl restart fail2ban
timedatectl set-timezone Europe/Istanbul
cat > /etc/apt/apt.conf.d/52furnai <<'C'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
// Çekirdek güncellemesi gerekiyorsa gece yeniden başlar; cihazlar bu sırada veriyi kendi diskinde bekletir.
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:30";
C

adim "Uygulama dosyaları"
rm -rf "$KOD.yeni"; mkdir "$KOD.yeni"
cp -R "$KAYNAK/." "$KOD.yeni/"; rm -f "$KOD.yeni/kurulum/ekip.conf"
chown -R root:root "$KOD.yeni"; chmod -R u=rwX,go=rX "$KOD.yeni"
if [ -d "$KOD" ]; then rm -rf "$KOD.onceki"; mv "$KOD" "$KOD.onceki"; fi
mv "$KOD.yeni" "$KOD"
install -m 0755 "$KOD/kurulum/furnai-iot" /usr/local/sbin/furnai-iot
F=/usr/local/sbin/furnai-iot

adim "Hesaplar ve SSH"
$F ekip-uygula --yalniz-hesap
cat > /etc/sudoers.d/furnai-iot.yeni <<C
%iot-yonetici ALL=(ALL) NOPASSWD: ALL
%iot-gelistirici ALL=(root) NOPASSWD: $F durum, $F log *, $F yeniden-baslat *
C
chmod 0440 /etc/sudoers.d/furnai-iot.yeni; visudo -cqf /etc/sudoers.d/furnai-iot.yeni; mv /etc/sudoers.d/furnai-iot.yeni /etc/sudoers.d/furnai-iot
$F ssh-uygula
# Docker'ın açtığı portlar ufw'yi atlar; dışa açık portların asıl listesi docker-compose.yml ve Hetzner güvenlik duvarıdır.
ufw default deny incoming >/dev/null; ufw default allow outgoing >/dev/null
for p in 22 80 443 8883; do ufw allow "$p/tcp" >/dev/null; done
ufw --force enable >/dev/null

adim "Sertifikalar"
$F sertifika-hazirla

adim "Servisler"
dc() { docker compose --project-directory "$KOD" --env-file "$AYAR/ayar.env" -f "$KOD/docker-compose.yml" "$@"; }
dc --profile arac build -q
dc pull -q db mqtt caddy grafana
dc up -d --wait db
$F sema
dc up -d
dc up -d --force-recreate --no-deps mqtt caddy grafana   # bağlı ayar dosyaları değişmiş olabilir
$F ekip-uygula

adim "Zamanlanmış işler"
is() { # ad | komut | takvim
  cat > "/etc/systemd/system/furnai-iot-$1.service" <<C
[Unit]
Description=FurnAI IoT $1
After=docker.service
Requires=docker.service
$( [ "$1" = saglik ] || echo "OnFailure=furnai-iot-uyari@%n.service" )
[Service]
Type=oneshot
ExecStart=$F $2
TimeoutStartSec=2h
C
  cat > "/etc/systemd/system/furnai-iot-$1.timer" <<C
[Unit]
Description=FurnAI IoT $1
[Timer]
OnCalendar=$3
Persistent=$4
[Install]
WantedBy=timers.target
C
}
is saglik "saglik --uyar" "*:0/10" false
is yedek yedek-al "*-*-* 03:10" true
is yedek-dene yedek-dene "*-*-02 05:30" true
is takim "analitik takim" "*:7/15" false
is bakim "analitik bakim" "*-*-* 0/6:20" false
cat > /etc/systemd/system/furnai-iot-uyari@.service <<C
[Unit]
Description=FurnAI IoT uyarı %i
[Service]
Type=oneshot
ExecStart=$F uyar-birim %i
C
systemctl daemon-reload
systemctl enable -q --now furnai-iot-{saglik,takim,bakim}.timer
if grep -q "^YEDEK='kapali'" "$AYAR/ayar.env"; then systemctl disable -q --now furnai-iot-{yedek,yedek-dene}.timer
else systemctl enable -q --now furnai-iot-{yedek,yedek-dene}.timer; fi

adim "Denetim"
for _ in $(seq 20); do [ "$(docker inspect -f '{{.State.Health.Status}}' furnai-iot-api-1)" = healthy ] && break; sleep 3; done
$F saglik || true
echo; echo "Kurulum bitti."
