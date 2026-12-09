#!/usr/bin/env python3
"""Etimokart istemci kurulumu (Python ile) — Windows ve Linux.

Kullanım:
    python kur.py                         menüden seç
    python kur.py pc                      Kivy'li PC uygulamasını kur
    python kur.py masaustu                Tkinter'li masaüstü uygulamasını kur
    python kur.py pc --api https://api.alanadin.com
    python kur.py pc --kaldir             kaldır

Yaptıkları: dosyaları kullanıcı klasörüne kopyalar, gerekirse sanal ortam + paketleri kurar (Kivy: internet gerekir),
API adresini ayarlar, başlatıcı ve masaüstü/başlat menüsü kısayolu oluşturur.
Yönetici hakkı gerekmez. Hata olursa ayrıntı kur_hata.txt dosyasına OTOMATİK yazılır.
"""
import argparse, os, re, shutil, subprocess, sys, time, traceback

BURASI = os.path.dirname(os.path.abspath(__file__))
WIN = os.name == "nt"
UYGULAMALAR = {
    "pc":       {"ad": "Etimokart",           "giris": "main.py",       "paketler": ["kivy[base]>=2.3.0", "certifi"]},
    "masaustu": {"ad": "Etimokart Masaüstü",  "giris": "etimokart.py",  "paketler": []},
}
HATA_DOSYASI = os.path.join(os.path.expanduser("~"), "kur_hata.txt")


def hedef(anahtar):
    kok = os.environ.get("LOCALAPPDATA") if WIN else os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(kok or os.path.expanduser("~"), "Etimokart", anahtar)


def kisayol_klasorleri():
    if WIN:
        ap = os.environ.get("APPDATA", "")
        return {"masaustu": os.path.join(os.path.expanduser("~"), "Desktop"),
                "menu": os.path.join(ap, "Microsoft", "Windows", "Start Menu", "Programs")}
    return {"masaustu": os.path.join(os.path.expanduser("~"), "Desktop"),
            "menu": os.path.join(os.path.expanduser("~"), ".local", "share", "applications")}


def adim(m):
    print("\n==> " + m, flush=True)


def calistir(komut, **kw):
    print("   $ " + " ".join(komut), flush=True)
    subprocess.run(komut, check=True, **kw)


def api_yaz(klasor, adres):
    p = os.path.join(klasor, "api.py")
    s = open(p, encoding="utf-8").read()
    yeni, n = re.subn(r'(os\.environ\.get\("ETIMOKART_API", )"[^"]*"(\))', lambda m: m.group(1) + '"' + adres + '"' + m.group(2), s)
    if n != 1:
        raise RuntimeError("api.py içinde API_URL satırı bulunamadı.")
    open(p, "w", encoding="utf-8").write(yeni)


def adres_dogrula(a):
    a = a.strip().rstrip("/")
    if not re.match(r"^https://[A-Za-z0-9.-]+(:\d+)?$", a) and not re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$", a):
        raise SystemExit("API adresi https://alanadin.com biçiminde olmalı (yalnızca yerel denemede http://localhost olabilir).")
    return a


def kur(anahtar, api, bagimlilik_atla):
    u = UYGULAMALAR[anahtar]
    kaynak = os.path.join(BURASI, anahtar)
    if not os.path.isdir(kaynak):
        raise SystemExit("Klasör yok: %s (kur.py, 'pc' ve 'masaustu' klasörleriyle aynı yerde olmalı)" % kaynak)
    if sys.version_info < (3, 8):
        raise SystemExit("Python 3.8 veya üstü gerekli.")
    hdf = hedef(anahtar)

    adim("Dosyalar kopyalanıyor → " + hdf)
    os.makedirs(hdf, exist_ok=True)
    shutil.copytree(kaynak, hdf, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.bat", "OKU.txt", "requirements.txt"))
    if api:
        api_yaz(hdf, adres_dogrula(api))
        print("   API adresi: " + api)

    py = sys.executable
    if u["paketler"] and not bagimlilik_atla:
        adim("Sanal ortam ve paketler kuruluyor (internet gerekir, birkaç dakika sürebilir)")
        venv = os.path.join(hdf, "venv")
        calistir([py, "-m", "venv", venv])
        py = os.path.join(venv, "Scripts" if WIN else "bin", "python.exe" if WIN else "python")
        calistir([py, "-m", "pip", "install", "--upgrade", "pip"])
        calistir([py, "-m", "pip", "install"] + u["paketler"])
    elif not u["paketler"] and not WIN:
        try:
            import tkinter  # noqa: F401
        except ImportError:
            raise SystemExit("Tkinter yok. Kur:  sudo apt install -y python3-tk   sonra tekrar çalıştır.")

    adim("Başlatıcı ve kısayollar oluşturuluyor")
    giris = os.path.join(hdf, u["giris"])
    kl = kisayol_klasorleri()
    if WIN:
        pyw = py[:-len("python.exe")] + "pythonw.exe" if py.endswith("python.exe") else py
        pyw = pyw if os.path.exists(pyw) else py
        for yer in ("masaustu", "menu"):
            os.makedirs(kl[yer], exist_ok=True)
            lnk = os.path.join(kl[yer], u["ad"] + ".lnk")
            ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');$s.TargetPath='%s';"
                  "$s.Arguments='\"%s\"';$s.WorkingDirectory='%s';$s.Save()" % (lnk, pyw, giris, hdf))
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
    else:
        sh = os.path.join(hdf, "baslat.sh")
        open(sh, "w").write('#!/bin/sh\ncd "%s"\nexec "%s" "%s"\n' % (hdf, py, giris))
        os.chmod(sh, 0o755)
        for yer in ("masaustu", "menu"):
            os.makedirs(kl[yer], exist_ok=True)
            d = os.path.join(kl[yer], "etimokart-%s.desktop" % anahtar)
            open(d, "w", encoding="utf-8").write("[Desktop Entry]\nType=Application\nName=%s\nExec=%s\nTerminal=false\nCategories=Game;\n" % (u["ad"], sh))
            os.chmod(d, 0o755)

    adim("BİTTİ")
    print("• Kurulum yeri : " + hdf)
    print("• Başlatmak için masaüstündeki / başlat menüsündeki '%s' kısayolunu aç." % u["ad"])
    print("• Bir hata olursa ayrıntı: " + ("%APPDATA%\\etimokart\\hata.txt" if WIN else "~/.etimokart/hata.txt"))
    print("• Kaldırmak için: python kur.py %s --kaldir" % anahtar)


def kaldir(anahtar):
    u = UYGULAMALAR[anahtar]
    hdf = hedef(anahtar)
    adim("Kaldırılıyor: " + hdf)
    shutil.rmtree(hdf, ignore_errors=True)
    kl = kisayol_klasorleri()
    for yer in ("masaustu", "menu"):
        for ad in (u["ad"] + ".lnk", "etimokart-%s.desktop" % anahtar):
            try:
                os.remove(os.path.join(kl[yer], ad))
            except OSError:
                pass
    print("Kaldırıldı. (Hata kayıtları ve hesabın silinmedi; hesap sunucudadır.)")


def menu():
    print("Etimokart kurulumu\n  1) PC uygulaması (Kivy)\n  2) Masaüstü uygulaması (Tkinter)\n  3) Kaldır")
    c = input("Seçim [1/2/3]: ").strip()
    if c == "3":
        k = input("Hangisi? [1=pc, 2=masaustu]: ").strip()
        return ("pc" if k == "1" else "masaustu"), True
    if c not in ("1", "2"):
        raise SystemExit("Geçersiz seçim.")
    return ("pc" if c == "1" else "masaustu"), False


def main():
    ap = argparse.ArgumentParser(description="Etimokart istemci kurulumu")
    ap.add_argument("uygulama", nargs="?", choices=list(UYGULAMALAR))
    ap.add_argument("--api", help="API adresi, ör. https://api.alanadin.com")
    ap.add_argument("--kaldir", action="store_true")
    ap.add_argument("--bagimlilik-atla", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.uygulama:
        anahtar, sil = a.uygulama, a.kaldir
    else:
        anahtar, sil = menu()
    if sil:
        return kaldir(anahtar)
    api = a.api
    if api is None and sys.stdin.isatty():
        api = input("API adresi (boş bırak = varsayılan https://api.etimokart.com.tr): ").strip() or None
    kur(anahtar, api, a.bagimlilik_atla)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        metin = traceback.format_exc()
        try:
            with open(HATA_DOSYASI, "a", encoding="utf-8") as f:
                f.write("[%s] KURULUM HATASI | Python %s | %s\n%s\n\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), sys.version.split()[0], sys.platform, metin))
        except OSError:
            pass
        print("\n############ HATA ############\n" + metin + "\nAyrıntı şuraya yazıldı: " + HATA_DOSYASI)
        sys.exit(1)
