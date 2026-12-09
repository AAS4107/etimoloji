#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Etimokart — Masaüstü sürümü (Tkinter). Windows, macOS ve Linux'ta çalışır.

Bu sürüm YENİ SUNUCUYA bağlanır: kelimeler, cevaplar, puan ve altın sunucudadır;
bu program yalnızca tahmini gönderir. Hesap, arkadaş, canlı kapışma, mağaza ve
sıralama tablosu hepsi sunucudandır.

ÇALIŞTIRMA
  1) Python 3.8+ gerekir. Tkinter ile birlikte gelir.
       Ubuntu/Debian:  sudo apt install python3-tk
       Windows/macOS:  python.org'dan Python'u kurmak yeter.
  2) Bu klasörde:   python3 etimokart.py        (Windows:  py etimokart.py)
  Sunucu adresi:    api.py içindeki API_URL ya da  ETIMOKART_API=https://alanadin.com  ortam değişkeni.
"""
import os
import sys
import time
import queue
import threading
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import api  # noqa: E402
import hata_kaydi  # noqa: E402

LEVELS = (("kolay", "Kolay", "#27ae60", "99 kelime, 10 can"),
          ("orta", "Orta", "#e67e22", "107 kelime, 5 can"),
          ("zor", "Zor", "#c0392b", "51 kelime, 3 can"))
LEVEL_NAME = {k: n for k, n, _c, _i in LEVELS}
FONT = "Segoe UI" if os.name == "nt" else "Helvetica"
ROUND_SECONDS = 20.0


def settings_path():
    d = os.path.join(os.path.expanduser("~"), ".etimokart")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return os.path.join(d, "ayar.json")


def mix(a, b, t):
    def p(h):
        h = h.lstrip("#")
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    x, y = p(a), p(b)
    return "#%02x%02x%02x" % tuple(int(x[i] * (1 - t) + y[i] * t) for i in range(3))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Etimokart")
        self.geometry("920x720")
        self.minsize(640, 560)
        self.prefs = api.Settings(settings_path())
        self.client = api.Client(token=self.prefs.get("token") or "")
        self.user = None
        self.shop = None
        self.items = {}
        self.G = None
        self.busy = False
        self._q = queue.Queue()
        self._jobs = []
        self._sid = 0
        self.duel_id = None
        self.duel_view = None
        self.duel_at = 0.0
        self.pal = self.palette()
        self.body = tk.Frame(self)
        self.body.pack(fill="both", expand=True)
        self.after(50, self._pump)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        if self.client.token:
            self.screen_wait("Giriş yapılıyor…")
            self.call(self.client.me, self._resume_ok, lambda e: self.screen_login(), keep=True)
        else:
            self.screen_login()

    # ------------------------------------------------------------ renkler
    def palette(self):
        tint = None
        if self.user and self.items:
            act = (self.user.get("active") or {}).get("bg")
            it = self.items.get(act) if act else None
            tint = it.get("tint") if it else None
        if tint and tint != "rainbow":
            return dict(bg=tint, card=mix(tint, "#ffffff", 0.10), fg="#f1f5f9", sub="#b6c2d2", field=mix(tint, "#000000", 0.35))
        if self.prefs.get("dark_mode") is False:
            return dict(bg="#f1f5f9", card="#ffffff", fg="#0f172a", sub="#475569", field="#e2e8f0")
        return dict(bg="#0f172a", card="#1e293b", fg="#f1f5f9", sub="#94a3b8", field="#0b1220")

    # ------------------------------------------------------------ ağ / iş parçacığı
    def call(self, fn, ok=None, err=None, keep=False):
        """fn'yi arka planda çalıştırır; sonuç ana iş parçacığında ok/err ile gelir."""
        sid = self._sid

        def work():
            try:
                res = fn()
            except api.ApiError as e:
                self._q.put((sid, keep, False, e, ok, err))
                return
            except Exception as e:  # beklenmeyen
                self._q.put((sid, keep, False, api.ApiError("Beklenmeyen hata: " + type(e).__name__), ok, err))
                return
            self._q.put((sid, keep, True, res, ok, err))
        threading.Thread(target=work, daemon=True).start()

    def _pump(self):
        try:
            while True:
                sid, keep, good, payload, ok, err = self._q.get_nowait()
                if sid != self._sid and not keep:
                    continue          # ekran bu arada değişti
                try:
                    if good:
                        if ok:
                            ok(payload)
                    elif payload.code == "unauthorized" and self.user:
                        self.session_expired()
                    elif err:
                        err(payload)
                    else:
                        self.notice("Hata", str(payload))
                except tk.TclError:
                    pass
        except queue.Empty:
            pass
        try:
            self.after(50, self._pump)
        except tk.TclError:
            pass

    def job(self, ms, fn):
        jid = self.after(ms, fn)
        self._jobs.append(jid)
        return jid

    def session_expired(self):
        self.prefs.set(token="")
        self.client.token = ""
        self.user = None
        self.G = None
        self.screen_login("Oturumun süresi doldu, tekrar giriş yap.")

    # ------------------------------------------------------------ küçük araçlar
    def clear(self):
        self._sid += 1
        for j in self._jobs:
            try:
                self.after_cancel(j)
            except (tk.TclError, ValueError):
                pass
        self._jobs = []
        self.pal = self.palette()
        for w in self.body.winfo_children():
            w.destroy()
        self.body.configure(bg=self.pal["bg"])
        self.configure(bg=self.pal["bg"])
        self.unbind_all("<MouseWheel>")

    def label(self, parent, text, size=12, bold=False, color=None, **kw):
        return tk.Label(parent, text=text, font=(FONT, size, "bold" if bold else "normal"),
                        bg=kw.pop("bg", parent.cget("bg")), fg=color or self.pal["fg"], **kw)

    def button(self, parent, text, cmd, color="#0ea5e9", width=None, size=12):
        b = tk.Label(parent, text=text, font=(FONT, size, "bold"), bg=color, fg="white",
                     padx=16, pady=9, cursor="hand2", width=width)
        hover = mix(color, "#ffffff", 0.15)
        b.bind("<Enter>", lambda e: b.configure(bg=hover))
        b.bind("<Leave>", lambda e: b.configure(bg=color))
        b.bind("<Button-1>", lambda e: cmd())
        return b

    def entry(self, parent, show=None, size=14, width=24):
        e = tk.Entry(parent, font=(FONT, size), show=show, width=width, relief="flat", bg=self.pal["field"],
                     fg=self.pal["fg"], insertbackground=self.pal["fg"], highlightthickness=1,
                     highlightbackground=mix(self.pal["field"], "#888888", 0.4), highlightcolor="#0ea5e9")
        return e

    def card(self, parent=None, pad=20):
        c = tk.Frame(parent or self.body, bg=self.pal["card"], padx=pad, pady=pad,
                     highlightthickness=1, highlightbackground=mix(self.pal["card"], "#888888", 0.35))
        return c

    def center(self, width=480):
        outer = tk.Frame(self.body, bg=self.pal["bg"])
        outer.pack(fill="both", expand=True)
        c = self.card(outer)
        c.place(relx=0.5, rely=0.5, anchor="center", width=width)
        return c

    def scroll(self, parent):
        """Kaydırılabilir alan; iç çerçeveyi döndürür."""
        cv = tk.Canvas(parent, bg=self.pal["bg"], highlightthickness=0)
        sb = tk.Scrollbar(parent, orient="vertical", command=cv.yview)
        inner = tk.Frame(cv, bg=self.pal["bg"])
        win = cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)

        def wheel(e):
            cv.yview_scroll(-1 * (1 if e.delta > 0 else -1), "units")
        self.bind_all("<MouseWheel>", wheel)
        self.bind_all("<Button-4>", lambda e: cv.yview_scroll(-1, "units"))
        self.bind_all("<Button-5>", lambda e: cv.yview_scroll(1, "units"))
        return inner

    def topbar(self, title, back=None):
        bar = tk.Frame(self.body, bg=self.pal["bg"])
        bar.pack(fill="x", padx=18, pady=(14, 6))
        if back:
            self.button(bar, "← Geri", back, "#546e7a", size=11).pack(side="left")
        self.label(bar, title, 20, True).pack(side="left", padx=14)
        return bar

    def notice(self, title, text, on_close=None):
        self.dialog(title, text, [("Tamam", "#0ea5e9", on_close)])

    def confirm(self, title, text, on_yes, yes_text="Evet"):
        self.dialog(title, text, [("Vazgeç", "#546e7a", None), (yes_text, "#c0392b", on_yes)])

    def dialog(self, title, text, buttons):
        top = tk.Toplevel(self)
        top.title(title)
        top.configure(bg=self.pal["card"])
        top.transient(self)
        top.resizable(False, False)
        self.label(top, title, 15, True, bg=self.pal["card"]).pack(padx=24, pady=(18, 6))
        self.label(top, text, 12, bg=self.pal["card"], wraplength=360, justify="center").pack(padx=24, pady=6)
        row = tk.Frame(top, bg=self.pal["card"])
        row.pack(pady=(10, 18))

        def make(cb):
            def go():
                top.destroy()
                if cb:
                    cb()
            return go
        for text_, color, cb in buttons:
            self.button(row, text_, make(cb), color, size=11).pack(side="left", padx=6)
        top.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - top.winfo_width()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - top.winfo_height()) // 3
        top.geometry("+%d+%d" % (max(0, x), max(0, y)))
        try:
            top.grab_set()
        except tk.TclError:
            pass

    # ------------------------------------------------------------ giriş / kayıt
    def screen_wait(self, text):
        self.clear()
        c = self.center(360)
        self.label(c, text, 14, True).pack(pady=20)

    def screen_login(self, message=""):
        self.clear()
        self.G = None
        c = self.center(440)
        self.label(c, "Etimokart", 28, True, "#0ea5e9").pack()
        self.label(c, "Eski kelimenin bugünkü halini bul", 11, color=self.pal["sub"]).pack(pady=(0, 14))
        self.auth_mode = "login"
        tabs = tk.Frame(c, bg=c.cget("bg"))
        tabs.pack(fill="x", pady=(0, 10))
        self.tab_login = self.button(tabs, "Giriş Yap", lambda: self._auth_tab("login"), "#0ea5e9", size=11)
        self.tab_reg = self.button(tabs, "Kayıt Ol", lambda: self._auth_tab("register"), "#546e7a", size=11)
        self.tab_login.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.tab_reg.pack(side="left", expand=True, fill="x", padx=(4, 0))
        self.label(c, "Kullanıcı adı", 11, color=self.pal["sub"]).pack(anchor="w")
        self.e_user = self.entry(c)
        self.e_user.pack(fill="x", pady=(2, 8), ipady=5)
        self.label(c, "Şifre (en az 6 karakter)", 11, color=self.pal["sub"]).pack(anchor="w")
        self.e_pass = self.entry(c, show="•")
        self.e_pass.pack(fill="x", pady=(2, 6), ipady=5)
        self.auth_msg = self.label(c, message, 11, True, "#ef4444", wraplength=380)
        self.auth_msg.pack(pady=4)
        self.auth_btn = self.button(c, "Giriş Yap", self.submit_auth)
        self.auth_btn.pack(fill="x", pady=(4, 0))
        self.e_pass.bind("<Return>", lambda e: self.submit_auth())
        self.e_user.bind("<Return>", lambda e: self.e_pass.focus_set())
        last = self.prefs.get("username")
        if last:
            self.e_user.insert(0, last)
            self.e_pass.focus_set()
        else:
            self.e_user.focus_set()

    def _auth_tab(self, mode):
        self.auth_mode = mode
        self.tab_login.configure(bg="#0ea5e9" if mode == "login" else "#546e7a")
        self.tab_reg.configure(bg="#0ea5e9" if mode == "register" else "#546e7a")
        self.auth_btn.configure(text="Giriş Yap" if mode == "login" else "Kayıt Ol")
        self.auth_msg.configure(text="")

    def submit_auth(self):
        if self.busy:
            return
        name = self.e_user.get().strip()
        pw = self.e_pass.get()
        if len(name) < 2:
            self.auth_msg.configure(text="Kullanıcı adı en az 2 karakter olmalı.")
            return
        if len(pw) < 6:
            self.auth_msg.configure(text="Şifre en az 6 karakter olmalı.")
            return
        self.busy = True
        self.auth_msg.configure(text="Bağlanılıyor…", fg=self.pal["sub"])
        fn = self.client.login if self.auth_mode == "login" else self.client.register

        def ok(res):
            self.busy = False
            self.prefs.set(token=res["token"], username=res["user"]["username"])
            self.enter(res["user"])

        def bad(e):
            self.busy = False
            self.auth_msg.configure(text=str(e), fg="#ef4444")
        self.call(lambda: fn(name, pw), ok, bad)

    def _resume_ok(self, u):
        self.enter(u)

    def enter(self, u):
        self.user = u
        self.screen_menu()
        self.call(self.client.shop, self._shop_ok, lambda e: None, keep=True)

    def _shop_ok(self, s):
        self.shop = s
        self.items = api.item_index(s)
        if self.user and self.user.get("active", {}).get("bg") in self.items:
            self.screen_menu_if_visible()

    def screen_menu_if_visible(self):
        if getattr(self, "_on_menu", False):
            self.screen_menu()

    def refresh_me(self, then=None):
        def ok(u):
            self.user = u
            if then:
                then()
        self.call(self.client.me, ok, lambda e: then() if then else None, keep=True)

    # ------------------------------------------------------------ ana menü
    def screen_menu(self):
        self.clear()
        self._on_menu = True
        u = self.user
        head = tk.Frame(self.body, bg=self.pal["bg"])
        head.pack(fill="x", padx=20, pady=(16, 4))
        self.label(head, "Etimokart", 24, True, "#0ea5e9").pack(side="left")
        self.label(head, "%s  ·  Altın: %s  ·  En yüksek: %s" % (u["username"], u["gold"], u["best_score"]), 12,
                   color=self.pal["sub"]).pack(side="right")
        c = self.card()
        c.pack(fill="x", padx=20, pady=8)
        nxt = u.get("next_title")
        self.label(c, "%s  ·  Sıralama: #%s / %s" % (u["title"], u["rank"], u["total_players"]), 14, True).pack(anchor="w")
        self.label(c, "Toplam puan: %s%s" % (u["total_score"], ("   ·   Sonraki ünvan: %s (%s puan)" % (nxt["name"], nxt["need"])) if nxt else ""),
                   11, color=self.pal["sub"]).pack(anchor="w", pady=(2, 0))
        pend = int(u.get("pending_friend_requests", 0)) + int(u.get("pending_duel_invites", 0))
        grid = tk.Frame(self.body, bg=self.pal["bg"])
        grid.pack(fill="both", expand=True, padx=20, pady=6)
        entries = [("▶  Oyna", self.screen_levels, "#0ea5e9"),
                   ("🏆  Sıralama Tablosu (İlk 100)", self.screen_board, "#16a085"),
                   ("🛍  Mağaza", self.screen_shop, "#8e44ad"),
                   ("👥  Arkadaşlar & Kapışma" + ("  (%d)" % pend if pend else ""), self.screen_friends, "#d35400"),
                   ("👤  Hesabım", self.screen_profile, "#2980b9"),
                   ("◐  Koyu / Açık Görünüm", self.toggle_theme, "#546e7a"),
                   ("Çıkış Yap", self.logout, "#7f8c8d")]
        for text, cmd, color in entries:
            self.button(grid, text, cmd, color, size=13).pack(fill="x", pady=5)

    def toggle_theme(self):
        self.prefs.set(dark_mode=not (self.prefs.get("dark_mode") is not False))
        self.screen_menu()

    def logout(self):
        def done(_=None):
            self.prefs.set(token="")
            self.client.token = ""
            self.user = None
            self.G = None
            self.items = {}
            self.screen_login()
        self.call(self.client.logout, done, done, keep=True)

    # ------------------------------------------------------------ hesabım
    def screen_profile(self):
        self.clear()
        self._on_menu = False
        self.topbar("👤 Hesabım", self.screen_menu)
        c = self.card()
        c.pack(fill="x", padx=20, pady=6)
        u = self.user
        rows = [("Kullanıcı", u["username"]), ("Ünvan", u["title"]), ("Sıralama", "#%s / %s" % (u["rank"], u["total_players"])),
                ("Toplam puan", u["total_score"]), ("En yüksek oyun", u["best_score"]), ("Altın", u["gold"]),
                ("Kapışma", "%s G · %s M · %s B" % (u["wins"], u["losses"], u["draws"]))]
        for k, v in rows:
            r = tk.Frame(c, bg=c.cget("bg"))
            r.pack(fill="x", pady=2)
            self.label(r, k, 12, color=self.pal["sub"]).pack(side="left")
            self.label(r, str(v), 12, True).pack(side="right")
        d = self.card()
        d.pack(fill="x", padx=20, pady=14)
        self.label(d, "Hesabı sil (geri alınamaz)", 13, True, "#ef4444").pack(anchor="w")
        self.e_del = self.entry(d, show="•")
        self.e_del.pack(fill="x", pady=6, ipady=5)
        self.button(d, "Hesabımı Sil", self.delete_account, "#c0392b").pack(anchor="w")

    def delete_account(self):
        pw = self.e_del.get()
        if not pw:
            self.notice("Hesabı sil", "Önce şifreni yaz.")
            return

        def go():
            def ok(_):
                self.prefs.set(token="")
                self.user = None
                self.screen_login("Hesabın silindi.")
            self.call(lambda: self.client.delete_account(pw), ok, lambda e: self.notice("Hata", str(e)), keep=True)
        self.confirm("Hesabı sil", "Hesabın ve tüm verilerin kalıcı olarak silinecek. Emin misin?", go, "Sil")

    # ------------------------------------------------------------ oyun
    def screen_levels(self):
        self.clear()
        self._on_menu = False
        self.topbar("Seviye seç", self.screen_menu)
        f = tk.Frame(self.body, bg=self.pal["bg"])
        f.pack(fill="both", expand=True, padx=40, pady=10)
        for key, name, color, info in LEVELS:
            self.button(f, "%s   —   %s" % (name, info), lambda k=key: self.screen_lives(k), color, size=14).pack(fill="x", pady=8)

    def screen_lives(self, level):
        self.clear()
        self.topbar("%s seviye" % LEVEL_NAME[level], self.screen_levels)
        f = tk.Frame(self.body, bg=self.pal["bg"])
        f.pack(fill="both", expand=True, padx=40, pady=10)
        self.label(f, "Can sistemi açık olsun mu?", 15, True).pack(pady=10)
        self.button(f, "❤  Canlı oyna", lambda: self.start_game(level, True), "#c0392b", size=14).pack(fill="x", pady=8)
        self.button(f, "∞  Sınırsız oyna", lambda: self.start_game(level, False), "#2980b9", size=14).pack(fill="x", pady=8)

    def start_game(self, level, lives):
        if self.busy:
            return
        self.busy = True

        def ok(r):
            self.busy = False
            self.G = dict(id=r["game_id"], level=r["level"], lives_on=r["lives_enabled"], lives=r["lives"],
                          score=r.get("score", 0), word=r["word"])
            self.screen_game()

        def bad(e):
            self.busy = False
            self.notice("Oyun başlatılamadı", str(e))
        self.call(lambda: self.client.game_start(level, lives), ok, bad)

    def screen_game(self):
        self.clear()
        self._on_menu = False
        g = self.G
        bar = tk.Frame(self.body, bg=self.pal["bg"])
        bar.pack(fill="x", padx=18, pady=(14, 4))
        self.button(bar, "← Çık", self.quit_game, "#c0392b", size=11).pack(side="left")
        self.g_info = self.label(bar, "", 12, True)
        self.g_info.pack(side="right")
        c = self.card(pad=28)
        c.pack(fill="both", expand=True, padx=20, pady=8)
        self.g_level = self.label(c, "", 11, True, "#0ea5e9")
        self.g_level.pack()
        self.g_id = self.label(c, "", 10, color=self.pal["sub"])
        self.g_id.pack()
        self.g_word = self.label(c, "", 30, True, wraplength=760, justify="center")
        self.g_word.pack(pady=26, expand=True)
        self.g_flash = self.label(c, "", 12, True)
        self.g_flash.pack(pady=4)
        row = tk.Frame(c, bg=c.cget("bg"))
        row.pack(pady=8)
        self.g_entry = self.entry(row, size=18, width=22)
        self.g_entry.pack(side="left", ipady=6, padx=(0, 10))
        self.g_entry.bind("<Return>", lambda e: self.guess())
        self.button(row, "Gönder", self.guess, "#0ea5e9", size=13).pack(side="left")
        row2 = tk.Frame(c, bg=c.cget("bg"))
        row2.pack(pady=(8, 0))
        self.g_hint = self.button(row2, "İpucu (−25)", self.hint, "#f39c12", size=11)
        self.g_hint.pack(side="left", padx=6)
        self.button(row2, "Cevabı Göster (−50)", self.reveal, "#7f8c8d", size=11).pack(side="left", padx=6)
        self.render_game()
        self.g_entry.focus_set()

    def render_game(self):
        g = self.G
        w = g["word"]
        self.g_level.configure(text=LEVEL_NAME.get(g["level"], g["level"]).upper())
        self.g_id.configure(text="No: #%s   ·   Kalan kelime: %s" % (w["id"], w.get("remaining", "")))
        self.g_word.configure(text="  ➔  ".join(w["shown"]) + "  ➔  ?")
        life = ("❤ Can: %s" % g["lives"]) if g["lives_on"] else "∞ Sınırsız"
        self.g_info.configure(text="%s   ·   ⭐ %s" % (life, g["score"]))
        self.g_hint.configure(bg="#f39c12" if w.get("can_hint") else "#6b7280")

    def flash(self, text, good):
        self.g_flash.configure(text=text, fg="#10b981" if good else "#ef4444")

    def apply(self, r):
        g = self.G
        if "score" in r:
            g["score"] = r["score"]
        if r.get("lives") is not None:
            g["lives"] = r["lives"]
        if r.get("word"):
            g["word"] = r["word"]

    def guess(self):
        if self.busy or not self.G:
            return
        text = self.g_entry.get().strip()
        if not text:
            return
        self.busy = True
        gid = self.G["id"]

        def ok(r):
            self.busy = False
            if not self.G:
                return
            res = r.get("result")
            if res == "empty":
                return
            self.apply(r)
            if res == "correct":
                self.g_entry.delete(0, "end")
                if r.get("finished"):
                    self.show_summary(r.get("summary"))
                    return
                self.flash("Doğru! +100" + (" · +%s altın" % r["gold"] if r.get("gold") else ""), True)
                self.render_game()
            elif res == "wrong":
                self.flash("Yanlış!" + (" −%s puan" % r["penalty"] if r.get("penalty") else ""), False)
                self.render_game()
                self.g_entry.select_range(0, "end")
            elif res == "gameover":
                self.notice("Canların bitti", "Doğru cevap: %s" % r.get("answer", ""), lambda: self.show_summary(r.get("summary")))

        def bad(e):
            self.busy = False
            if e.code == "too_fast":
                self.flash("Biraz yavaş! Önce kelimeyi oku 🙂", False)
            else:
                self.notice("Hata", str(e))
        self.call(lambda: self.client.game_guess(gid, text), ok, bad)

    def hint(self):
        if self.busy or not self.G or not self.G["word"].get("can_hint"):
            return
        self.busy = True
        gid = self.G["id"]

        def ok(r):
            self.busy = False
            if self.G:
                self.apply(r)
                self.render_game()
                self.flash("İpucu alındı −25 puan", False)

        def bad(e):
            self.busy = False
            self.notice("İpucu", str(e))
        self.call(lambda: self.client.game_hint(gid), ok, bad)

    def reveal(self):
        if not self.G:
            return

        def go():
            if self.busy or not self.G:
                return
            self.busy = True
            gid = self.G["id"]

            def ok(r):
                self.busy = False
                if not self.G:
                    return
                self.apply(r)
                if r.get("finished"):
                    self.notice("Cevap", "Doğru cevap: %s" % r.get("answer", ""), lambda: self.show_summary(r.get("summary")))
                else:
                    self.notice("Cevap", "Doğru cevap: %s" % r.get("answer", ""))
                    self.render_game()

            def bad(e):
                self.busy = False
                self.notice("Hata", str(e))
            self.call(lambda: self.client.game_reveal(gid), ok, bad)
        self.confirm("Cevabı göster", "Cevap gösterilir, −50 puan ve (can açıksa) −1 can. Emin misin?", go)

    def quit_game(self):
        def go():
            if self.busy or not self.G:
                return
            self.busy = True
            gid = self.G["id"]

            def ok(s):
                self.busy = False
                self.show_summary(s)

            def bad(e):
                self.busy = False
                self.notice("Hata", str(e))
            self.call(lambda: self.client.game_finish(gid), ok, bad)
        self.confirm("Oyundan çık", "Oyun şimdi bitirilir ve puanın hesabına eklenir. Çıkılsın mı?", go, "Çık")

    def show_summary(self, s):
        self.G = None
        s = s or {}
        self.refresh_me()
        self.clear()
        self._on_menu = False
        c = self.center(520)
        self.label(c, "🏁 Oyun Bitti", 22, True).pack()
        reasons = {"finished": "Tüm kelimeleri bitirdin!", "gameover": "Canların bitti.", "quit": "Oyundan çıktın.",
                   "idle": "Oyun uzun süre hareketsiz kaldığı için bitirildi."}
        self.label(c, reasons.get(s.get("reason"), ""), 12, color=self.pal["sub"]).pack(pady=(2, 12))
        grid = tk.Frame(c, bg=c.cget("bg"))
        grid.pack()
        cells = [("Puan", s.get("score", 0)), ("Doğru", s.get("correct", 0)), ("Yanlış", s.get("wrong", 0)),
                 ("Altın", "+%s" % s.get("gold", 0)), ("Toplama eklenen", "+%s" % s.get("gain", 0)), ("Toplam puan", s.get("total", 0))]
        for i, (k, v) in enumerate(cells):
            cell = tk.Frame(grid, bg=self.pal["field"], padx=14, pady=8)
            cell.grid(row=i // 2, column=i % 2, padx=5, pady=5, sticky="nsew")
            self.label(cell, k, 10, color=self.pal["sub"]).pack()
            self.label(cell, str(v), 16, True).pack()
        extra = []
        if s.get("record"):
            extra.append("🎉 Yeni en yüksek puanın!")
        if s.get("rank_up"):
            extra.append("⬆ Yeni ünvan: %s" % s["rank_up"])
        if s.get("capped"):
            extra.append("Günlük puan sınırına ulaştın.")
        if s.get("note"):
            extra.append(s["note"])
        if extra:
            self.label(c, "   ".join(extra), 12, True, "#10b981", wraplength=460).pack(pady=10)
        row = tk.Frame(c, bg=c.cget("bg"))
        row.pack(pady=(12, 0))
        self.button(row, "Tekrar Oyna", self.screen_levels, "#0ea5e9").pack(side="left", padx=6)
        self.button(row, "Ana Menü", lambda: self.refresh_me(self.screen_menu), "#546e7a").pack(side="left", padx=6)

    # ------------------------------------------------------------ sıralama tablosu
    def screen_board(self):
        self.clear()
        self._on_menu = False
        self.topbar("🏆 Sıralama Tablosu (İlk 100)", self.screen_menu)
        holder = tk.Frame(self.body, bg=self.pal["bg"])
        holder.pack(fill="both", expand=True, padx=18, pady=6)
        inner = self.scroll(holder)
        msg = self.label(inner, "Yükleniyor…", 12, color=self.pal["sub"])
        msg.pack(pady=20)

        def ok(rows):
            msg.destroy()
            for i, r in enumerate(rows, 1):
                me = self.user and r["username"] == self.user["username"]
                row = tk.Frame(inner, bg=self.pal["card"] if not me else mix(self.pal["card"], "#f1c40f", 0.25), padx=12, pady=7)
                row.pack(fill="x", pady=2)
                self.label(row, "%d." % i, 12, True, width=4, anchor="w").pack(side="left")
                self.label(row, r["username"], 12, True, anchor="w").pack(side="left")
                self.label(row, "Toplam: %s   ·   En iyi: %s   ·   Galibiyet: %s" % (r["total_score"], r["best_score"], r["wins"]),
                           11, color=self.pal["sub"]).pack(side="right")
            if not rows:
                self.label(inner, "Henüz kimse yok. İlk sen ol!", 12).pack(pady=20)
        self.call(self.client.leaderboard, ok, lambda e: msg.configure(text=str(e), fg="#ef4444"))

    # ------------------------------------------------------------ mağaza
    def screen_shop(self):
        self.clear()
        self._on_menu = False
        bar = self.topbar("🛍 Mağaza", self.screen_menu)
        self.shop_gold = self.label(bar, "", 13, True, "#f1c40f")
        self.shop_gold.pack(side="right")
        holder = tk.Frame(self.body, bg=self.pal["bg"])
        holder.pack(fill="both", expand=True, padx=18, pady=6)
        self.shop_inner = self.scroll(holder)
        self.shop_msg = self.label(self.shop_inner, "Yükleniyor…", 12, color=self.pal["sub"])
        self.shop_msg.pack(pady=14)
        self.call(self.client.shop, self._shop_draw, lambda e: self.shop_msg.configure(text=str(e), fg="#ef4444"))

    def _shop_draw(self, s):
        self.shop = s
        self.items = api.item_index(s)
        self.shop_gold.configure(text="🪙 %s" % s["gold"])
        for w in self.shop_inner.winfo_children():
            w.destroy()
        self.shop_msg = self.label(self.shop_inner, "", 11, True, "#10b981")
        self.shop_msg.pack(anchor="w", pady=(0, 4))
        for cat in s["categories"]:
            self.label(self.shop_inner, cat["title"], 15, True).pack(anchor="w", pady=(12, 4))
            for it in cat["items"]:
                row = tk.Frame(self.shop_inner, bg=self.pal["card"], padx=12, pady=8,
                               highlightthickness=2 if it["active"] else 0, highlightbackground="#10b981")
                row.pack(fill="x", pady=2)
                tint = it.get("tint")
                dot = tk.Canvas(row, width=22, height=22, bg=row.cget("bg"), highlightthickness=0)
                dot.create_oval(3, 3, 20, 20, fill="#e056fd" if tint == "rainbow" else (tint or row.cget("bg")),
                                outline=self.pal["sub"])
                dot.pack(side="left", padx=(0, 10))
                txt = tk.Frame(row, bg=row.cget("bg"))
                txt.pack(side="left", fill="x", expand=True)
                self.label(txt, it["name"], 12, True, anchor="w").pack(anchor="w")
                self.label(txt, it.get("desc", ""), 10, color=self.pal["sub"], anchor="w").pack(anchor="w")
                if it["active"]:
                    self.label(row, "✓ Kullanımda", 11, True, "#10b981").pack(side="right")
                elif it["owned"]:
                    self.button(row, "Kullan", lambda i=it["id"]: self.shop_act(self.client.shop_equip, i), "#2980b9", size=10).pack(side="right")
                else:
                    self.button(row, "%s 🪙 Al" % it["price"], lambda i=it["id"]: self.shop_act(self.client.shop_buy, i), "#d35400", size=10).pack(side="right")

    def shop_act(self, fn, item_id):
        if self.busy:
            return
        self.busy = True

        def ok(r):
            self.busy = False
            if r.get("user"):
                self.user = r["user"]
            self.call(self.client.shop, lambda s: (self._shop_draw(s), self.shop_msg.configure(text=r.get("message", "Tamam."))),
                      lambda e: None)

        def bad(e):
            self.busy = False
            self.shop_msg.configure(text=str(e), fg="#ef4444")
        self.call(lambda: fn(item_id), ok, bad)

    # ------------------------------------------------------------ arkadaşlar & kapışma
    def screen_friends(self):
        self.clear()
        self._on_menu = False
        self.topbar("👥 Arkadaşlar & Kapışma", self.screen_menu)
        top = tk.Frame(self.body, bg=self.pal["bg"])
        top.pack(fill="x", padx=20)
        self.fr_entry = self.entry(top, width=22)
        self.fr_entry.pack(side="left", ipady=5)
        self.fr_entry.bind("<Return>", lambda e: self.fr_add())
        self.button(top, "Arkadaş Ekle", self.fr_add, "#0ea5e9", size=11).pack(side="left", padx=8)
        self.label(top, "Kapışma seviyesi:", 11, color=self.pal["sub"]).pack(side="left", padx=(14, 4))
        self.fr_level = tk.StringVar(value="kolay")
        tk.OptionMenu(top, self.fr_level, "kolay", "orta", "zor").pack(side="left")
        self.fr_msg = self.label(self.body, "", 11, True, "#10b981")
        self.fr_msg.pack(anchor="w", padx=22, pady=4)
        holder = tk.Frame(self.body, bg=self.pal["bg"])
        holder.pack(fill="both", expand=True, padx=18, pady=4)
        self.fr_inner = self.scroll(holder)
        self.fr_load()

    def fr_say(self, text, good=True):
        try:
            self.fr_msg.configure(text=text, fg="#10b981" if good else "#ef4444")
        except tk.TclError:
            pass

    def fr_add(self):
        name = self.fr_entry.get().strip()
        if not name:
            return

        def ok(r):
            self.fr_entry.delete(0, "end")
            self.fr_say(r.get("message", "Tamam."))
            self.fr_load()
        self.call(lambda: self.client.friend_request(name), ok, lambda e: self.fr_say(str(e), False))

    def fr_act(self, fn, name):
        self.call(lambda: fn(name), lambda r: (self.fr_say(r.get("message", "Tamam.")), self.fr_load()),
                  lambda e: self.fr_say(str(e), False))

    def fr_load(self):
        def ok(res):
            f, d = res
            self.fr_draw(f, d)
            self.job(4000, self.fr_load)
        self.call(lambda: (self.client.friends(), self.client.duels()), ok,
                  lambda e: (self.fr_say(str(e), False), self.job(6000, self.fr_load)))

    def fr_draw(self, f, d):
        for w in self.fr_inner.winfo_children():
            w.destroy()

        def head(t):
            self.label(self.fr_inner, t, 14, True).pack(anchor="w", pady=(12, 4))

        def row(text, sub, buttons, tint=None):
            r = tk.Frame(self.fr_inner, bg=tint or self.pal["card"], padx=12, pady=8)
            r.pack(fill="x", pady=2)
            t = tk.Frame(r, bg=r.cget("bg"))
            t.pack(side="left")
            self.label(t, text, 12, True, anchor="w").pack(anchor="w")
            if sub:
                self.label(t, sub, 10, color=self.pal["sub"], anchor="w").pack(anchor="w")
            for text_, color, cmd in reversed(buttons):
                self.button(r, text_, cmd, color, size=10).pack(side="right", padx=3)
        if d.get("active"):
            head("⚔ Devam eden kapışma")
            row("Kapışmaya dön", "", [("Dön", "#8e44ad", lambda i=d["active"]: self.screen_duel(i))])
        if d.get("incoming"):
            head("⚔ Kapışma davetleri")
            for i in d["incoming"]:
                row(i["from"], LEVEL_NAME.get(i["level"], i["level"]), [
                    ("Kabul", "#27ae60", lambda x=i["id"]: self.duel_accept(x)),
                    ("Reddet", "#7f8c8d", lambda x=i["id"]: self.duel_decline(x))], mix(self.pal["card"], "#f1c40f", 0.2))
        if f.get("incoming"):
            head("📩 Arkadaşlık istekleri")
            for e in f["incoming"]:
                row(e["username"], "%s · %s puan" % (e.get("title", ""), e["total_score"]), [
                    ("Kabul", "#27ae60", lambda n=e["username"]: self.fr_act(self.client.friend_accept, n)),
                    ("Reddet", "#7f8c8d", lambda n=e["username"]: self.fr_act(self.client.friend_decline, n))])
        head("👥 Arkadaşlarım (%d)" % len(f.get("friends", [])))
        for e in f.get("friends", []):
            row(("🟢 " if e.get("online") else "⚪ ") + e["username"], "%s · %s puan" % (e.get("title", ""), e["total_score"]), [
                ("⚔ Kapışma", "#8e44ad", lambda n=e["username"]: self.duel_invite(n)),
                ("Sil", "#c0392b", lambda n=e["username"]: self.confirm("Arkadaşı sil", "%s arkadaşlıktan çıkarılsın mı?" % n,
                                                                       lambda: self.fr_act(self.client.friend_remove, n)))])
        if not f.get("friends"):
            self.label(self.fr_inner, "Henüz arkadaşın yok. Yukarıdan kullanıcı adı ekle.", 11, color=self.pal["sub"]).pack(anchor="w")
        if f.get("outgoing"):
            head("⏳ Gönderilen istekler")
            for e in f["outgoing"]:
                self.label(self.fr_inner, e["username"], 11, color=self.pal["sub"]).pack(anchor="w")
        if d.get("history"):
            head("📜 Son kapışmalar")
            names = {"win": "Galibiyet", "lose": "Yenilgi", "draw": "Beraberlik"}
            for h in d["history"][:8]:
                self.label(self.fr_inner, "%s · %s-%s · %s" % (h["opponent"], h["my_score"], h["opp_score"], names.get(h["result"], h["result"])),
                           11, anchor="w").pack(anchor="w")

    def duel_invite(self, name):
        lvl = self.fr_level.get()
        self.call(lambda: self.client.duel_invite(name, lvl), lambda r: self.screen_duel(r["duel_id"]),
                  lambda e: self.fr_say(str(e), False))

    def duel_accept(self, did):
        self.call(lambda: self.client.duel_accept(did), lambda r: self.screen_duel(r["duel_id"]),
                  lambda e: (self.fr_say(str(e), False), self.fr_load()))

    def duel_decline(self, did):
        self.call(lambda: self.client.duel_decline(did), lambda r: self.fr_load(), lambda e: self.fr_say(str(e), False))

    # ------------------------------------------------------------ canlı kapışma
    def screen_duel(self, did):
        self.clear()
        self._on_menu = False
        self.duel_id = did
        self.duel_view = None
        bar = tk.Frame(self.body, bg=self.pal["bg"])
        bar.pack(fill="x", padx=18, pady=(14, 4))
        self.button(bar, "← Ayrıl", self.duel_leave, "#c0392b", size=11).pack(side="left")
        self.d_head = self.label(bar, "Kapışma", 14, True)
        self.d_head.pack(side="left", padx=14)
        self.d_timer = self.label(bar, "", 14, True)
        self.d_timer.pack(side="right")
        c = self.card(pad=26)
        c.pack(fill="both", expand=True, padx=20, pady=8)
        self.d_info = self.label(c, "Bağlanılıyor…", 12, color=self.pal["sub"])
        self.d_info.pack()
        self.d_word = self.label(c, "…", 30, True, wraplength=760, justify="center")
        self.d_word.pack(pady=30, expand=True)
        self.d_bar = tk.Canvas(c, height=10, bg=self.pal["field"], highlightthickness=0)
        self.d_bar.pack(fill="x", pady=6)
        self.d_row = tk.Frame(c, bg=c.cget("bg"))
        self.d_entry = self.entry(self.d_row, size=18, width=22)
        self.d_entry.pack(side="left", ipady=6, padx=(0, 10))
        self.d_entry.bind("<Return>", lambda e: self.duel_guess())
        self.button(self.d_row, "Gönder", self.duel_guess, "#0ea5e9", size=13).pack(side="left")
        self.duel_poll()
        self.duel_tick()

    def duel_poll(self):
        did = self.duel_id
        if did is None:
            return

        def ok(v):
            self.duel_view = v
            self.duel_at = time.time()
            self.duel_render()
            if v.get("phase") in ("finished", "declined", "expired", "cancelled"):
                if v.get("phase") == "finished":
                    self.refresh_me()
                return
            self.job(800, self.duel_poll)

        def bad(e):
            if e.code == "no_duel":
                self.notice("Kapışma", "Kapışma bulunamadı.", self.screen_menu)
            else:
                self.job(1500, self.duel_poll)
        self.call(lambda: self.client.duel_state(did), ok, bad)

    def duel_left(self, key):
        v = self.duel_view or {}
        return max(0.0, float(v.get(key, 0) or 0) - (time.time() - self.duel_at))

    def duel_tick(self):
        v = self.duel_view
        if v:
            ph = v.get("phase")
            try:
                if ph == "round":
                    left = self.duel_left("time_left")
                    self.d_timer.configure(text="%.1f" % left)
                    w = self.d_bar.winfo_width()
                    self.d_bar.delete("all")
                    self.d_bar.create_rectangle(0, 0, w * min(1.0, left / ROUND_SECONDS), 10, fill="#0ea5e9", width=0)
                elif ph == "between":
                    self.d_timer.configure(text="%.1f" % self.duel_left("next_in"))
                elif ph == "countdown":
                    self.d_word.configure(text=str(int(self.duel_left("starts_in")) + 1))
            except tk.TclError:
                return
        self.job(100, self.duel_tick)

    def duel_render(self):
        v = self.duel_view
        ph = v.get("phase")
        self.d_head.configure(text="%s %s – %s %s" % (v["me"], v["my_score"], v["opp_score"], v["opponent"]))
        sub = "%s · Tur %s/%s" % (LEVEL_NAME.get(v["level"], v["level"]), min(v.get("round", 0), v["total"]), v["total"])
        self.d_row.pack_forget()
        if ph == "pending":
            self.d_info.configure(text=("%s davetini bekliyor…" % v["opponent"]) if v.get("invited_by_me") else "Davet bekleniyor…")
            self.d_word.configure(text="⏳")
        elif ph == "countdown":
            self.d_info.configure(text="Başlıyor…")
        elif ph == "round":
            lock = v.get("locked_for", 0)
            self.d_info.configure(text=sub + ("  ·  Kilitli: %.1f sn" % lock if lock > 0 else ""))
            self.d_word.configure(text="  ➔  ".join(v["word"]["shown"]) + "  ➔  ?")
            self.d_row.pack(pady=8)
            if self.focus_get() is not self.d_entry:
                self.d_entry.focus_set()
        elif ph == "between":
            last = v.get("last") or {}
            who = {"me": "✅ Sen bildin: ", "opp": "❌ Rakip bildi: "}.get(last.get("winner"), "⌛ Kimse bilemedi: ")
            self.d_info.configure(text=sub)
            self.d_word.configure(text=who + str(last.get("answer", "")))
        elif ph == "finished":
            names = {"win": "🏆 Kazandın!", "lose": "Kaybettin", "draw": "🤝 Berabere"}
            self.d_info.configure(text="%s – %s%s" % (v["my_score"], v["opp_score"], ("   ·   +%s altın" % v["gold"]) if v.get("gold") else ""))
            self.d_word.configure(text=names.get(v.get("result"), "Kapışma bitti"))
            self.d_timer.configure(text="")
        else:
            names = {"declined": "Davet reddedildi.", "expired": "Davet süresi doldu.", "cancelled": "Kapışma iptal edildi."}
            self.d_info.configure(text="")
            self.d_word.configure(text=names.get(ph, "Kapışma bitti."))

    def duel_guess(self):
        text = self.d_entry.get().strip()
        did = self.duel_id
        if not text or did is None:
            return
        self.d_entry.delete(0, "end")

        def ok(r):
            if r.get("result") == "wrong":
                self.d_info.configure(text="❌ Yanlış, kısa süre kilitlisin")
        self.call(lambda: self.client.duel_guess(did, text), ok, lambda e: self.d_info.configure(text=str(e)))

    def duel_leave(self):
        v = self.duel_view or {}
        done = (not v) or v.get("phase") in ("finished", "declined", "expired", "cancelled")
        did = self.duel_id

        def out():
            self.duel_id = None
            self.refresh_me(self.screen_friends)
        if done:
            out()
            return

        def go():
            self.call(lambda: self.client.duel_cancel(did), lambda r: out(), lambda e: out(), keep=True)
        self.confirm("Kapışmadan ayrıl", "Davet iptal edilsin mi?" if v.get("phase") == "pending" else "Ayrılırsan yenik sayılırsın. Emin misin?", go, "Ayrıl")


def main():
    from tkinter import messagebox
    hata_kaydi.kur(lambda m: messagebox.showerror("Etimokart - Hata", m))
    app = App()

    def _tk_hata(tip, deger, tb):         # düğme/olay içindeki hatalar da kaydedilir ve gösterilir
        import traceback
        metin = "".join(traceback.format_exception(tip, deger, tb))
        hata_kaydi.yaz("Arayüz hatası", metin)
        messagebox.showerror("Etimokart - Hata", "Bir hata oluştu:\n%s\n\nAyrıntı şuraya yazıldı:\n%s" % (hata_kaydi.son_satir(metin), hata_kaydi.DOSYA))
    app.report_callback_exception = _tk_hata
    app.mainloop()


if __name__ == "__main__":
    main()
