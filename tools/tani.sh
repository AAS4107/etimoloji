#!/usr/bin/env bash
# Etimokart tanı raporu: sorun olduğunda tek komutla her şeyi toplar.
#   sudo etimokart-tani        (ya da: sudo bash tools/tani.sh)
# Rapor /root/etimokart_tani.txt dosyasına yazılır ve ekrana basılır; içeriğini kopyalayıp gönder.
# Şifreler/anahtarlar raporda gizlenir.
OUT=/root/etimokart_tani.txt
ENVF=/etc/etimokart.env
DATA=/var/lib/etimokart
PORT="$(grep -s '^ETIMOKART_PORT=' "$ENVF" | cut -d= -f2)"; PORT="${PORT:-8080}"
gizle() { sed -E 's/((SECRET_KEY|PASSWORD|TOKEN)[A-Z_]*=).*/\1***gizli***/'; }
bolum() { printf '\n===== %s =====\n' "$1"; }
{
  echo "Etimokart tanı raporu — $(date '+%Y-%m-%d %H:%M:%S')"
  bolum "Sistem";            . /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-?}"; uname -a; python3 --version 2>&1
  bolum "Disk / bellek";     df -h / "$DATA" 2>&1 | head -5; free -m 2>&1 | head -3
  bolum "Servis durumu";     systemctl is-active etimokart 2>&1; systemctl status etimokart --no-pager -l 2>&1 | head -15
  bolum "API sağlık";        curl -sS -m 5 "http://127.0.0.1:$PORT/api/health" 2>&1; echo
  bolum "Dinlenen portlar";  ss -ltnp 2>/dev/null | grep -E ":(80|443|$PORT)\b" || echo "(80/443/$PORT dinleyen yok)"
  bolum "nginx";             systemctl is-active nginx 2>&1; nginx -t 2>&1
  bolum "Ayarlar (gizli)";   gizle < "$ENVF" 2>&1
  bolum "Sunucu günlüğü (son 60 satır)"; journalctl -u etimokart -n 60 --no-pager 2>&1
  bolum "hata.log (son 80 satır)";       tail -n 80 "$DATA/hata.log" 2>&1
  bolum "Supabase bağlantı testi"; python3 /opt/etimokart/backup.py --env "$ENVF" --supabase-test 2>&1
  bolum "Yedek günlüğü (son 20 satır)";  tail -n 20 "$DATA/backup.log" 2>&1
  bolum "Yedek dosyaları";   ls -la "$DATA/backups" 2>&1 | tail -8
  bolum "Kurulum günlüğü (son 40 satır)"; tail -n 40 /var/log/etimokart_kurulum.log 2>&1
  bolum "nginx hata günlüğü (son 25 satır)"; tail -n 25 /var/log/nginx/error.log 2>&1
} 2>&1 | gizle | tee "$OUT"
echo; echo ">>> Rapor kaydedildi: $OUT  (yukarıdaki metnin hepsini kopyalayıp gönder)"
