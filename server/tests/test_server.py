import json, os, sys, tempfile, threading, time, unittest, urllib.request, urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["ETIMOKART_QUIET"] = "1"
import etimokart_server as S  # noqa: E402

ORIG_LIMITS = {k: v for k, v in S.ROUTES.items()}


def call(base, method, path, body=None, token=None):
    req = urllib.request.Request(base + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


COUNTER = [0]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        S.DB_PATH = os.path.join(cls.tmp, "t.db")
        S.reset_db_connection()
        cls.srv = S.make_server("127.0.0.1", 0)
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        S.MIN_FIRST_GUESS = 0.0
        S.MIN_GUESS_GAP = 0.0
        for k, (fn, auth, lim) in ORIG_LIMITS.items():
            S.ROUTES[k] = (fn, auth, None)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        S.reset_db_connection()

    def reg(self, name=None, pw="secret123"):
        COUNTER[0] += 1
        name = name or "Oyuncu%d" % COUNTER[0]
        st, r = call(self.base, "POST", "/api/register", {"username": name, "password": pw})
        self.assertEqual(st, 200, r)
        return name, r["token"]

    def answer(self, level, word_id):
        return S.WORDS[level][word_id - 1][-1]


class TestAuth(Base):
    def test_register_login_me(self):
        name, tok = self.reg()
        st, r = call(self.base, "POST", "/api/login", {"username": name.lower(), "password": "secret123"})
        self.assertEqual(st, 200)
        st, r = call(self.base, "GET", "/api/me", token=r["token"])
        self.assertEqual(r["user"]["username"], name)
        self.assertEqual(r["user"]["gold"], 50)

    def test_duplicate_and_validation(self):
        name, _ = self.reg()
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": name.upper(), "password": "secret123"})[0], 409)
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": "a", "password": "secret123"})[0], 400)
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": "<script>", "password": "secret123"})[0], 400)
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": "Gecerli", "password": "123"})[0], 400)
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": 5, "password": "x"})[0], 400)

    def test_wrong_password_and_lockout(self):
        name, _ = self.reg()
        for _ in range(4):
            self.assertEqual(call(self.base, "POST", "/api/login", {"username": name, "password": "yanlis1"})[0], 401)
        self.assertEqual(call(self.base, "POST", "/api/login", {"username": name, "password": "yanlis1"})[0], 401)
        st, r = call(self.base, "POST", "/api/login", {"username": name, "password": "secret123"})
        self.assertEqual(st, 429)
        S.FAILS.clear()

    def test_no_token_and_bad_token(self):
        self.assertEqual(call(self.base, "GET", "/api/me")[0], 401)
        self.assertEqual(call(self.base, "GET", "/api/me", token="abc")[0], 401)

    def test_password_not_stored_plain(self):
        name, _ = self.reg(pw="benzersizSifre9")
        row = S.db().execute("SELECT pw_hash FROM users WHERE username_lc=?", (S.tr_lower(name),)).fetchone()
        self.assertNotIn("benzersizSifre9", row[0])
        self.assertTrue(row[0].startswith("scrypt$"))
        tok_rows = S.db().execute("SELECT token_hash FROM sessions").fetchall()
        self.assertTrue(all(len(r[0]) == 64 for r in tok_rows))

    def test_body_limit(self):
        st, _ = call(self.base, "POST", "/api/login", {"username": "x" * 10000, "password": "y"})
        self.assertIn(st, (413,))

    def test_logout(self):
        _, tok = self.reg()
        call(self.base, "POST", "/api/logout", {}, tok)
        self.assertEqual(call(self.base, "GET", "/api/me", token=tok)[0], 401)

    def test_delete_account(self):
        name, tok = self.reg()
        self.assertEqual(call(self.base, "POST", "/api/delete_account", {"password": "yanlis99"}, tok)[0], 403)
        self.assertEqual(call(self.base, "POST", "/api/delete_account", {"password": "secret123"}, tok)[0], 200)
        self.assertEqual(call(self.base, "GET", "/api/me", token=tok)[0], 401)
        self.assertIsNone(S.user_by_name(name))

    def test_rate_limit_register(self):
        S.ROUTES[("POST", "/api/register")] = ORIG_LIMITS[("POST", "/api/register")]
        S.LIMITER.clear()
        try:
            codes = [call(self.base, "POST", "/api/register", {"username": "RL%d" % i, "password": "secret123"})[0] for i in range(45)]
            self.assertIn(429, codes)
        finally:
            fn, auth, _ = ORIG_LIMITS[("POST", "/api/register")]
            S.ROUTES[("POST", "/api/register")] = (fn, auth, None)
            S.LIMITER.clear()


class TestGame(Base):
    def start(self, tok, level="orta", lives=True):
        st, r = call(self.base, "POST", "/api/game/start", {"level": level, "lives": lives}, tok)
        self.assertEqual(st, 200, r)
        return r

    def test_score_cannot_be_posted(self):
        name, tok = self.reg()
        for path in ("/api/submit_score", "/api/score", "/api/rpc/submit_score"):
            self.assertEqual(call(self.base, "POST", path, {"score": 999999}, tok)[0], 404)
        st, r = call(self.base, "GET", "/api/me", token=tok)
        self.assertEqual(r["user"]["total_score"], 0)

    def test_correct_wrong_scoring(self):
        _, tok = self.reg()
        g = self.start(tok, "orta")
        self.assertEqual(g["lives"], 5)
        self.assertEqual(len(g["word"]["shown"]), 1)
        st, r = call(self.base, "POST", "/api/game/guess", {"game_id": g["game_id"], "guess": "kesinlikleyanlis"}, tok)
        self.assertEqual((r["result"], r["score"], r["lives"]), ("wrong", -5, 4))
        st, r = call(self.base, "POST", "/api/game/guess",
                     {"game_id": g["game_id"], "guess": self.answer("orta", g["word"]["id"])}, tok)
        self.assertEqual((r["result"], r["score"], r["gold"]), ("correct", 95, 10))
        self.assertEqual(call(self.base, "GET", "/api/me", token=tok)[1]["user"]["gold"], 60)
        st, r = call(self.base, "POST", "/api/game/finish", {"game_id": g["game_id"]}, tok)
        self.assertEqual(r["summary"]["score"], 95)
        me = call(self.base, "GET", "/api/me", token=tok)[1]["user"]
        self.assertEqual((me["total_score"], me["best_score"]), (95, 95))
        # ikinci finish puan eklemez
        call(self.base, "POST", "/api/game/finish", {"game_id": g["game_id"]}, tok)
        self.assertEqual(call(self.base, "GET", "/api/me", token=tok)[1]["user"]["total_score"], 95)
        # bitmiş oyuna tahmin
        self.assertEqual(call(self.base, "POST", "/api/game/guess", {"game_id": g["game_id"], "guess": "x"}, tok)[0], 409)

    def test_other_users_game(self):
        _, t1 = self.reg()
        _, t2 = self.reg()
        g = self.start(t1)
        self.assertEqual(call(self.base, "POST", "/api/game/guess", {"game_id": g["game_id"], "guess": "x"}, t2)[0], 404)

    def test_hint_reveal_and_gameover(self):
        _, tok = self.reg()
        g = self.start(tok, "zor")
        self.assertEqual(g["lives"], 3)
        gid = g["game_id"]
        if g["word"]["can_hint"]:
            st, r = call(self.base, "POST", "/api/game/hint", {"game_id": gid}, tok)
            self.assertEqual(r["score"], -25)
            self.assertEqual(call(self.base, "POST", "/api/game/hint", {"game_id": gid}, tok)[0], 409)
        st, r = call(self.base, "POST", "/api/game/reveal", {"game_id": gid}, tok)
        self.assertEqual(r["lives"], 2)
        self.assertTrue(r["answer"])
        for _ in range(2):
            st, r = call(self.base, "POST", "/api/game/guess", {"game_id": gid, "guess": "zzz"}, tok)
        self.assertEqual(r["result"], "gameover")
        self.assertTrue(r["finished"])
        me = call(self.base, "GET", "/api/me", token=tok)[1]["user"]
        self.assertEqual(me["total_score"], 0)      # negatif puan eklenmez

    def test_too_fast(self):
        _, tok = self.reg()
        g = self.start(tok)
        S.MIN_FIRST_GUESS = 5.0
        try:
            self.assertEqual(call(self.base, "POST", "/api/game/guess", {"game_id": g["game_id"], "guess": "x"}, tok)[0], 429)
        finally:
            S.MIN_FIRST_GUESS = 0.0

    def test_bad_inputs(self):
        _, tok = self.reg()
        self.assertEqual(call(self.base, "POST", "/api/game/start", {"level": "cok"}, tok)[0], 400)
        g = self.start(tok)
        self.assertEqual(call(self.base, "POST", "/api/game/guess", {"game_id": g["game_id"], "guess": 5}, tok)[0], 400)
        self.assertEqual(call(self.base, "POST", "/api/game/guess", {"game_id": "../../x'--", "guess": "a"}, tok)[0], 404)

    def test_play_all_words(self):
        _, tok = self.reg()
        g = self.start(tok, "zor", lives=False)
        gid, word, n = g["game_id"], g["word"], 0
        while True:
            st, r = call(self.base, "POST", "/api/game/guess", {"game_id": gid, "guess": self.answer("zor", word["id"])}, tok)
            n += 1
            if r["finished"]:
                break
            word = r["word"]
        self.assertEqual(n, len(S.WORDS["zor"]))
        self.assertEqual(r["summary"]["score"], 100 * n)

    def test_sql_injection_username(self):
        st, _ = call(self.base, "POST", "/api/login", {"username": "' OR 1=1 --", "password": "x"})
        self.assertEqual(st, 401)

    def test_leaderboard_public_fields(self):
        S._LB_CACHE["t"] = 0
        st, rows = call(self.base, "GET", "/api/leaderboard")
        self.assertEqual(st, 200)
        for r in rows:
            self.assertEqual(set(r), {"username", "total_score", "best_score", "wins"})


class TestShop(Base):
    def test_buy_equip(self):
        _, tok = self.reg()
        shop = call(self.base, "GET", "/api/shop", token=tok)[1]
        self.assertEqual(shop["gold"], 50)
        items = [it for c in shop["categories"] for it in c["items"] if not it["owned"]]
        cheap = min(items, key=lambda i: i["price"])
        pricey = max(items, key=lambda i: i["price"])
        self.assertEqual(call(self.base, "POST", "/api/shop/buy", {"item_id": pricey["id"]}, tok)[0], 402)
        self.assertEqual(call(self.base, "POST", "/api/shop/equip", {"item_id": pricey["id"]}, tok)[0], 403)
        self.assertEqual(call(self.base, "POST", "/api/shop/buy", {"item_id": "yok"}, tok)[0], 404)
        if cheap["price"] <= 50:
            self.assertEqual(call(self.base, "POST", "/api/shop/buy", {"item_id": cheap["id"]}, tok)[0], 200)
            self.assertEqual(call(self.base, "POST", "/api/shop/buy", {"item_id": cheap["id"]}, tok)[0], 409)
            me = call(self.base, "GET", "/api/me", token=tok)[1]["user"]
            self.assertEqual(me["gold"], 50 - cheap["price"])


class TestSocial(Base):
    def befriend(self):
        n1, t1 = self.reg()
        n2, t2 = self.reg()
        self.assertEqual(call(self.base, "POST", "/api/friends/request", {"username": n2}, t1)[0], 200)
        fr = call(self.base, "GET", "/api/friends", token=t2)[1]
        self.assertEqual([e["username"] for e in fr["incoming"]], [n1])
        self.assertEqual(call(self.base, "POST", "/api/friends/accept", {"username": n1}, t2)[0], 200)
        return n1, t1, n2, t2

    def test_friends(self):
        n1, t1, n2, t2 = self.befriend()
        self.assertEqual([e["username"] for e in call(self.base, "GET", "/api/friends", token=t1)[1]["friends"]], [n2])
        self.assertEqual(call(self.base, "POST", "/api/friends/request", {"username": n1}, t1)[0], 400)
        self.assertEqual(call(self.base, "POST", "/api/friends/request", {"username": "yokboyle"}, t1)[0], 404)
        self.assertEqual(call(self.base, "POST", "/api/friends/request", {"username": n2}, t1)[0], 409)
        call(self.base, "POST", "/api/friends/remove", {"username": n2}, t1)
        self.assertEqual(call(self.base, "GET", "/api/friends", token=t2)[1]["friends"], [])

    def test_cross_request_auto_accept_and_decline(self):
        n1, t1 = self.reg()
        n2, t2 = self.reg()
        call(self.base, "POST", "/api/friends/request", {"username": n2}, t1)
        st, r = call(self.base, "POST", "/api/friends/request", {"username": n1}, t2)
        self.assertEqual(r["status"], "accepted")
        n3, t3 = self.reg()
        call(self.base, "POST", "/api/friends/request", {"username": n3}, t1)
        self.assertEqual(call(self.base, "POST", "/api/friends/decline", {"username": n1}, t3)[0], 200)
        self.assertEqual(call(self.base, "POST", "/api/friends/accept", {"username": n1}, t3)[0], 404)
        # kendi isteğini kabul edemez
        n4, t4 = self.reg()
        call(self.base, "POST", "/api/friends/request", {"username": n4}, t1)
        self.assertEqual(call(self.base, "POST", "/api/friends/accept", {"username": n4}, t1)[0], 404)

    def test_duel_requires_friends(self):
        n1, t1 = self.reg()
        n2, t2 = self.reg()
        self.assertEqual(call(self.base, "POST", "/api/duel/invite", {"username": n2, "level": "kolay"}, t1)[0], 403)


class TestDuel(TestSocial):
    def setUp(self):
        self.old = (S.ROUND_SECONDS, S.BETWEEN_SECONDS, S.COUNTDOWN_SECONDS, S.FORFEIT_SECONDS, S.DUEL_ROUNDS, S.WRONG_LOCK_SECONDS)
        S.ROUND_SECONDS, S.BETWEEN_SECONDS, S.COUNTDOWN_SECONDS = 1.0, 0.2, 0.2
        S.DUEL_ROUNDS = 3
        S.WRONG_LOCK_SECONDS = 0.3

    def tearDown(self):
        (S.ROUND_SECONDS, S.BETWEEN_SECONDS, S.COUNTDOWN_SECONDS, S.FORFEIT_SECONDS, S.DUEL_ROUNDS, S.WRONG_LOCK_SECONDS) = self.old

    def state(self, tok, did):
        return call(self.base, "GET", "/api/duel/state?duel_id=%d" % did, token=tok)[1]

    def wait_phase(self, tok, did, phase, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            s = self.state(tok, did)
            if s["phase"] == phase:
                return s
            time.sleep(0.05)
        self.fail("faz gelmedi: %s (son: %s)" % (phase, s))

    def test_full_duel(self):
        n1, t1, n2, t2 = self.befriend()
        st, r = call(self.base, "POST", "/api/duel/invite", {"username": n2, "level": "kolay"}, t1)
        self.assertEqual(st, 200, r)
        did = r["duel_id"]
        inc = call(self.base, "GET", "/api/duels", token=t2)[1]["incoming"]
        self.assertEqual(inc[0]["id"], did)
        # davetli olmayan kabul edemez
        self.assertEqual(call(self.base, "POST", "/api/duel/accept", {"duel_id": did}, t1)[0], 409)
        self.assertEqual(call(self.base, "POST", "/api/duel/accept", {"duel_id": did}, t2)[0], 200)
        # üçüncü kişi duelloyu göremez
        _, t3 = self.reg()
        self.assertEqual(call(self.base, "GET", "/api/duel/state?duel_id=%d" % did, token=t3)[0], 404)
        for rnd in range(3):
            s = self.wait_phase(t1, did, "round")
            self.assertEqual(s["round"], rnd + 1)
            self.assertNotIn("answer", json.dumps(s["word"]))
            ans = self.answer("kolay", s["word"]["id"])
            st, r = call(self.base, "POST", "/api/duel/guess", {"duel_id": did, "guess": "yanlis"}, t2)
            self.assertEqual(r["result"], "wrong")
            self.assertEqual(call(self.base, "POST", "/api/duel/guess", {"duel_id": did, "guess": ans}, t2)[1]["result"], "locked")
            st, r = call(self.base, "POST", "/api/duel/guess", {"duel_id": did, "guess": ans}, t1)
            self.assertEqual(r["result"], "correct")
            # geç gelen cevap sayılmaz
            self.assertEqual(call(self.base, "POST", "/api/duel/guess", {"duel_id": did, "guess": ans}, t2)[1]["result"], "late")
            if rnd < 2:
                self.wait_phase(t2, did, "between")
        s = self.wait_phase(t1, did, "finished")
        self.assertEqual((s["my_score"], s["opp_score"], s["result"]), (3, 0, "win"))
        s2 = self.state(t2, did)
        self.assertEqual(s2["result"], "lose")
        self.assertEqual(call(self.base, "GET", "/api/me", token=t1)[1]["user"]["wins"], 1)
        self.assertEqual(call(self.base, "GET", "/api/me", token=t2)[1]["user"]["losses"], 1)
        self.assertEqual(call(self.base, "GET", "/api/me", token=t1)[1]["user"]["gold"], 50 + S.DUEL_GOLD["win"])
        # tekrar işlenmez
        self.state(t1, did)
        self.assertEqual(call(self.base, "GET", "/api/me", token=t1)[1]["user"]["wins"], 1)

    def test_timeout_draw_and_decline(self):
        n1, t1, n2, t2 = self.befriend()
        did = call(self.base, "POST", "/api/duel/invite", {"username": n2, "level": "orta"}, t1)[1]["duel_id"]
        call(self.base, "POST", "/api/duel/accept", {"duel_id": did}, t2)
        end = time.time() + 8
        while time.time() < end:
            s = self.state(t1, did)
            self.state(t2, did)
            if s["phase"] == "finished":
                break
            time.sleep(0.1)
        self.assertEqual(s["phase"], "finished")
        self.assertEqual(s["result"], "draw")
        # reddetme
        did2 = call(self.base, "POST", "/api/duel/invite", {"username": n2, "level": "orta"}, t1)[1]["duel_id"]
        self.assertEqual(call(self.base, "POST", "/api/duel/decline", {"duel_id": did2}, t2)[0], 200)
        self.assertEqual(self.state(t1, did2)["phase"], "declined")

    def test_forfeit(self):
        S.FORFEIT_SECONDS = 0.8
        n1, t1, n2, t2 = self.befriend()
        did = call(self.base, "POST", "/api/duel/invite", {"username": n2, "level": "orta"}, t1)[1]["duel_id"]
        call(self.base, "POST", "/api/duel/accept", {"duel_id": did}, t2)
        end = time.time() + 5
        while time.time() < end:
            s = self.state(t1, did)       # sadece t1 yoklar; t2 kaybolur
            if s["phase"] == "finished":
                break
            time.sleep(0.1)
        self.assertEqual(s["phase"], "finished")
        self.assertEqual(s["result"], "win")
        self.assertEqual(s["gold"], 0)                      # erken çekilmede altın yok
        me1 = call(self.base, "GET", "/api/me", token=t1)[1]["user"]
        me2 = call(self.base, "GET", "/api/me", token=t2)[1]["user"]
        self.assertEqual((me1["wins"], me1["gold"]), (0, 50))   # galibiyet/altın kasılamaz
        self.assertEqual(me2["losses"], 1)                      # çekilen yenilgi alır

    def test_leave_active_duel(self):
        n1, t1, n2, t2 = self.befriend()
        did = call(self.base, "POST", "/api/duel/invite", {"username": n2, "level": "orta"}, t1)[1]["duel_id"]
        call(self.base, "POST", "/api/duel/accept", {"duel_id": did}, t2)
        self.assertEqual(call(self.base, "POST", "/api/duel/cancel", {"duel_id": did}, t2)[0], 200)
        self.assertEqual(self.state(t1, did)["result"], "win")
        self.assertEqual(self.state(t2, did)["result"], "lose")
        self.assertEqual(call(self.base, "GET", "/api/me", token=t1)[1]["user"]["wins"], 0)


class TestHardening(Base):
    def raw(self, data, read=True):
        import socket
        sk = socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=5)
        sk.sendall(data)
        out = b""
        try:
            while True:
                chunk = sk.recv(4096)
                if not chunk:
                    break
                out += chunk
                if b"\r\n\r\n" in out and read:
                    break
        except OSError:
            pass
        sk.close()
        return out

    def test_username_rules(self):
        st, r = call(self.base, "POST", "/api/register", {"username": "Ali   Veli", "password": "secret123"})
        self.assertEqual(st, 200)
        self.assertEqual(r["user"]["username"], "Ali Veli")
        st, r2 = call(self.base, "POST", "/api/login", {"username": "  ali veli ", "password": "secret123"})
        self.assertEqual(st, 200)
        st, _ = call(self.base, "POST", "/api/login", {"username": "ALİ    VELİ", "password": "secret123"})
        self.assertEqual(st, 200)                                  # Türkçe büyük/küçük harf + fazla boşluk
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": "\u0410li", "password": "secret123"})[0], 400)   # Kiril A
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": "Ali\u200b", "password": "secret123"})[0], 400)  # sıfır genişlik
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": "Şule Çağlar", "password": "secret123"})[0], 200)

    def test_session_cap(self):
        name, _ = self.reg()
        for _ in range(S.MAX_SESSIONS_PER_USER + 3):
            self.assertEqual(call(self.base, "POST", "/api/login", {"username": name, "password": "secret123"})[0], 200)
        n = S.db().execute("SELECT COUNT(*) FROM sessions s JOIN users u ON u.id=s.user_id WHERE u.username_lc=?",
                           (S.tr_lower(name),)).fetchone()[0]
        self.assertLessEqual(n, S.MAX_SESSIONS_PER_USER)

    def test_daily_cap(self):
        _, tok = self.reg()
        old = S.DAILY_SCORE_CAP
        S.DAILY_SCORE_CAP = 150
        try:
            st, g = call(self.base, "POST", "/api/game/start", {"level": "kolay", "lives": False}, tok)
            gid, word = g["game_id"], g["word"]
            for _ in range(2):
                st, r = call(self.base, "POST", "/api/game/guess", {"game_id": gid, "guess": S.WORDS["kolay"][word["id"] - 1][-1]}, tok)
                word = r["word"]
            st, r = call(self.base, "POST", "/api/game/finish", {"game_id": gid}, tok)
            self.assertEqual((r["summary"]["score"], r["summary"]["gain"], r["summary"]["capped"]), (200, 150, True))
            self.assertEqual(call(self.base, "GET", "/api/me", token=tok)[1]["user"]["total_score"], 150)
            # ikinci oyun: hak kalmadı
            st, g = call(self.base, "POST", "/api/game/start", {"level": "kolay", "lives": False}, tok)
            call(self.base, "POST", "/api/game/guess", {"game_id": g["game_id"], "guess": S.WORDS["kolay"][g["word"]["id"] - 1][-1]}, tok)
            st, r = call(self.base, "POST", "/api/game/finish", {"game_id": g["game_id"]}, tok)
            self.assertEqual(r["summary"]["gain"], 0)
            self.assertEqual(call(self.base, "GET", "/api/me", token=tok)[1]["user"]["total_score"], 150)
        finally:
            S.DAILY_SCORE_CAP = old

    def test_idle_game_is_credited(self):
        _, tok = self.reg()
        st, g = call(self.base, "POST", "/api/game/start", {"level": "orta"}, tok)
        call(self.base, "POST", "/api/game/guess", {"game_id": g["game_id"], "guess": S.WORDS["orta"][g["word"]["id"] - 1][-1]}, tok)
        old = S.GAME_IDLE_SECONDS
        S.GAME_IDLE_SECONDS = -1
        try:
            S.cleanup_once()
        finally:
            S.GAME_IDLE_SECONDS = old
        self.assertEqual(call(self.base, "GET", "/api/me", token=tok)[1]["user"]["total_score"], 100)

    def test_chunked_rejected(self):
        out = self.raw(b"POST /api/login HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
        self.assertIn(b" 411 ", out.split(b"\r\n")[0] + b" ")

    def test_unread_body_does_not_break_keepalive(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=5)
        conn.request("POST", "/api/yok", body=b'{"a": 1}', headers={"Content-Type": "application/json"})
        r = conn.getresponse(); r.read()
        self.assertEqual(r.status, 404)
        conn.request("GET", "/api/health")
        r = conn.getresponse(); r.read()
        self.assertEqual(r.status, 200)
        conn.close()

    def test_client_ip_headers(self):
        S.TRUST_PROXY = True
        try:
            S.FAILS.clear()
            hdr = lambda extra: {"Content-Type": "application/json", **extra}
            def fail(extra):
                req = urllib.request.Request(self.base + "/api/login", method="POST",
                                             data=json.dumps({"username": "yokkullanici", "password": "x"}).encode(), headers=hdr(extra))
                try:
                    urllib.request.urlopen(req, timeout=5)
                except urllib.error.HTTPError as e:
                    e.read()
            fail({"CF-Connecting-IP": "9.9.9.9", "X-Forwarded-For": "6.6.6.6, 7.7.7.7"})
            fail({"X-Forwarded-For": "6.6.6.6, 7.7.7.7"})
            ips = {k[0] for k in S.FAILS if isinstance(k, tuple)}
            self.assertIn("9.9.9.9", ips)        # Cloudflare başlığı önde
            self.assertIn("7.7.7.7", ips)        # yedek: sağdaki değer (sahtelenemez)
            self.assertNotIn("6.6.6.6", ips)
        finally:
            S.TRUST_PROXY = False
            S.FAILS.clear()

    def test_invalid_duel_ids(self):
        _, tok = self.reg()
        for bad in (0, -1, 2 ** 70, "1", 1.5, True, None):
            st, _ = call(self.base, "POST", "/api/duel/accept", {"duel_id": bad}, tok)
            self.assertEqual(st, 400, bad)
        self.assertEqual(call(self.base, "GET", "/api/duel/state?duel_id=99999999999999999999999", token=tok)[0], 400)



class TestEmailName(Base):
    def test_email_username(self):
        name, tok = self.reg("etimokart@gmail.com")
        st, r = call(self.base, "POST", "/api/login", {"username": "Etimokart@gmail.com", "password": "secret123"})
        self.assertEqual((st, r["user"]["username"]), (200, "etimokart@gmail.com"))
        self.assertEqual(call(self.base, "POST", "/api/register", {"username": "a<b>c", "password": "secret123"})[0], 400)


class TestAdmin(Base):
    def admin_token(self):
        st, r = call(self.base, "POST", "/api/admin/login", {"password": S.ADMIN_PASSWORD})
        self.assertEqual(st, 200, r)
        return r["token"]

    def test_admin_login_and_forbidden(self):
        usr, utok = self.reg()
        # şifresiz / normal oyuncu belirteciyle yönetici uçları kapalı
        self.assertEqual(call(self.base, "GET", "/api/admin/stats")[0], 401)
        self.assertEqual(call(self.base, "GET", "/api/admin/stats", token=utok)[0], 403)
        self.assertEqual(call(self.base, "GET", "/api/admin/logs", token=utok)[0], 403)
        st, r = call(self.base, "POST", "/api/admin/login", {"password": "yanlis-sifre"})
        self.assertEqual((st, r["code"]), (403, "bad_credentials"))
        self.assertEqual(S.ADMIN_PASSWORD, "Etimokart-Admin-2026")
        atok = self.admin_token()
        self.assertEqual(call(self.base, "GET", "/api/admin/stats", token=atok)[0], 200)
        self.assertEqual(call(self.base, "POST", "/api/admin/logout", token=atok)[0], 200)
        self.assertEqual(call(self.base, "GET", "/api/admin/stats", token=atok)[0], 401)

    def test_admin_flow(self):
        atok = self.admin_token()
        usr, utok = self.reg()
        st, r = call(self.base, "GET", "/api/admin/stats", token=atok)
        self.assertEqual(st, 200); self.assertGreaterEqual(r["users"], 1)
        st, r = call(self.base, "GET", "/api/admin/users?q=" + usr.lower(), token=atok)
        self.assertEqual(st, 200); self.assertEqual(r["users"][0]["username"], usr)
        # altın ver / al (sıfırın altına inmez)
        st, r = call(self.base, "POST", "/api/admin/gold", {"username": usr, "amount": 100}, token=atok)
        self.assertEqual((st, r["gold"]), (200, 150))
        st, r = call(self.base, "POST", "/api/admin/gold", {"username": usr, "amount": -9999}, token=atok)
        self.assertEqual(r["gold"], 0)
        self.assertEqual(call(self.base, "POST", "/api/admin/gold", {"username": usr, "amount": "x"}, token=atok)[0], 400)
        # puan ekle / kır / kesin değer
        st, r = call(self.base, "POST", "/api/admin/score", {"username": usr, "amount": 700}, token=atok)
        self.assertEqual((st, r["total_score"]), (200, 700))
        st, r = call(self.base, "POST", "/api/admin/score", {"username": usr, "amount": -250}, token=atok)
        self.assertEqual(r["total_score"], 450)
        st, r = call(self.base, "POST", "/api/admin/score", {"username": usr, "amount": -9999}, token=atok)
        self.assertEqual(r["total_score"], 0)
        st, r = call(self.base, "POST", "/api/admin/score", {"username": usr, "set": 1234}, token=atok)
        self.assertEqual(r["total_score"], 1234)
        self.assertEqual(call(self.base, "POST", "/api/admin/score", {"username": usr}, token=atok)[0], 400)
        self.assertEqual(call(self.base, "POST", "/api/admin/score", {"username": usr, "amount": 1, "set": 1}, token=atok)[0], 400)
        self.assertEqual(call(self.base, "GET", "/api/me", token=utok)[1]["user"]["total_score"], 1234)
        # eşya ver / al
        st, r = call(self.base, "GET", "/api/admin/user?username=" + usr, token=atok)
        self.assertEqual(st, 200); self.assertIn("avatar", r["catalog"])
        st, r = call(self.base, "POST", "/api/admin/item", {"username": usr, "item_id": "av_pulse", "action": "give"}, token=atok)
        self.assertEqual(st, 200); self.assertIn("av_pulse", r["owned"]["avatar"])
        self.assertEqual(call(self.base, "POST", "/api/admin/item", {"username": usr, "item_id": "av_pulse", "action": "give"}, token=atok)[0], 409)
        self.assertEqual(call(self.base, "POST", "/api/shop/equip", {"item_id": "av_pulse"}, utok)[0], 200)
        st, r = call(self.base, "POST", "/api/admin/item", {"username": usr, "item_id": "av_pulse", "action": "take"}, token=atok)
        self.assertEqual(st, 200); self.assertNotIn("av_pulse", r["owned"]["avatar"]); self.assertEqual(r["active"]["avatar"], "av_free")
        self.assertEqual(call(self.base, "POST", "/api/admin/item", {"username": usr, "item_id": "av_free", "action": "take"}, token=atok)[0], 400)
        self.assertEqual(call(self.base, "POST", "/api/admin/item", {"username": usr, "item_id": "yok_boyle", "action": "give"}, token=atok)[0], 404)
        # ban: oturum kapanır, giriş reddedilir; engel kalkınca girer
        st, _ = call(self.base, "POST", "/api/admin/ban", {"username": usr, "banned": True}, token=atok)
        self.assertEqual(st, 200)
        self.assertEqual(call(self.base, "GET", "/api/me", token=utok)[0], 401)
        st, r = call(self.base, "POST", "/api/login", {"username": usr, "password": "secret123"})
        self.assertEqual((st, r["code"]), (403, "banned"))
        call(self.base, "POST", "/api/admin/ban", {"username": usr, "banned": False}, token=atok)
        self.assertEqual(call(self.base, "POST", "/api/login", {"username": usr, "password": "secret123"})[0], 200)
        # şifre sıfırla
        st, _ = call(self.base, "POST", "/api/admin/reset_password", {"username": usr, "new_password": "yenisifre1"}, token=atok)
        self.assertEqual(st, 200)
        self.assertEqual(call(self.base, "POST", "/api/login", {"username": usr, "password": "yenisifre1"})[0], 200)
        # sil
        self.assertEqual(call(self.base, "POST", "/api/admin/delete_user", {"username": usr}, token=atok)[0], 200)
        self.assertEqual(call(self.base, "POST", "/api/login", {"username": usr, "password": "yenisifre1"})[0], 401)

    def test_admin_logs(self):
        atok = self.admin_token()
        usr, _ = self.reg()
        call(self.base, "POST", "/api/admin/gold", {"username": usr, "amount": 7}, token=atok)
        st, r = call(self.base, "GET", "/api/admin/logs?kind=yonetici&n=50", token=atok)
        self.assertEqual(st, 200)
        self.assertTrue(any("Altın" in l and usr in l for l in r["lines"]), r["lines"][-5:])
        st, r = call(self.base, "GET", "/api/admin/logs?kind=olay&q=" + usr.lower(), token=atok)
        self.assertTrue(any("Yeni kayıt" in l for l in r["lines"]))
        st, r = call(self.base, "GET", "/api/admin/logs?kind=erisim", token=atok)
        self.assertEqual(st, 200); self.assertTrue(r["lines"])
        self.assertEqual(call(self.base, "GET", "/api/admin/logs?kind=sacma", token=atok)[0], 400)


class TestDownloads(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dl = tempfile.mkdtemp()
        S.DOWNLOAD_DIR = cls.dl
        cls.apk = os.urandom(300000)
        cls.aab = os.urandom(5000)
        for n, b in (("Etimokart-1.0-Android.apk", cls.apk), ("Etimokart-1.0-Android.aab", cls.aab), ("notlar.txt", b"x")):
            with open(os.path.join(cls.dl, n), "wb") as f:
                f.write(b)

    def raw(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def test_public_list_hides_aab(self):
        st, r = call(self.base, "GET", "/api/downloads")
        names = [f["name"] for f in r["files"]]
        self.assertEqual(names, ["Etimokart-1.0-Android.apk", "notlar.txt"])      # AAB hariç herkes görür

    def test_apk_download_and_range(self):
        st, body, h = self.raw("/api/download/Etimokart-1.0-Android.apk")
        self.assertEqual((st, body), (200, self.apk))
        self.assertIn("attachment", h["Content-Disposition"])
        st, body, h = self.raw("/api/download/Etimokart-1.0-Android.apk", {"Range": "bytes=100-199"})
        self.assertEqual((st, body), (206, self.apk[100:200]))
        st, body, h = self.raw("/api/download/Etimokart-1.0-Android.apk", {"Range": "bytes=-50"})
        self.assertEqual((st, body), (206, self.apk[-50:]))

    def test_aab_needs_admin(self):
        self.assertEqual(self.raw("/api/download/Etimokart-1.0-Android.aab")[0], 403)
        self.assertEqual(self.raw("/api/download/Etimokart-1.0-Android.aab?t=uydurma")[0], 403)
        _, utok = self.reg()
        self.assertEqual(call(self.base, "POST", "/api/admin/download_ticket", {"name": "Etimokart-1.0-Android.aab"}, token=utok)[0], 403)
        atok = call(self.base, "POST", "/api/admin/login", {"password": S.ADMIN_PASSWORD})[1]["token"]
        st, r = call(self.base, "GET", "/api/admin/downloads", token=atok)
        self.assertEqual(sorted(f["name"] for f in r["files"]), ["Etimokart-1.0-Android.aab", "Etimokart-1.0-Android.apk", "notlar.txt"])
        st, r = call(self.base, "POST", "/api/admin/download_ticket", {"name": "Etimokart-1.0-Android.aab"}, token=atok)
        self.assertEqual(st, 200)
        st, body, _ = self.raw(r["url"])
        self.assertEqual((st, body), (200, self.aab))
        self.assertEqual(self.raw(r["url"])[0], 403)          # bilet tek kullanımlık
        self.assertEqual(call(self.base, "POST", "/api/admin/download_ticket", {"name": "yok.apk"}, token=atok)[0], 404)

    def test_other_files_public(self):
        self.assertEqual(self.raw("/api/download/notlar.txt")[:2], (200, b"x"))

    def test_path_traversal_and_unknown(self):
        for p in ("/api/download/..%2Fetimokart.db", "/api/download/yok.apk", "/api/download/.gizli.apk"):
            self.assertEqual(self.raw(p)[0], 404, p)



class TestHataGunlugu(Base):
    def test_beklenmeyen_hata_dosyaya_yazilir(self):
        import tempfile
        eski = S.ERROR_LOG
        S.ERROR_LOG = os.path.join(tempfile.mkdtemp(), "hata.log")
        try:
            def patla(c): raise RuntimeError("deneme patlaması")
            S.ROUTES[("GET", "/api/patla")] = (patla, False, None)
            st, r = call(self.base, "GET", "/api/patla")
            self.assertEqual((st, r["code"]), (500, "server_error"))
            icerik = open(S.ERROR_LOG, encoding="utf-8").read()
            self.assertIn("RuntimeError: deneme patlaması", icerik)
            self.assertIn("Traceback", icerik)            # satır numaralı tam ayrıntı
        finally:
            S.ROUTES.pop(("GET", "/api/patla"), None)
            S.ERROR_LOG = eski


if __name__ == "__main__":
    unittest.main(verbosity=1)
