#!/usr/bin/env python3
"""ETİMOKART — TAM OTOMATİK EXE ÜRETİCİ (Windows için; Python standart kütüphanesi yeterli).

Tek komut:   python exe_olustur.py            (ya da OTO_EXE_YAP.bat'a çift tıkla)

Kendine bir klasör açar:   ~/Etimokart_Sistem   (Windows: C:\\Kullanıcılar\\ADIN\\Etimokart_Sistem)
    kaynak/    uygulama kaynaklarının çalışma kopyası
    ortam/     sanal Python ortamı (gerekli paketler buraya kurulur)
    cikti/     SONUÇ: Etimokart.exe, Etimokart-Kurulum.exe, Etimokart-Masaustu.exe, Etimokart-Masaustu-Kurulum.exe
    kayitlar/  kayit.txt (her şeyin kaydı) ve hata.txt (hata olursa ayrıntı, OTOMATİK yazılır)
Sonunda cikti klasörünü kendisi açar.

Seçenekler:  --api https://api.alanadin.com   --sadece pc|masaustu   --sor-yok   --klasor YOL   --deneme (derleme yapmaz)
"""
import argparse, json, os, re, shutil, subprocess, sys, time, traceback

BURASI = os.path.dirname(os.path.abspath(__file__))
WIN = os.name == "nt"
UZ = ".exe" if WIN else ""
VARSAYILAN_API = "https://api.etimokart.com.tr"
UYGULAMALAR = {
    "pc":       {"ad": "Etimokart",          "exe": "Etimokart",          "giris": "main.py",      "paketler": ["kivy[base]>=2.3.0", "certifi"],
                 "ekle": ["--collect-all", "kivy", "--collect-data", "certifi"]},
    "masaustu": {"ad": "Etimokart Masaüstü", "exe": "Etimokart-Masaustu", "giris": "etimokart.py", "paketler": [], "ekle": []},
}


class Kayit:
    def __init__(self, klasor):
        os.makedirs(klasor, exist_ok=True)
        self.k = os.path.join(klasor, "kayit.txt")
        self.h = os.path.join(klasor, "hata.txt")

    def yaz(self, m=""):
        print(m, flush=True)
        with open(self.k, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), m))

    def hata(self, baslik, ayrinti):
        with open(self.h, "a", encoding="utf-8") as f:
            f.write("[%s] %s | Python %s | %s\n%s\n\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), baslik, sys.version.split()[0], sys.platform, ayrinti))


def calistir(kayit, komut, **kw):
    kayit.yaz("   $ " + " ".join(komut))
    p = subprocess.Popen(komut, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **kw)
    son = []
    for satir in p.stdout:
        satir = satir.rstrip()
        son.append(satir)
        if len(son) > 40:
            son.pop(0)
        with open(kayit.k, "a", encoding="utf-8") as f:
            f.write("    " + satir + "\n")
    if p.wait() != 0:
        raise RuntimeError("Komut başarısız (kod %d): %s\n--- son satırlar ---\n%s" % (p.returncode, " ".join(komut), "\n".join(son)))


def api_yaz(klasor, adres):
    p = os.path.join(klasor, "api.py")
    s = open(p, encoding="utf-8").read()
    yeni, n = re.subn(r'(os\.environ\.get\("ETIMOKART_API", )"[^"]*"(\))', lambda m: m.group(1) + '"' + adres + '"' + m.group(2), s)
    if n != 1:
        raise RuntimeError("api.py içinde API_URL satırı bulunamadı.")
    open(p, "w", encoding="utf-8").write(yeni)


def adres_dogrula(a):
    a = (a or VARSAYILAN_API).strip().rstrip("/")
    if not re.match(r"^https://[A-Za-z0-9.-]+(:\d+)?$", a) and not re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$", a):
        raise SystemExit("API adresi https://alanadin.com biçiminde olmalı.")
    return a


def py_bul(ortam):
    return os.path.join(ortam, "Scripts" if WIN else "bin", "python" + UZ)


def uygulama_yap(kayit, anahtar, ana, py, api, deneme):
    u = UYGULAMALAR[anahtar]
    kaynak = os.path.join(ana, "kaynak", anahtar)
    cikti = os.path.join(ana, "cikti")
    gecici = os.path.join(ana, "ortam", "derleme_" + anahtar)
    kayit.yaz("\n=== %s derleniyor ===" % u["ad"])
    api_yaz(kaynak, api)
    if deneme:
        kayit.yaz("   (deneme kipi: derleme atlandı)"); return []
    shutil.rmtree(gecici, ignore_errors=True)
    os.makedirs(gecici)
    if u["paketler"]:
        kayit.yaz("Paketler kuruluyor (Kivy büyük, internet gerekir)...")
        calistir(kayit, [py, "-m", "pip", "install", "--disable-pip-version-check"] + u["paketler"])
    kayit.yaz("EXE derleniyor (PyInstaller)...")
    calistir(kayit, [py, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed", "--name", u["exe"],
                     "--distpath", os.path.join(gecici, "dist"), "--workpath", os.path.join(gecici, "is"),
                     "--specpath", gecici] + u["ekle"] + [os.path.join(kaynak, u["giris"])], cwd=kaynak)
    exe = os.path.join(gecici, "dist", u["exe"] + UZ)
    if not os.path.exists(exe):
        raise RuntimeError("EXE oluşmadı: " + exe)
    sonuc = [shutil.copy2(exe, os.path.join(cikti, u["exe"] + UZ))]

    kayit.yaz("Kurulum programı derleniyor...")
    bilgi = os.path.join(gecici, "kurulum_bilgi.json")
    json.dump({"ad": u["ad"], "exe": u["exe"] + UZ}, open(bilgi, "w", encoding="utf-8"), ensure_ascii=False)
    ayrac = os.pathsep
    calistir(kayit, [py, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed", "--name", u["exe"] + "-Kurulum",
                     "--distpath", os.path.join(gecici, "dist2"), "--workpath", os.path.join(gecici, "is2"), "--specpath", gecici,
                     "--add-data", exe + ayrac + ".", "--add-data", bilgi + ayrac + ".",
                     os.path.join(ana, "kaynak", "kurulum_exe_kaynak.py")])
    k = os.path.join(gecici, "dist2", u["exe"] + "-Kurulum" + UZ)
    sonuc.append(shutil.copy2(k, os.path.join(cikti, u["exe"] + "-Kurulum" + UZ)))
    return sonuc


def main():
    ap = argparse.ArgumentParser(description="Etimokart tam otomatik EXE üretici")
    ap.add_argument("--api"); ap.add_argument("--sadece", choices=list(UYGULAMALAR))
    ap.add_argument("--klasor"); ap.add_argument("--sor-yok", action="store_true"); ap.add_argument("--deneme", action="store_true")
    a = ap.parse_args()

    ana = os.path.abspath(a.klasor or os.path.join(os.path.expanduser("~"), "Etimokart_Sistem"))
    for alt in ("kaynak", "ortam", "cikti", "kayitlar"):
        os.makedirs(os.path.join(ana, alt), exist_ok=True)
    kayit = Kayit(os.path.join(ana, "kayitlar"))
    kayit.yaz("ETİMOKART otomatik EXE üretimi başladı — klasör: " + ana)

    if sys.version_info < (3, 8):
        raise SystemExit("Python 3.8 veya üstü gerekli (python.org).")
    api = a.api
    if api is None and not a.sor_yok and sys.stdin.isatty():
        api = input("API adresi (boş bırak = %s): " % VARSAYILAN_API).strip() or None
    api = adres_dogrula(api)
    kayit.yaz("API adresi: " + api)

    kayit.yaz("\nKaynaklar çalışma klasörüne kopyalanıyor...")
    for ad in ("pc", "masaustu"):
        shutil.copytree(os.path.join(BURASI, ad), os.path.join(ana, "kaynak", ad), dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.bat", "OKU.txt", "build", "dist"))
    shutil.copy2(os.path.join(BURASI, "kurulum_exe_kaynak.py"), os.path.join(ana, "kaynak", "kurulum_exe_kaynak.py"))

    py = sys.executable
    if not a.deneme:
        ortam = os.path.join(ana, "ortam", "venv")
        if not os.path.exists(py_bul(ortam)):
            kayit.yaz("\nSanal Python ortamı kuruluyor...")
            calistir(kayit, [sys.executable, "-m", "venv", ortam])
        py = py_bul(ortam)
        kayit.yaz("PyInstaller kuruluyor...")
        calistir(kayit, [py, "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip", "pyinstaller"])

    liste = [a.sadece] if a.sadece else list(UYGULAMALAR)
    uretilen, basarisiz = [], []
    for anahtar in liste:
        try:
            uretilen += uygulama_yap(kayit, anahtar, ana, py, api, a.deneme)
        except Exception as e:
            basarisiz.append(anahtar)
            kayit.hata("%s derlenemedi" % UYGULAMALAR[anahtar]["ad"], traceback.format_exc())
            kayit.yaz("!! %s derlenemedi: %s" % (UYGULAMALAR[anahtar]["ad"], str(e).splitlines()[0]))

    cikti = os.path.join(ana, "cikti")
    with open(os.path.join(cikti, "BENI_OKU.txt"), "w", encoding="utf-8") as f:
        f.write("ETİMOKART — üretilen dosyalar\n\n"
                "Etimokart-Kurulum.exe           PC uygulamasını kurar (kısayol + kaldırıcı).\n"
                "Etimokart-Masaustu-Kurulum.exe  Masaüstü uygulamasını kurar.\n"
                "Etimokart.exe / Etimokart-Masaustu.exe  Kurulum gerektirmeden doğrudan çalışır.\n\n"
                "API adresi: %s (uygulamanın içine gömülüdür; değişirse yeniden üret)\n"
                "Windows 'Tanınmayan uygulama' derse: Ek bilgi > Yine de çalıştır (dosyalar imzasız).\n"
                "Hata olursa: kayitlar\\hata.txt içeriğini gönder.\n" % api)

    kayit.yaz("\n==================== SONUÇ ====================")
    for d in uretilen:
        kayit.yaz("  ✔ " + d)
    for b in basarisiz:
        kayit.yaz("  ✘ %s — ayrıntı: %s" % (UYGULAMALAR[b]["ad"], kayit.h))
    kayit.yaz("Çıktı klasörü: " + cikti)
    try:
        if WIN:
            os.startfile(cikti)                                   # klasörü kendisi açar
        elif shutil.which("xdg-open") and os.environ.get("DISPLAY"):
            subprocess.Popen(["xdg-open", cikti])
    except Exception:
        pass
    return 1 if basarisiz and not uretilen else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        metin = traceback.format_exc()
        try:
            Kayit(os.path.join(os.path.expanduser("~"), "Etimokart_Sistem", "kayitlar")).hata("Genel hata", metin)
        except OSError:
            pass
        ipucu = "\nİPUCU: Paket indirilemediyse internet bağlantını kontrol edip aynı komutu tekrar çalıştır (kalan işler devam eder)." if "pip" in metin else ""
        print("\n############ HATA ############\n" + metin + ipucu + "\nAyrıntı: ~/Etimokart_Sistem/kayitlar/hata.txt")
        sys.exit(1)
