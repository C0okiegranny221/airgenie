#!/bin/sh
# Self-signed HTTPS certificate for an in-person demo on a local network (phone hotspot or Wi-Fi), so other devices can
# use the microphone on the call page and the console. Browsers warn once per device; accept it ("visit this website" /
# "Advanced > Proceed"). Re-run if the Mac's address changes.
#   sh scripts/make_local_cert.sh            # uses this Mac's Wi-Fi address (en0)
#   sh scripts/make_local_cert.sh 192.168.1.20
# Then: HOST=0.0.0.0 SSL_CERTFILE=certs/local.pem SSL_KEYFILE=certs/local-key.pem .venv/bin/python server.py
set -e
cd "$(dirname "$0")/.."
IP="${1:-$(ipconfig getifaddr en0)}"
[ -n "$IP" ] || { echo "No Wi-Fi address found; pass one: sh scripts/make_local_cert.sh <ip>"; exit 1; }
mkdir -p certs
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj "/CN=AirGenie demo" \
  -keyout certs/local-key.pem -out certs/local.pem \
  -addext "subjectAltName=IP:$IP,IP:127.0.0.1,DNS:localhost" \
  -addext "extendedKeyUsage=serverAuth" 2>/dev/null
echo "certs/local.pem made for https://$IP and https://localhost"
