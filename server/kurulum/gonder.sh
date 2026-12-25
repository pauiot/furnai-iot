#!/usr/bin/env bash
# Sunucu paketini Mac'ten gönderip kurar. İlk kurulum ve güncelleme aynı komuttur.
#   ./gonder.sh <sunucu IP'si> <yönetici adı>
set -euo pipefail
SUNUCU=${1:?Kullanım: ./gonder.sh <sunucu IP adresi> <ekip.conf içindeki yönetici adınız>}
YONETICI=${2:?Yönetici adınız eksik (ekip.conf içindeki ad)}
cd "$(dirname "$0")/.."
ssh_() { ssh -o ConnectTimeout=10 -o ServerAliveInterval=30 "$@"; }

ILK=0
if ssh_ -o BatchMode=yes "$YONETICI@$SUNUCU" true 2>/dev/null; then KIM=$YONETICI
else
  KIM=root; ILK=1
  [ -f kurulum/ekip.conf ] || { echo "Önce ekip listesini doldurun: cp kurulum/ekip.ornek.conf kurulum/ekip.conf"; exit 1; }
  grep -Eq "^[[:space:]]*${YONETICI}[[:space:]]*\|[[:space:]]*yonetici[[:space:]]*\|" kurulum/ekip.conf || { echo "ekip.conf içinde $YONETICI adlı yonetici yok."; exit 1; }
  echo "İlk kurulum: root ile bağlanılıyor."
fi
K=/root/furnai-iot-paket
COPYFILE_DISABLE=1 tar czf - --exclude '__pycache__' --exclude '.DS_Store' . \
  | ssh_ "$KIM@$SUNUCU" "sudo sh -c 'rm -rf $K && install -d -m 0700 $K && tar xzf - -C $K --no-same-owner'"
ssh_ -t "$KIM@$SUNUCU" "sudo env ${IOT_ALAN:+IOT_ALAN=$(printf %q "$IOT_ALAN")} ${YEDEK:+YEDEK=$(printf %q "$YEDEK")} bash $K/kurulum/kur.sh && sudo rm -rf $K"

if [ $ILK = 1 ]; then
  echo; echo "$YONETICI hesabıyla giriş deneniyor…"
  if ssh_ "$YONETICI@$SUNUCU" sudo furnai-iot kok-kapat; then echo "Bundan sonra herkes kendi hesabıyla girer: ssh $YONETICI@$SUNUCU"
  else echo "Giriş OLMADI; root girişi bilerek açık bırakıldı. ekip.conf'taki açık anahtarı düzeltmek için: ssh root@$SUNUCU, sonra furnai-iot ekip-duzenle"; exit 1; fi
fi
