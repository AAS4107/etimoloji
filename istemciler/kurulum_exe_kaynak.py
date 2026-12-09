"""Etimokart KURULUM programı (exe_olustur.py bunu PyInstaller ile Kurulum.exe yapar).
İçine gömülü uygulamayı kullanıcı klasörüne kurar, masaüstü + başlat menüsü kısayolu koyar, "Programlar" listesine kaldırıcı ekler.
Yönetici hakkı gerekmez. Sessiz kurulum: Kurulum.exe /sessiz"""
import json, os, shutil, subprocess, sys, time, traceback

WIN = os.name == "nt"
KAYNAK = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def mesaj(metin, baslik="Etimokart Kurulum", soru=False):
    """Windows'ta iletişim kutusu; başka yerde konsol. Soru ise True/False döner."""
    if WIN:
        import ctypes
        bayrak = 0x24 if soru else 0x40                    # Evet/Hayır+soru  |  bilgi
        return ctypes.windll.user32.MessageBoxW(0, metin, baslik, bayrak) == 6 if soru else (ctypes.windll.user32.MessageBoxW(0, metin, baslik, bayrak), True)[1]
    print(baslik + ": " + metin)
    return True


def kisayol_yolu():
    ap = os.environ.get("APPDATA", "")
    return {"masaustu": os.path.join(os.path.expanduser("~"), "Desktop"),
            "menu": os.path.join(ap, "Microsoft", "Windows", "Start Menu", "Programs")}


def kisayol_yap(lnk, hedef, calisma):
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');$s.TargetPath='%s';"
          "$s.WorkingDirectory='%s';$s.Save()" % (lnk, hedef, calisma))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, creationflags=0x08000000)


def kur(bilgi):
    ad, exe = bilgi["ad"], bilgi["exe"]
    hedef = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", ad)
    os.makedirs(hedef, exist_ok=True)
    shutil.copy2(os.path.join(KAYNAK, exe), os.path.join(hedef, exe))
    uyg = os.path.join(hedef, exe)

    for yer, klasor in kisayol_yolu().items():
        os.makedirs(klasor, exist_ok=True)
        kisayol_yap(os.path.join(klasor, ad + ".lnk"), uyg, hedef)

    # Kaldırıcı + "Programlar ve Özellikler" kaydı
    kaldir = os.path.join(hedef, "Kaldir.bat")
    with open(kaldir, "w", encoding="utf-8") as f:
        f.write('@echo off\r\nchcp 65001 >nul\r\ndel "%s" 2>nul\r\ndel "%s" 2>nul\r\n'
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\%s" /f >nul 2>nul\r\n'
                'start "" /b cmd /c "ping -n 3 127.0.0.1 >nul & rmdir /s /q ""%s"""\r\n'
                % (os.path.join(kisayol_yolu()["masaustu"], ad + ".lnk"), os.path.join(kisayol_yolu()["menu"], ad + ".lnk"), ad, hedef))
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\\" + ad) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, ad)
            winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, hedef)
            winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, '"%s"' % kaldir)
            winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, "Etimokart")
    except Exception:
        pass
    return uyg


def main():
    sessiz = "/sessiz" in sys.argv
    if not WIN:
        print("Bu kurulum programı Windows içindir."); return 1
    with open(os.path.join(KAYNAK, "kurulum_bilgi.json"), encoding="utf-8") as f:
        bilgi = json.load(f)
    if not sessiz and not mesaj("%s bilgisayarına kurulsun mu?" % bilgi["ad"], soru=True):
        return 0
    uyg = kur(bilgi)
    if not sessiz and mesaj("Kurulum tamamlandı.\n\nMasaüstüne ve başlat menüsüne kısayol eklendi.\nŞimdi açılsın mı?", soru=True):
        subprocess.Popen([uyg], cwd=os.path.dirname(uyg))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        metin = traceback.format_exc()
        klasor = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "etimokart")
        try:
            os.makedirs(klasor, exist_ok=True)
            with open(os.path.join(klasor, "kurulum_hata.txt"), "a", encoding="utf-8") as f:
                f.write("[%s] KURULUM HATASI\n%s\n\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), metin))
        except OSError:
            pass
        mesaj("Kurulum sırasında hata oluştu:\n%s\n\nAyrıntı şuraya yazıldı:\n%s" % (metin.strip().splitlines()[-1], os.path.join(klasor, "kurulum_hata.txt")), "Etimokart Kurulum - Hata")
        sys.exit(1)
