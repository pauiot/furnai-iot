#!/usr/bin/env bash
# Sunucu paketini gerçek bir Ubuntu makinesinde baştan sona dener. YALNIZ GEÇİCİ MAKİNEDE çalıştırın: SSH ayarını değiştirir,
# hesap açar, veritabanını siler. GitHub Actions: .github/workflows/sunucu-deneme.yml
# shellcheck disable=SC2024  # çıktı dosyaları bilerek deneme kullanıcısına ait
set -uo pipefail
[ "${GECICI_MAKINE:-}" = evet ] || { echo "Bu betik makineyi değiştirir. Yalnız geçici makinede GECICI_MAKINE=evet ile çalıştırın."; exit 1; }
cd "$(dirname "$0")/../server" || exit 1
T=$(mktemp -d); KALAN=0
gecti() { if "${@:2}" >"$T/cikti" 2>&1; then echo "GEÇTİ  $1"; else echo "KALDI  $1"; tail -5 "$T/cikti" | sed 's/^/         /'; KALAN=$((KALAN+1)); fi; }
olmaz() { if "${@:2}" >"$T/cikti" 2>&1; then echo "KALDI  $1 (izin verilmemeliydi)"; KALAN=$((KALAN+1)); else echo "GEÇTİ  $1"; fi; }
bekle() { local _; for _ in $(seq 40); do "$@" && return 0; sleep 1; done; return 1; }
F="sudo furnai-iot"
SQL() { sudo docker exec -i furnai-iot-db-1 psql -X -At -U postgres -d furnai_iot -c "$1"; }

# --- kişiler
mkdir -p ~/.ssh; : > kurulum/ekip.conf
for k in kok bilal ayse mehmet; do ssh-keygen -q -t ed25519 -N '' -C "$k-deneme" -f "$T/$k"; done
printf '# deneme ekibi\nbilal | yonetici | %s\nayse | gelistirici | %s\nmehmet | izleyici | %s\n' "$(cat "$T/bilal.pub")" "$(cat "$T/ayse.pub")" "$(cat "$T/mehmet.pub")" > kurulum/ekip.conf
sudo install -d -m 0700 /root/.ssh; sudo install -m 0600 "$T/kok.pub" /root/.ssh/authorized_keys
{ for k in bilal ayse mehmet; do printf 'Match User %s\n  IdentityFile %s\n' "$k" "$T/$k"; done; printf 'Match User root\n  IdentityFile %s\nMatch all\n  IdentitiesOnly yes\n  StrictHostKeyChecking accept-new\n  LogLevel ERROR\n' "$T/kok"; } > ~/.ssh/config
chmod 600 ~/.ssh/config; sudo mkdir -p /run/sshd; sudo systemctl start ssh
S() { local k=$1; shift; ssh -o BatchMode=yes "$k@127.0.0.1" "$@"; }

# --- kurulum
IOT_ALAN=iot.deneme.test ./kurulum/gonder.sh 127.0.0.1 bilal || { echo "KURULUM BAŞARISIZ"; sudo docker ps -a; for s in db mqtt ingest api caddy grafana; do echo "-- $s"; sudo docker logs --tail 25 furnai-iot-$s-1; done; exit 1; }

echo; echo "== Ekip yetkileri"
gecti "yönetici girer ve sudo kullanır" S bilal sudo id
olmaz "root ile giriş kapalı" S root true
olmaz "şifreyle giriş kapalı" bash -c "ssh -v -o BatchMode=yes -o PubkeyAuthentication=no ayse@127.0.0.1 2>&1 | grep -q 'can continue: .*password'"
gecti "geliştirici durum görür" S ayse sudo furnai-iot durum
gecti "geliştirici log görür" S ayse sudo furnai-iot log api
olmaz "geliştirici gizli ayarları okuyamaz" S ayse sudo -n cat /etc/furnai-iot/ayar.env
olmaz "geliştirici ekip değiştiremez" S ayse sudo -n furnai-iot ekip-uygula
olmaz "geliştirici docker kullanamaz" S ayse docker ps
olmaz "geliştirici log komutuyla başka şey çalıştıramaz" S ayse "sudo -n furnai-iot log '../x'"
olmaz "geliştirici başkasının evini göremez" S ayse ls /home/bilal
olmaz "izleyici kabuk alamaz" S mehmet id
tunel() { ssh -f -N -o ExitOnForwardFailure=yes -L "$2:127.0.0.1:$3" "$1@127.0.0.1"; }
tunel mehmet 13000 3000; tunel mehmet 15432 5432; tunel ayse 25432 5432; tunel ayse 18883 8883
sifre() { sudo cat "$1" | awk -v b="$2" '$0 ~ "^"b {print $NF}'; }
M=$(sifre /root/furnai-iot-sifreler/mehmet.txt Grafana); A=$(sifre /home/ayse/furnai-sifreler.txt Grafana); AD=$(sifre /home/ayse/furnai-sifreler.txt Veritabanı)
gecti "izleyici tünelle Grafana'ya girer" bash -c "curl -fsS -u 'mehmet:$M' http://127.0.0.1:13000/api/user/orgs | jq -e '.[0].role==\"Viewer\"'"
olmaz "izleyici veritabanına tünel açamaz" pg_isready -t 3 -h 127.0.0.1 -p 15432
PG() { PGPASSWORD=$AD psql -X -At -h 127.0.0.1 -p 25432 -U kisi_ayse furnai_iot -v ON_ERROR_STOP=1 -c "$1"; }
gecti "geliştirici veriyi okur" PG "SELECT count(*) FROM telemetry_1m"
olmaz "geliştirici canlı veriyi değiştiremez" PG "DELETE FROM machines"
gecti "geliştirici calisma alanında tablo açar" PG "CREATE TABLE calisma.dene AS SELECT 1 AS a"
olmaz "geliştirici yalnız izinli porta tünel açar" bash -c "exec 3<>/dev/tcp/127.0.0.1/18883 && timeout 3 openssl s_client -connect 127.0.0.1:18883 </dev/null | grep -q BEGIN"

echo; echo "== Şifreyle giriş"
sudo apt-get install -yq sshpass >/dev/null
echo "deniz | yonetici | sifre" | sudo tee -a /etc/furnai-iot/ekip.conf >/dev/null
gecti "şifreli yönetici eklenir" $F ekip-uygula
ILKS=$(sudo awk '/^SSH ilk/ {print $NF}' /root/furnai-iot-sifreler/deniz.txt); YENI="Kavak-7391-masa-tornavida"
P() { SSHPASS=$1 sshpass -e ssh -o PubkeyAuthentication=no -o PreferredAuthentications=password -o NumberOfPasswordPrompts=1 -o HostName=127.0.0.1 "${@:2}"; }
olmaz "yanlış şifre reddedilir" P yanlis-sifre deniz@sunucu true
olmaz "ilk şifre değiştirilmeden komut çalışmaz" P "$ILKS" deniz@sunucu true
{ sleep 4; echo "$ILKS"; sleep 2; echo kisa; sleep 2; } | P "$ILKS" -tt deniz@sunucu >"$T/kisa" 2>&1
gecti "kısa şifre kabul edilmez" grep -qiE 'BAD PASSWORD|shorter' "$T/kisa"
{ sleep 4; echo "$ILKS"; sleep 2; echo "$YENI"; sleep 2; echo "$YENI"; sleep 3; } | P "$ILKS" -tt deniz@sunucu >"$T/degis" 2>&1
gecti "yeni şifreyle girer ve sudo kullanır" P "$YENI" deniz@sunucu sudo id
olmaz "ilk şifre artık geçmez" P "$ILKS" deniz@sunucu true
gecti "tekrar uygulamak şifreyi değiştirmez" bash -c "$F ekip-uygula && [ \"\$(sudo passwd -S deniz | cut -d' ' -f2)\" = P ]"
gecti "tekrardan sonra da aynı şifre geçer" P "$YENI" deniz@sunucu true
olmaz "anahtarlı kişiye şifre sorulmaz" bash -c "ssh -v -o BatchMode=yes -o PubkeyAuthentication=no bilal@127.0.0.1 2>&1 | grep -q 'can continue: .*password'"
gecti "yanlış deneme koruması açık (1 saat)" bash -c "[ \"\$(sudo fail2ban-client get sshd bantime)\" = 3600 ]"
sudo sed -i '/^deniz/d' /etc/furnai-iot/ekip.conf; gecti "şifreli yönetici çıkarılır" $F ekip-uygula
olmaz "çıkarılan kişinin şifresi geçmez" P "$YENI" deniz@sunucu true

echo; echo "== Cihaz"
gecti "makine kaydı" $F makine-ekle t-1 "Deneme Mobilya" router-1 router
cihaz() { openssl ecparam -name prime256v1 -genkey -noout -out "$T/$1.key"; openssl req -new -key "$T/$1.key" -subj "/CN=$1/O=FurnAI IoT" -out "$T/$1.csr"; $F cihaz-ekle "$1" router-1 edge "$T/$1.csr" && sudo cat "/var/lib/furnai-iot/cihaz/$1/device.pem" > "$T/$1.pem" && sudo cat "/var/lib/furnai-iot/cihaz/$1/ca.pem" > "$T/ca.pem"; }
gecti "edge-0001 eklenir" cihaz edge-0001
gecti "edge-0002 eklenir" cihaz edge-0002
olmaz "aynı kimlik ikinci kez verilmez" $F cihaz-ekle edge-0001 router-1 edge "$T/edge-0001.csr"
openssl req -new -key "$T/edge-0001.key" -subj "/CN=ingest" -out "$T/ingest.csr"
olmaz "sunucuya ayrılmış ad verilmez" $F cihaz-ekle ingest router-1 edge "$T/ingest.csr"
chmod 755 "$T"; chmod 644 "$T"/edge-*
MQ() { local arac=$1 kim=$2; shift 2; sudo docker run --rm --network host -v "$T:/c:ro" --entrypoint "$arac" eclipse-mosquitto:2.0.23 -h localhost -p 8883 --cafile /c/ca.pem --cert "/c/$kim.pem" --key "/c/$kim.key" "$@"; }
N=0; olc() { N=$((N+1)); MQ mosquitto_pub "$1" -i "$1" -q 1 -t "furnai/v1/$2/telemetry" -m "{\"epoch\":\"e1\",\"seq\":$N,\"rows\":[{\"t\":$(($(date +%s)-1000+N)),\"state\":\"CUTTING\",\"spindle_power_kw\":2.5,\"ozel\":1}]}"; }
sayi() { [ "$(SQL 'SELECT count(*) FROM telemetry')" = "$1" ]; }
gecti "cihaz ölçüm gönderir" olc edge-0001 edge-0001
gecti "ölçüm veritabanına yazılır" bekle sayi 1
olc edge-0002 edge-0001 >/dev/null 2>&1; sleep 3
gecti "cihaz başka cihaz adına yazamaz" sayi 1
MQ mosquitto_pub edge-0001 -q 1 -t furnai/v1/edge-0001/segment -m "{\"epoch\":\"e1\",\"seq\":900,\"tool\":4,\"started\":$(($(date +%s)-60)),\"ended\":$(date +%s),\"path_mm\":1200,\"cut_s\":30,\"sce_j_per_mm\":2.1}"
kesim() { [ "$(SQL 'SELECT count(*) FROM segments JOIN tool_instances t ON t.id = tool_instance_id WHERE t.cut_length_m > 1')" = 1 ]; }
gecti "kesim kaydı ve takım ömrü yazılır" bekle kesim
sudo docker stop furnai-iot-ingest-1 >/dev/null; olc edge-0001 edge-0001; olc edge-0001 edge-0001; sudo docker start furnai-iot-ingest-1 >/dev/null
gecti "veri alıcı kapalıyken gelen ölçüm kaybolmaz" bekle sayi 3
sudo docker stop furnai-iot-db-1 >/dev/null; olc edge-0001 edge-0001; sleep 4; sudo docker start furnai-iot-db-1 >/dev/null
gecti "veritabanı kapalıyken gelen ölçüm kaybolmaz" bekle sayi 4

echo; echo "== HTTPS"
C=(curl -sS -m 10 -o /dev/null -w '%{http_code}' --resolve cihaz.iot.deneme.test:443:127.0.0.1 --cacert "$T/ca.pem")
kod() { local beklenen=$1 gelen; shift; gelen=$("$@"); echo "beklenen $beklenen, gelen $gelen"; [ "$gelen" = "$beklenen" ]; }
sha=$(printf x | sha256sum | cut -c1-64)
gecti "cihaz sertifikasıyla API'ye ulaşır" kod 404 "${C[@]}" --cert "$T/edge-0001.pem" --key "$T/edge-0001.key" "https://cihaz.iot.deneme.test/v1/manifests/$sha"
printf 'T4 M6\nG0 X0 Y0\nG1 X10 F6000\nM30\n' > "$T/a.nc"
gecti "cihaz program yükler" kod 200 "${C[@]}" --cert "$T/edge-0001.pem" --key "$T/edge-0001.key" --data-binary "@$T/a.nc" https://cihaz.iot.deneme.test/v1/gcode
olmaz "sertifikasız cihaz ucuna girilemez" "${C[@]}" "https://cihaz.iot.deneme.test/v1/manifests/$sha"
sudo sed -i "s/^KAMU_TLS=.*/KAMU_TLS='tls internal'/" /etc/furnai-iot/ayar.env
DC() { sudo docker compose --project-directory /opt/furnai-iot --env-file /etc/furnai-iot/ayar.env -f /opt/furnai-iot/docker-compose.yml "$@"; }
DC up -d caddy >/dev/null 2>&1; sleep 4
K=(curl -sSk -m 10 -o /dev/null -w '%{http_code}' --resolve iot.deneme.test:443:127.0.0.1)
gecti "herkese açık adda anahtarsız istek reddedilir" kod 401 "${K[@]}" https://iot.deneme.test/v1/machines/router-1/health
gecti "herkese açık adda cihaz ucu kapalı (sahte başlıkla da)" kod 404 "${K[@]}" -H 'X-Client-Subject: CN=edge-0001' "https://iot.deneme.test/v1/manifests/$sha"
TOK=$(sudo grep ^SERVICE_TOKEN /etc/furnai-iot/ayar.env | cut -d"'" -f2)
gecti "FurnAI anahtarıyla makine sağlığı okunur" kod 200 "${K[@]}" -H "Authorization: Bearer $TOK" -H 'X-Customer-Id: t-1' https://iot.deneme.test/v1/machines/router-1/health
gecti "başka şirket makineyi göremez" kod 404 "${K[@]}" -H "Authorization: Bearer $TOK" -H 'X-Customer-Id: t-2' https://iot.deneme.test/v1/machines/router-1/health
(MQ mosquitto_sub edge-0001 -t furnai/v1/edge-0001/cmd -C 1 -W 20 > "$T/komut") & sleep 4
"${K[@]}" -H "Authorization: Bearer $TOK" -H 'X-Customer-Id: t-1' -H 'Content-Type: application/json' -d '{"reason":"wear"}' https://iot.deneme.test/v1/machines/router-1/tools/4/replace >/dev/null; wait %% 2>/dev/null
gecti "sunucudan cihaza komut gider" grep -q reset_tool_baseline "$T/komut"

echo; echo "== Grafana, analitik, yedek"
Q='{"from":"now-6h","to":"now","queries":[{"refId":"A","datasource":{"uid":"furnai-iot"},"format":"table","rawSql":"SELECT count(*) AS n FROM telemetry"}]}'
gecti "Grafana veriyi okur" bash -c "curl -fsS -u 'ayse:$A' -H 'Content-Type: application/json' -d '$Q' http://127.0.0.1:3000/api/ds/query | jq -e '.results.A.frames[0].data.values[0][0]==4'"
gecti "Makineler ekranı yüklendi" bash -c "curl -fsS -u 'ayse:$A' http://127.0.0.1:3000/api/dashboards/uid/furnai-makineler | jq -e '.dashboard.panels|length==5'"
gecti "takım aşınması az veriyle çökmez" $F analitik takim
for i in $(seq 12); do printf '{"epoch":"e2","seq":%d,"tool":5,"started":%d,"ended":%d,"path_mm":5000,"cut_s":60,"sce_j_per_mm":%d.5,"material":"suntalam","thickness_mm":18,"spindle_rpm":18000}\n' "$i" $(($(date +%s)-3600+i*100)) $(($(date +%s)-3540+i*100)) $((10+i)); done > "$T/kesimler"
MQi() { sudo docker run -i --rm --network host -v "$T:/c:ro" --entrypoint mosquitto_pub eclipse-mosquitto:2.0.23 -h localhost -p 8883 --cafile /c/ca.pem --cert /c/edge-0001.pem --key /c/edge-0001.key -q 1 -l -t furnai/v1/edge-0001/segment < "$T/kesimler"; }
MQi; on_iki() { [ "$(SQL 'SELECT count(*) FROM segments WHERE tool_no = 5')" = 12 ]; }; bekle on_iki
$F analitik takim
asinma() { [ "$(SQL 'SELECT wear_index > 1.2 AND rul_m IS NOT NULL FROM tool_health ORDER BY computed_at DESC LIMIT 1')" = t ]; }
gecti "körelen takım aşınmış görünür" asinma
gecti "bakım kuralları çalışır" $F analitik bakim
echo "DISK_SINIR='99'" | sudo tee -a /etc/furnai-iot/ayar.env >/dev/null   # deneme makinesinin diski baştan dolu
yedek_uyarisi() { [ "$($F saglik)" = "Yedek deposu tanımlı değil (furnai-iot ayar)" ]; }
gecti "yedek yokken sağlık yalnız yedeği söyler" bekle yedek_uyarisi
sudo mkdir -p /srv/yedek-deposu; echo "YEDEK_DEPO='/srv/yedek-deposu'" | sudo tee -a /etc/furnai-iot/ayar.env >/dev/null
gecti "yedek zamanlayıcı servisiyle alınır" sudo systemctl start furnai-iot-yedek.service
gecti "yedek ayrı veritabanında denenir" $F yedek-dene
sudo cat /var/lib/furnai-iot/son-geri-yukleme-denemesi
SQL "TRUNCATE telemetry; DELETE FROM segments" >/dev/null; sudo rm -rf /etc/furnai-iot/ca /etc/furnai-iot/pki
olmaz "onaysız geri yükleme yapılmaz" $F geri-yukle
gecti "veri ve sertifikalar silinince yedekten döner" $F geri-yukle --onayla
gecti "ölçümler geri geldi" sayi 4
olc edge-0001 edge-0001 >/dev/null
gecti "cihaz eski sertifikasıyla devam eder" bekle sayi 5
pkill -f 25432:127 ; tunel ayse 25432 5432
gecti "geliştirici geri yüklemeden sonra da okur" PG "SELECT count(*) FROM calisma.dene"
gecti "sağlık denetimi temiz" $F saglik

echo; echo "== Erişim kapatma ve güncelleme"
olmaz "onaysız cihaz iptali yapılmaz" $F cihaz-iptal edge-0002
gecti "cihaz iptal edilir" $F cihaz-iptal edge-0002 --onayla
sleep 3
olmaz "iptal edilen cihaz bağlanamaz" olc edge-0002 edge-0002
gecti "öbür cihaz çalışmaya devam eder" olc edge-0001 edge-0001
sudo sed -i '/^ayse/d' /etc/furnai-iot/ekip.conf
gecti "ayse ekipten çıkarılır" $F ekip-uygula
olmaz "ayrılan kişi sunucuya giremez" S ayse true
olmaz "ayrılan kişinin veritabanı girişi kapanır" bash -c "PGPASSWORD=$AD psql -h 127.0.0.1 -p 5432 -U kisi_ayse furnai_iot -c 'SELECT 1'"
olmaz "ayrılan kişinin Grafana girişi kapanır" curl -fsS -u "ayse:$A" http://127.0.0.1:3000/api/user
sudo sed -i '/^bilal/d' /etc/furnai-iot/ekip.conf
olmaz "son yönetici silinemez" $F ekip-uygula
echo "bilal | yonetici | $(cat "$T/bilal.pub")" | sudo tee -a /etc/furnai-iot/ekip.conf >/dev/null
gecti "güncelleme yönetici hesabıyla çalışır" ./kurulum/gonder.sh 127.0.0.1 bilal
gecti "güncellemeden sonra sağlık temiz" bekle $F saglik
olmaz "root güncellemeden sonra da kapalı" S root true
systemctl list-timers 'furnai-iot-*' --no-pager | head -8
echo; if [ $KALAN = 0 ]; then echo "SONUÇ: hepsi geçti"; else echo "SONUÇ: $KALAN deneme kaldı"; for s in ingest api mqtt caddy; do echo "-- $s"; sudo docker logs --tail 12 furnai-iot-$s-1 2>&1; done; exit 1; fi
