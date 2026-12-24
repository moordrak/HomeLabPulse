import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import postavke as pst
import web as w
from web import Sucelje, sazetak

Z = {"X-Pulse": "1"}


class Test(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mapa = Path(tmp.name)

        async def bot(r):
            if r.path == "/api/v3/system/status":
                return web.json_response({}, status=200 if r.headers["X-Api-Key"] == "a" * 32 else 401)
            if r.path == "/rss":
                return web.Response(text="<rss><item><title>A</title><link>https://a.hr</link></item></rss>")
            return web.json_response({"stanje": "x"} if r.path == "/stanje" else ["sonarr/1"])
        lazni = web.Application()
        lazni.router.add_route("*", "/{x:.*}", bot)
        self.lazni = TestServer(lazni)
        await self.lazni.start_server()
        self.addAsyncCleanup(self.lazni.close)
        self.url = str(self.lazni.make_url("")).rstrip("/")
        p = pst.ucitaj("postavke.toml")
        p["kanal_id"] = "100000000000000001"
        p["novosti"]["kalendar"]["sonarr"] = self.url
        self.p = pst.provjeri(p)
        (self.mapa / "postavke.json").write_text(json.dumps(self.p), encoding="utf-8")
        (self.mapa / "lozinka.json").write_text(json.dumps({"sol": "00" * 16, "sazetak": sazetak("dobra lozinka", "00" * 16)}))
        self.k = await self.klijent()

    async def klijent(self, **k):
        c = TestClient(TestServer(Sucelje(self.mapa, self.url, siguran=False, **k).aplikacija()))
        await c.start_server()
        self.addAsyncCleanup(c.close)
        return c

    async def post(self, put, t=None, **k):
        async with self.k.post("/api/" + put, json=t or {}, headers=k.get("headers", Z)) as r:
            return r.status, await r.json()

    async def udi(self):
        self.assertEqual((await self.post("prijava", {"lozinka": "dobra lozinka"}))[0], 200)

    def u_mapi(self):
        return {x.name for x in self.mapa.iterdir()}

    async def test_bez_prijave_nista(self):
        for put in ("stanje", "postavke", "pozadine", "pozadina/sonarr/1"):
            self.assertEqual((await self.k.get("/api/" + put)).status, 401, put)
        for put in ("postavke", "vrati", "pokreni", "proba", "provjeri", "kljuc", "dvokorak/potvrdi"):
            self.assertEqual((await self.post(put))[0], 401, put)
        self.assertEqual((await self.k.get("/")).status, 200)
        self.assertEqual((await self.k.get("/../web.py")).status, 404)

    async def test_prijava_odjava_i_ogranicenje(self):
        await self.udi()
        r = await self.k.get("/api/stanje")
        self.assertEqual((r.status, r.headers["Cache-Control"]), (200, "no-store"))
        await self.post("odjava")
        self.assertEqual((await self.k.get("/api/stanje")).status, 401)
        kodovi = [(await self.post("prijava", {"lozinka": "kriva"}))[0] for _ in range(9)]
        self.assertEqual(kodovi, [401] * 8 + [429])
        self.assertEqual((await self.post("prijava", {"lozinka": "dobra lozinka"}))[0], 429)

    def test_kod_po_normi(self):
        tajna = base64.b32encode(b"12345678901234567890").decode()  # primjeri iz RFC 6238
        self.assertEqual([w.kod_za(tajna, t // 30) for t in (59, 1111111109, 20000000000)], ["287082", "081804", "353130"])

    async def test_dva_koraka(self):
        sat = mock.patch("web.time.time", return_value=2_000_000_000.0)
        sada = sat.start()
        self.addCleanup(sat.stop)
        self.assertEqual((await self.post("dvokorak", {}))[0], 401)
        await self.udi()
        self.assertEqual((await self.post("dvokorak", {"korisnik": "ivana", "lozinka": "kriva"}))[0], 400)
        self.assertEqual((await self.post("dvokorak", {"korisnik": "a b", "lozinka": "dobra lozinka"}))[0], 400)
        s, o = await self.post("dvokorak", {"korisnik": "ivana", "lozinka": "dobra lozinka"})
        self.assertEqual((s, o["slika"][:14]), (200, "data:image/svg"))
        kod = lambda pomak=0: w.kod_za(o["tajna"], int(sada.return_value // 30) + pomak)
        self.assertEqual((await self.post("dvokorak/potvrdi", {"kod": "abc"}))[0], 400)
        self.assertNotIn("totp", (self.mapa / "lozinka.json").read_text())  # bez potvrde se ništa ne mijenja
        self.assertEqual((await self.post("dvokorak/potvrdi", {"kod": kod()}))[0], 200)
        self.assertEqual((await self.k.get("/api/stanje")).status, 200)
        await self.post("odjava")
        dobro = {"korisnik": "Ivana ", "lozinka": "dobra lozinka"}
        self.assertEqual((await self.post("prijava", {**dobro, "kod": kod()}))[0], 401)  # već iskorišten
        sada.return_value += 60
        for lose in ({"kod": ""}, {"kod": kod(-5)}, {"kod": kod(), "korisnik": "netko"}, {"kod": kod(), "lozinka": "x"}):
            self.assertEqual((await self.post("prijava", {**dobro, **lose}))[0], 401)
        self.assertEqual((await self.post("prijava", {**dobro, "kod": kod()[:3] + " " + kod()[3:]}))[0], 200)
        self.assertEqual((await self.post("dvokorak", {"korisnik": "ivana", "lozinka": "dobra lozinka"}))[0], 400)  # treba i stari kod

    async def test_zapamceni_uredaj(self):
        sat = mock.patch("web.time.time", return_value=2_000_000_000.0)
        sada = sat.start()
        self.addCleanup(sat.stop)
        tajna = base64.b32encode(b"1" * 20).decode()
        z = {**json.loads((self.mapa / "lozinka.json").read_text()), "korisnik": "ivana", "totp": tajna}
        (self.mapa / "lozinka.json").write_text(json.dumps(z))
        bez = {"korisnik": "ivana", "lozinka": "dobra lozinka"}

        async def udi(**jos):
            async with self.k.post("/api/prijava", json={**bez, **jos}, headers=Z) as r:
                return r.status, {k: v.value for k, v in r.cookies.items()}
        kod = lambda: w.kod_za(tajna, int(sada.return_value // 30))
        self.assertNotIn(w.UREDAJ, (await udi(kod=kod()))[1])  # bez kvačice se ne pamti
        sada.return_value += 60
        self.assertNotIn(w.UREDAJ, (await udi(kod="000000", zapamti=True))[1])
        s, k = await udi(kod=kod(), zapamti=True)
        self.assertEqual((s, w.UREDAJ in k), (200, True))
        await self.post("odjava")
        self.k = await self.klijent()  # novo pokretanje: uređaj se i dalje pamti
        do, potpis = k[w.UREDAJ].split(".")

        async def proba(kolacic, **jos):
            self.k.session.cookie_jar.clear()
            self.k.session.cookie_jar.update_cookies({w.UREDAJ: kolacic})
            return (await udi(**jos))[0]
        self.assertEqual(await proba(k[w.UREDAJ], lozinka="kriva"), 401)
        for lose in (f"{int(do) + 9}.{potpis}", f"{do}.{'0' * 64}", "x.y", ""):
            self.assertEqual(await proba(lose), 401, lose)
        self.assertEqual(await proba(k[w.UREDAJ]), 200)
        self.assertEqual((await self.post("dvokorak", bez))[0], 400)  # za novi mobitel kod ipak treba
        sada.return_value = int(do) - 5
        self.assertEqual(await proba(k[w.UREDAJ]), 200)
        sada.return_value = int(do) + 1
        self.assertEqual((await self.k.get("/api/stanje")).status, 401)  # ni prijava ne traje dulje
        self.assertEqual(await proba(k[w.UREDAJ]), 401)
        sada.return_value = int(do) - 5
        (self.mapa / "lozinka.json").write_text(json.dumps({**z, "totp": base64.b32encode(b"2" * 20).decode()}))
        self.assertEqual(await proba(k[w.UREDAJ]), 401)  # novi mobitel zaboravlja uređaje

    async def test_tudja_stranica_i_adresa(self):
        await self.udi()
        self.assertEqual((await self.post("pokreni", headers={}))[0], 403)
        k = await self.klijent(dopusteni={"192.0.2.31"})
        self.assertEqual((await k.get("/")).status, 403)

    async def test_spremi_i_vrati(self):
        await self.udi()
        await self.post("postavke", self.p)
        self.assertNotIn("zahtjev", self.u_mapi())  # bez promjene nema ponovnog pokretanja
        novo = json.loads(json.dumps(self.p))
        novo["novosti"]["kalendar"]["izostavi"] = ["House Hunters"]
        self.assertEqual((await self.post("postavke", novo))[0], 200)
        self.assertIn("zahtjev", self.u_mapi())
        self.assertEqual((await (await self.k.get("/api/postavke")).json())["postavke"], novo)
        novo["interval_s"] = 1
        s, o = await self.post("postavke", novo)
        self.assertEqual((s, "Osvježavanje" in o["greska"]), (400, True))
        self.assertEqual((await self.post("vrati"))[0], 200)
        self.assertEqual(json.loads((self.mapa / "postavke.json").read_text(encoding="utf-8")), self.p)
        self.assertEqual((await self.post("vrati"))[0], 400)

    async def test_kljuc(self):
        await self.udi()
        for t in ({"ime": "PATH", "vrijednost": "a" * 32}, {"ime": "NEMA_JELLYFIN_KEY", "vrijednost": "a" * 32}, {"ime": ["x"], "vrijednost": "a" * 32}, {"ime": "SONARR_API_KEY", "vrijednost": "a" * 32 + "\nX=1"},
                  {"ime": "SONARR_API_KEY", "vrijednost": "b" * 32}):
            self.assertEqual((await self.post("kljuc", t))[0], 400)
        self.assertNotIn("kljuc.novi", self.u_mapi())
        self.assertEqual((await self.post("kljuc", {"ime": "SONARR_API_KEY", "vrijednost": "a" * 32}))[0], 200)
        self.assertEqual((self.mapa / "kljuc.novi").read_text(), "SONARR_API_KEY=" + "a" * 32 + "\n")
        if os.name == "posix":
            self.assertEqual((self.mapa / "kljuc.novi").stat().st_mode & 0o777, 0o600)

    async def test_provjeri_adresu(self):
        await self.udi()
        self.assertEqual((await self.post("provjeri", {"vrsta": "rss", "adresa": self.url + "/rss"}))[1], {"naslovi": ["A"]})
        self.assertEqual((await self.post("provjeri", {"vrsta": "rss", "adresa": self.url + "/x"}))[0], 400)
        self.assertEqual((await self.post("provjeri", {"vrsta": "usluga", "adresa": self.url + "/x"}))[0], 200)
        self.assertEqual((await self.post("provjeri", {"vrsta": "usluga", "adresa": "file:///etc/passwd"}))[0], 400)

    async def test_ponuda_je_ispravna(self):
        for g in json.loads(Path("izvori.json").read_text(encoding="utf-8")).values():
            for ime, a in g.items():
                pst._adresa(a, ime)


if __name__ == "__main__":
    unittest.main()
