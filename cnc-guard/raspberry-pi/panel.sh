#!/usr/bin/env bash
# Tek komutla dedektor + dijital ikiz paneli.  Kullanim: bash panel.sh   (durdurmak icin Ctrl+C)
cd "$(dirname "$0")"
PY=.venv/bin/python
# onceki acik kalmis servisleri kapat
pkill -f "guard\.service" 2>/dev/null
pkill -f "panel/server\.py" 2>/dev/null
sleep 1
$PY -m guard.service --models models > service.log 2>&1 &
S=$!
$PY panel/server.py &
P=$!
trap 'trap "" INT; wait $S $P; echo "Kapatildi."; exit 0' INT          # Ctrl+C iki servise de zaten ulasir
trap 'kill $S $P 2>/dev/null; wait $S $P; exit 0' TERM
sleep 4
kill -0 $S 2>/dev/null || { echo "Dedektor baslamadi:"; tail -5 service.log; }
echo
echo "Panel acik. Ayni agdaki bir tarayicida sunlardan birini acin:"
echo "   http://localhost:8080          (bu cihazda)"
echo "   http://$(hostname -s).local:8080"
for ip in $(hostname -I 2>/dev/null); do case $ip in *:*) ;; *) echo "   http://$ip:8080";; esac; done
echo "Kapatmak icin Ctrl+C"
wait
