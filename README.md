# Etimokart — Tam Paket

## Sunucuyu kurmak (Ubuntu/Debian) — tek komut, SORU SORMAZ
```bash
unzip Etimokart_Tam.zip && cd Etimokart
sudo bash install.sh
```
`install.sh` TEK BAŞINA yeter: sunucu, site, nginx, yedek, Supabase, yönetici hesabı, HTTPS ve Windows araçları içinde gömülüdür.
Otomatik yaptıkları: e-posta `etimokart@gmail.com` (HTTPS sertifikası dahil) · Supabase adresi + anahtar girilir ve denenir · `etimokart@gmail.com` yönetici hesabı rastgele şifreyle açılır (şifre ekrana yazılır, `/root/etimokart_yonetici.txt`) · dolu port/apache2/apt kilidi/CRLF sorunları çözülür.
Değiştirmek için (hepsi isteğe bağlı): `ALAN_ADI=alanadin.com YONETICI=ad EPOSTA=mail SUPABASE_ANAHTAR=sb_secret_... sudo -E bash install.sh`
Diğer komutlar: `sudo bash install.sh tani` · `sudo bash install.sh supabase` · `sudo bash install.sh kaldir`.
Hata olursa kurulum DURUR ve rapor otomatik `/root/etimokart_hata.txt` dosyasına yazılır (içeriğini gönder).

## Supabase (bir kez elle: SQL)
Supabase > SQL Editor'de `tools/supabase_yedek.sql` içeriğini çalıştır (install.sh tablo yoksa SQL'i ekrana basar). Publishable anahtar yalnızca-ekleme modunda çalışır (yedek eklenir, o anahtarla okunamaz/silinemez); eski yedekleri Supabase'deki pg_cron işi 2 gün sonra siler.

## Windows EXE ve Kurulum.exe
Sunucu kurulunca `http://alanadin.com/indir/Etimokart_Windows_Araclari.zip` indir, aç, `OTO_EXE_YAP.bat`'a çift tıkla. Aynı araçlar `istemciler/` içindedir; GitHub için `.github/workflows` hazırdır.

## Dosya indirme ve Yönetici modu
* Sitedeki **⬇️ İndir** sayfası, sunucunun indirme klasöründeki dosyaları listeler (`/var/lib/etimokart/indir/`). `Etimokart-1.0-Android.apk` en üstte öne çıkar.
  Dosyaları (APK, AAB, EXE, DMG, DEB, RPM...) `install.sh`'ın yanındaki `indir/` klasörüne koyup (klasör boş gelir) `sudo bash install.sh` çalıştırabilir ya da doğrudan o klasöre kopyalayabilirsin (yeniden başlatma gerekmez).
* `Etimokart-1.0-Android.aab` herkese açık listede **görünmez ve indirilemez**; yalnızca Yönetici modunda (Dosyalar sekmesi) indirilir.
* **🛠️ Yönetici modu**: sitenin en altındaki bağlantı. Şifre `Etimokart-Admin-2026` (değiştirmek için `/etc/etimokart.env` içinde `ETIMOKART_ADMIN_PASSWORD=...` yaz, `sudo systemctl restart etimokart`).
  Oyuncular: altın/puan ver-kır, eşya ver-al, şifre sıfırla, engelle, sil · Sunucu logları (olaylar, yönetici işlemleri, hatalar, HTTP erişimi) · Dosyalar.

## Klasörler
`server/` API · `site/` web sitesi + nginx · `tools/` yedek, SQL, tanı · `istemciler/` Android, PC, Masaüstü, EXE üretici · `install.sh` hepsini kuran tek dosya.
Testler: `python3 -I server/tests/test_server.py`
