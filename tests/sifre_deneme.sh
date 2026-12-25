#!/usr/bin/env bash
# Şifreyle SSH girişini (ekip.conf'ta anahtar yerine "sifre") dener. YALNIZ GEÇİCİ MAKİNEDE: hesap açar, SSH ayarını değiştirir.
# Yalnız hesap ve SSH kısmı kurulur; sunucunun tamamını sunucu_deneme.sh dener.
# shellcheck disable=SC2024
set -uo pipefail
[ "${GECICI_MAKINE:-}" = evet ] || { echo "Yalnız geçici makinede GECICI_MAKINE=evet ile çalıştırın."; exit 1; }
cd "$(dirname "$0")/../server" || exit 1
T=$(mktemp -d); KALAN=0
gecti() { if "${@:2}" >"$T/cikti" 2>&1; then echo "GEÇTİ  $1"; else echo "KALDI  $1"; tail -5 "$T/cikti" | sed 's/^/         /'; KALAN=$((KALAN+1)); fi; }
olmaz() { if "${@:2}" >"$T/cikti" 2>&1; then echo "KALDI  $1 (izin verilmemeliydi)"; KALAN=$((KALAN+1)); else echo "GEÇTİ  $1"; fi; }

sudo apt-get update -q >/dev/null; sudo apt-get install -yq sshpass fail2ban libpam-pwquality expect >/dev/null
sudo install -m 0755 kurulum/furnai-iot /usr/local/sbin/furnai-iot
sudo install -d -m 0700 /etc/furnai-iot /root/.ssh; echo "IOT_ALAN='iot.deneme.test'" | sudo tee /etc/furnai-iot/ayar.env >/dev/null; sudo touch /etc/furnai-iot/kok-kapali
ssh-keygen -q -t ed25519 -N '' -f "$T/bilal"
EKIP=/etc/furnai-iot/ekip.conf
printf 'bilal | yonetici | %s\ndeniz | yonetici | sifre\n' "$(cat "$T/bilal.pub")" | sudo tee $EKIP >/dev/null
UYGULA() { sudo furnai-iot ekip-uygula --yalniz-hesap; }
gecti "ekip kurulur" UYGULA
gecti "SSH ayarı uygulanır" sudo furnai-iot ssh-uygula

ILK=$(sudo awk '/^SSH ilk/ {print $NF}' /root/furnai-iot-sifreler/deniz.txt); YENI="Kavak-7391-masa-tornavida"
SEC=(-o StrictHostKeyChecking=accept-new -o LogLevel=ERROR -o UserKnownHostsFile="$T/bilinen")
P() { SSHPASS=$1 timeout -k 2 20 sshpass -e ssh "${SEC[@]}" -o PubkeyAuthentication=no -o PreferredAuthentications=password -o NumberOfPasswordPrompts=1 "$2@127.0.0.1" "${@:3}"; }
yontem() { ssh -v -o BatchMode=yes -o PubkeyAuthentication=no "${SEC[@]}" -o LogLevel=DEBUG1 "$1@127.0.0.1" true 2>&1 | grep 'can continue' | tail -1; }
gecti "anahtarlı kişi girer" ssh -i "$T/bilal" -o BatchMode=yes "${SEC[@]}" bilal@127.0.0.1 true
olmaz "anahtarlı kişiye şifre sorulmaz" grep -q password <<<"$(yontem bilal)"
olmaz "listede olmayan ada şifre sorulmaz" grep -q password <<<"$(yontem kimse)"
olmaz "root'a şifre sorulmaz" grep -q password <<<"$(yontem root)"
gecti "şifreli kişiye şifre sorulur" grep -q password <<<"$(yontem deniz)"
olmaz "yanlış şifre reddedilir" P yanlis-sifre deniz true
olmaz "ilk şifre değiştirilmeden komut çalışmaz" P "$ILK" deniz true

cat > "$T/degistir.exp" <<'X'
set timeout 20; lassign $argv ilk yeni bilinen
spawn ssh -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=$bilinen -o PubkeyAuthentication=no deniz@127.0.0.1
proc bekle {desen} {
  expect {
    -nocase -re $desen {}
    timeout { puts "\nZAMAN AŞIMI: $desen"; exit 2 }
    eof { puts "\nKAPANDI: $desen"; exit 3 }
  }
}
bekle {password: ?$}; send -- "$ilk\r"
bekle {current password: ?$}; send -- "$ilk\r"
bekle {new password: ?$}; send -- "$yeni\r"
expect {
  -nocase -re {bad password} { puts "\nRED"; exit 4 }
  -nocase -re {retype[^\n]*: ?$} { send -- "$yeni\r" }
  timeout { exit 2 }
  eof { exit 3 }
}
expect {
  -nocase -re {updated successfully} { exit 0 }
  timeout { exit 2 }
  eof { exit 3 }
}
exit 5
X
DEGIS() { timeout 60 expect "$T/degistir.exp" "$ILK" "$1" "$T/bilinen"; }
KISA() { DEGIS "kisa1Kx"; [ $? = 4 ]; }
gecti "kısa şifre kabul edilmez" KISA
gecti "ilk girişte yeni şifre belirlenir" DEGIS "$YENI"
gecti "yeni şifreyle girer" P "$YENI" deniz true
olmaz "ilk şifre artık geçmez" P "$ILK" deniz true
gecti "tekrar uygulanır" UYGULA
gecti "tekrardan sonra kişinin şifresi değişmez" P "$YENI" deniz true
gecti "yanlış deneme engeli 1 saat" test "$(sudo fail2ban-client get sshd bantime)" = 3600

printf 'deniz | yonetici | sifre\n' | sudo tee "$T/tek" >/dev/null; sudo cp $EKIP "$T/asil"; sudo cp "$T/tek" $EKIP
olmaz "anahtarlı yönetici kalmazsa uygulanmaz" UYGULA
sudo cp "$T/asil" $EKIP; sudo sed -i "s#^deniz.*#deniz | yonetici | $(cat "$T/bilal.pub")#" $EKIP
gecti "şifreden anahtara geçilir" UYGULA
gecti "geçen kişi anahtarla girer" ssh -i "$T/bilal" -o BatchMode=yes "${SEC[@]}" deniz@127.0.0.1 true
olmaz "geçen kişinin şifresi kapanır" P "$YENI" deniz true
sudo cp "$T/asil" $EKIP; gecti "yeniden şifreye dönülür" UYGULA
olmaz "eski şifre geri gelmez" P "$YENI" deniz true
sudo sed -i '/^deniz/d' $EKIP; gecti "şifreli kişi çıkarılır" UYGULA
olmaz "çıkarılan kişi giremez" P "$(sudo awk '/^SSH ilk/ {print $NF}' /root/furnai-iot-sifreler/deniz.txt)" deniz true
[ $KALAN = 0 ] && echo "SONUÇ: hepsi geçti" || echo "SONUÇ: $KALAN deneme kaldı"; exit $((KALAN>0))
