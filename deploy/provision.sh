#!/bin/sh
# Cihaz kimliği: özel anahtar cihazda üretilir ve CİHAZDAN ÇIKMAZ. Yalnız CSR sunucu CA'sına gönderilir.
#   sudo ./provision.sh edge-0001
# Sonra: CSR'yi CA'da imzalayın (aşağıdaki örnek), device.pem + ca.pem dosyalarını /etc/furnai'ye koyun ve
# sunucuda `INSERT INTO devices (id, machine_id, kind, cert_sha256) ...` ile cihazı makineye bağlayın.
set -eu
DEVICE_ID="${1:?cihaz kimliği gerekli (örn. edge-0001)}"
DIR=/etc/furnai
install -d -m 0750 -o root -g furnai "$DIR"

if [ ! -f "$DIR/device.key" ]; then
  openssl ecparam -name prime256v1 -genkey -noout -out "$DIR/device.key"
  chown root:furnai "$DIR/device.key"
  chmod 0640 "$DIR/device.key"
fi
openssl req -new -key "$DIR/device.key" -subj "/CN=$DEVICE_ID/O=FurnAI IoT" -out "$DIR/device.csr"

# CNC PC ajanı ile paylaşılan HMAC anahtarı (Mach3/Mach4 kullanılıyorsa CNC PC'ye güvenli yoldan kopyalayın).
if [ ! -f "$DIR/agent.key" ]; then
  openssl rand -hex 32 > "$DIR/agent.key"
  chown root:furnai "$DIR/agent.key"
  chmod 0640 "$DIR/agent.key"
fi

echo "CSR: $DIR/device.csr"
echo "CA tarafında imzalama örneği:"
echo "  openssl x509 -req -in device.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 825 -sha256 \\"
echo "    -extfile <(printf 'extendedKeyUsage=clientAuth\nkeyUsage=digitalSignature') -out device.pem"
echo "Sertifika parmak izi (devices.cert_sha256):  openssl x509 -in device.pem -noout -fingerprint -sha256"
