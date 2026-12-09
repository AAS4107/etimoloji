"""Etimokart istemcisi: hata olursa ayrıntısını OTOMATİK bir dosyaya yazar ve ekranda gösterir.
Dosya: Windows %APPDATA%\\etimokart\\hata.txt · Linux/macOS/Android ~/.etimokart/hata.txt
Bir sorun olursa bu dosyanın içeriğini kopyalayıp gönder."""
import os, sys, tempfile, threading, time, traceback


def _klasor():
    ap = os.environ.get("APPDATA")
    adaylar = [os.path.join(ap, "etimokart")] if ap else []
    adaylar.append(os.path.join(os.path.expanduser("~"), ".etimokart"))
    for p in adaylar:
        try:
            os.makedirs(p, exist_ok=True)
            return p
        except OSError:
            pass
    return tempfile.gettempdir()


DOSYA = os.path.join(_klasor(), "hata.txt")


def yaz(baslik, metin=None):
    metin = metin if metin is not None else traceback.format_exc()
    try:
        if os.path.exists(DOSYA) and os.path.getsize(DOSYA) > 512 * 1024:
            os.replace(DOSYA, DOSYA + ".eski")
        with open(DOSYA, "a", encoding="utf-8") as f:
            f.write("[%s] %s | Python %s | %s\n%s\n\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), baslik,
                    sys.version.split()[0], sys.platform, metin))
    except OSError:
        pass
    return DOSYA


def son_satir(metin):
    satirlar = [s for s in str(metin).strip().splitlines() if s.strip()]
    return satirlar[-1] if satirlar else "Bilinmeyen hata"


def kur(goster=None):
    """goster(mesaj): hatayı ekranda göstermek için isteğe bağlı fonksiyon."""
    def kanca(tip, deger, tb):
        metin = "".join(traceback.format_exception(tip, deger, tb))
        yaz("Yakalanmamış hata", metin)
        if goster:
            try:
                goster("Bir hata oluştu:\n%s\n\nAyrıntı şuraya yazıldı:\n%s" % (son_satir(metin), DOSYA))
            except Exception:
                pass
        sys.__excepthook__(tip, deger, tb)
    sys.excepthook = kanca
    if hasattr(threading, "excepthook"):
        threading.excepthook = lambda a: kanca(a.exc_type, a.exc_value, a.exc_traceback)
