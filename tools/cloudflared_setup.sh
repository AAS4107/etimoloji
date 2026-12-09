#!/usr/bin/env bash
# Cloudflare Tunnel ile sunucuyu internete açar (router'da port açmak gerekmez).
# Kullanım:  sudo bash cloudflared_setup.sh alanadi [hedef_port] [ikinci_alanadi]
#   örn: sudo bash cloudflared_setup.sh etimokart.com.tr 80 www.etimokart.com.tr
# Ön koşul: alan adın (etimokart.com.tr) Cloudflare'de olmalı (ücretsiz).
set -euo pipefail
HOST="${1:?Kullanım: sudo bash cloudflared_setup.sh alanadi [hedef_port: 8080 sunucu / 80 nginx]}"
PORT_TARGET="${2:-8080}"
ARCH="$(dpkg --print-architecture)"        # amd64 veya arm64
if ! command -v cloudflared >/dev/null; then
  curl -fsSL -o /tmp/cloudflared.deb "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${ARCH}.deb"
  dpkg -i /tmp/cloudflared.deb
fi
echo "==> Tarayıcıda açılan adresten Cloudflare hesabına giriş yap:"
cloudflared tunnel login
cloudflared tunnel create etimokart || true
cloudflared tunnel route dns etimokart "$HOST"
EXTRA="${3:-}"
[ -n "$EXTRA" ] && cloudflared tunnel route dns etimokart "$EXTRA" || true
ID="$(cloudflared tunnel list | awk '/etimokart/ {print $1; exit}')"
mkdir -p /etc/cloudflared
cp "/root/.cloudflared/${ID}.json" /etc/cloudflared/
cat > /etc/cloudflared/config.yml <<EOF
tunnel: ${ID}
credentials-file: /etc/cloudflared/${ID}.json
ingress:
  - hostname: ${HOST}
    service: http://127.0.0.1:${PORT_TARGET}
$( [ -n "$EXTRA" ] && printf '  - hostname: %s\n    service: http://127.0.0.1:%s\n' "$EXTRA" "$PORT_TARGET" )
  - service: http_status:404
EOF
cloudflared service install || true
systemctl enable --now cloudflared
sleep 3
curl -fsS "https://${HOST}/api/health" && echo && echo "TAMAM: https://${HOST} yayında. Bu adresi istemcilerde API_URL olarak kullan."
