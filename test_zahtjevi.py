import json
import re
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import aiohttp
import discord
from aiohttp import web
from aiohttp.test_utils import TestServer

import postavke as pst
import zahtjevi as zh
from zahtjevi import Greska, Gumb, IzborNaslova, IzborRacuna, Potvrda, Zahtjevi, moze_se, slobodne_sezone

ADMIN, ANA = 1001, 1002
SERIJA = {"id": 7, "name": "Fallout", "firstAirDate": "2024-04-10", "posterPath": "/p.jpg", "numberOfSeasons": 3,
          "seasons": [{"seasonNumber": n, "episodeCount": 8} for n in range(4)],
          "mediaInfo": {"status": 4, "seasons": [{"seasonNumber": 1, "status": 5}],
                        "requests": [{"status": 2, "seasons": [{"seasonNumber": 2}]}, {"status": 3, "seasons": [{"seasonNumber": 3}]}]}}


class Kanal:
    def __init__(self, id_):
        self.id, self.poslano, self.uredjeno = id_, [], []

    async def send(self, content=None, **k):
        self.poslano.append((content, k))
        return types.SimpleNamespace(id=500 + len(self.poslano))

    def get_partial_message(self, id_):
        async def edit(**k):
            self.uredjeno.append((id_, k))
        return types.SimpleNamespace(edit=edit)


def klik(tko, kanal="1" * 18):
    i = mock.MagicMock()
    i.user.id, i.user.display_name, i.user.mention, i.guild_id, i.channel_id = tko, f"clan{tko}", f"<@{tko}>", 1, int(kanal)
    i.response.defer = mock.AsyncMock()
    i.response.edit_message = mock.AsyncMock()
    i.response.send_message = mock.AsyncMock()
    i.followup.send = mock.AsyncMock()
    i.edit_original_response = mock.AsyncMock()
    i.response.is_done = lambda: i.response.defer.await_count + i.response.edit_message.await_count > 0
    return i


class Popis(unittest.TestCase):
    def test_sve_naredbe_su_na_kartici_informacije(self):
        citaj = lambda *p: Path(__file__).parent.joinpath(*p).read_text(encoding="utf-8")
        za_sve, za_admina = [set(re.findall(r'naredba\("/(\w+)', d)) for d in citaj("web", "app.js").split("Naredbe za sve članove")[1].split("Naredbe samo za administratora")]
        upisane = set(re.findall(r'stablo\.command\(name="(\w+)"', citaj("zahtjevi.py")))
        self.assertEqual(za_sve, upisane - {"povezi"} | {k for k, (_, svima) in zh.PREGLEDI.items() if svima})
        self.assertEqual(za_admina, {"povezi"} | {k for k, (_, svima) in zh.PREGLEDI.items() if not svima})


class Test(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mapa, self.pozivi, self.zahtjevi, self.greska = Path(tmp.name), [], {}, None
        self.korisnici = [{"id": n, "displayName": f"Racun {n:02}", "permissions": 2 if n == 1 else 32} for n in range(1, 31)]

        async def seerr(r):
            if r.headers.get("X-Api-Key") != "k" * 20:
                return web.json_response({"message": "no"}, status=403)
            za, put = r.headers.get("X-API-User"), r.path.removeprefix("/api/v1/")
            self.pozivi.append((r.method, r.raw_path.removeprefix("/api/v1/"), za))
            if put == "user" and r.method == "POST":
                self.korisnici.append({"id": len(self.korisnici) + 1, "displayName": (t := await r.json())["username"], "permissions": 32 | 128, **t})
                return web.json_response(self.korisnici[-1], status=201)
            if put == "user":
                return web.json_response({"results": self.korisnici})
            if put.endswith("/settings/permissions"):
                self.korisnici[int(put.split("/")[1]) - 1].update(await r.json())
                return web.json_response({})
            if put == "search":
                return web.json_response({"results": [{"id": 5, "mediaType": "movie", "title": "Dune", "releaseDate": "2021-09-15"},
                                                      {"id": 7, "mediaType": "tv", "name": "Fallout"}, {"id": 9, "mediaType": "person"}]})
            if put.startswith("movie/"):
                return web.json_response({"id": 5, "title": "Dune", "releaseDate": "2021-09-15", "overview": "" if r.query["language"] == "hr" else "Sand.", "posterPath": "/d.jpg"})
            if put == "request" and r.method == "POST":
                if self.greska:
                    return web.json_response({"message": self.greska[1]}, status=self.greska[0])
                id_ = len(self.zahtjevi) + 1
                self.zahtjevi[id_] = {"id": id_, "status": 2 if za == "1" else 1, "media": {"status": 2}, "tijelo": await r.json()}
                return web.json_response(self.zahtjevi[id_], status=201)
            if put.startswith("request/"):
                _, id_, *sto = put.split("/")
                if not (z := self.zahtjevi.get(int(id_))):
                    return web.json_response({"message": "Request not found."}, status=404)
                if sto:
                    z["status"] = 2 if sto[0] == "approve" else 3
                return web.json_response(z)
            return web.json_response({}, status=500)
        a = web.Application()
        a.router.add_route("*", "/{x:.*}", seerr)
        s = TestServer(a)
        await s.start_server()
        self.addAsyncCleanup(s.close)
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)
        self.kanal, self.dm = Kanal(1), Kanal(2)
        self.o = {"ukljuceno": True, "seerr": str(s.make_url("")).rstrip("/"), "kanal": "1" * 18, "odobrava": "", "tjedno": 0}
        self.kanal.guild = types.SimpleNamespace(id=1)

        async def osoba(id_):
            self.assertEqual(id_, ADMIN)  # privatno piše samo jednoj osobi
            return types.SimpleNamespace(create_dm=mock.AsyncMock(return_value=self.dm))
        self.klijent = types.SimpleNamespace(fetch_channel=mock.AsyncMock(return_value=self.kanal), fetch_user=osoba,
                                             fetch_guild=mock.AsyncMock(return_value=types.SimpleNamespace(owner_id=ADMIN)))
        self.z = self.novi()

    def novi(self, kljuc="k" * 20):
        return Zahtjevi(self.klijent, self.http, self.o, kljuc, self.mapa / "zahtjevi.json")

    def povezi(self):
        self.z.p["clanovi"] = {str(ADMIN): {"racun": 1, "ime": "a", "seerr": "x"}, str(ANA): {"racun": 4, "ime": "b", "seerr": "y"}}

    async def gumb(self, sto, id_, tko=ADMIN):
        i = klik(tko)
        i.client.zahtjevi = self.z
        await Gumb(sto, id_).callback(i)
        return i.followup.send.await_args and i.followup.send.await_args.args[0]

    async def film(self, tko):
        i = klik(tko)
        await self.z.posalji_zahtjev(i, "movie", {"id": 5, "title": "Dune"}, None)

    def test_sezone(self):
        self.assertEqual(slobodne_sezone(SERIJA), [(3, 8)])  # 1 postoji, 2 je zatražena, 3 je bila odbijena, 0 su specijali
        self.assertTrue(moze_se("tv", SERIJA))
        for s, moze in ((None, True), (1, True), (2, False), (3, False), (5, False), (6, False), (7, True)):
            self.assertEqual(moze_se("movie", {"mediaInfo": {"status": s}}), moze, s)

    async def test_put_od_naredbe_do_zahtjeva(self):
        self.povezi()
        i = klik(ANA)
        await self.z.trazi(i, "movie", "Dune: Part/Two & č?")
        v = i.followup.send.await_args.kwargs["view"]
        self.assertIsInstance(v, IzborNaslova)
        self.assertEqual([o.label for o in v.izbor.options], ["Dune (2021)"])
        self.assertIn("query=Dune%3A%20Part%2FTwo%20%26%20%C4%8D%3F&", self.pozivi[0][1])
        v.izbor._values = ["5"]
        await v.odabrano(i)
        p = i.edit_original_response.await_args.kwargs
        self.assertEqual((p["embed"].description, p["embed"].image.url), ("Sand.", "https://image.tmdb.org/t/p/w500/d.jpg"))
        await p["view"].zatrazi(i)
        self.assertEqual(self.zahtjevi[1]["tijelo"], {"mediaType": "movie", "mediaId": 5})
        self.assertEqual({za for *_, za in self.pozivi}, {"4"})  # nikad u ime administratora
        self.assertIn("čeka odobrenje", i.edit_original_response.await_args.kwargs["content"])
        self.assertEqual(len(self.dm.poslano), 1)

    async def test_sezone_i_gumb(self):
        self.povezi()
        v = Potvrda(self.z, "tv", SERIJA, None)
        self.assertTrue(v.gumb.disabled)
        v.izbor._values = ["sve"]
        i = klik(ANA)
        await v.odabrane(i)
        self.assertFalse(v.gumb.disabled)
        await v.zatrazi(i)
        self.assertEqual(self.zahtjevi[1]["tijelo"], {"mediaType": "tv", "mediaId": 7, "seasons": [3]})
        self.assertEqual(self.z.p["ukupno"], {"movie": 0, "tv": 1})
        self.assertEqual(len(Potvrda(self.z, "tv", {**SERIJA, "seasons": [{"seasonNumber": n, "episodeCount": 1} for n in range(60)]}, None).izbor.options), 25)
        self.assertFalse(hasattr(Potvrda(self.z, "tv", {**SERIJA, "seasons": []}, None), "izbor"))

    async def test_novi_korisnik(self):
        i = klik(ANA)
        await self.z.trazi(i, "movie", "x")  # pogledati smije, ali zahtjev ne ide u Seerr
        await self.film(ANA)
        self.assertEqual(self.zahtjevi, {})
        with self.assertRaisesRegex(Greska, "još čeka"):
            await self.film(ANA)
        _, k = self.dm.poslano[0]
        self.assertEqual([g.item.label for g in k["view"].children], ["Dodaj korisnika", "Već ima Seerr račun", "Odbij"])
        self.assertEqual(await self.gumb("dodaj", ANA, ANA), "To može samo administrator.")
        self.assertEqual((len(self.korisnici), self.kanal.poslano), (30, []))
        self.z = self.novi()
        await self.gumb("dodaj", ANA)
        u = self.korisnici[30]
        self.assertEqual((u["username"], u["email"], u["permissions"]), ("clan1002", "discord-1002", 32))  # bez prava na prolaz bez odobrenja
        self.assertGreater(len(u["password"]), 40)
        self.assertNotIn(u["password"], (self.mapa / "zahtjevi.json").read_text())
        self.assertEqual((self.zahtjevi[1]["status"], self.pozivi[-1]), (1, ("POST", "request", "31")))
        self.assertEqual([g.item.label for g in self.dm.uredjeno[-1][1]["view"].children], ["Odobri", "Odbij"])  # ista poruka
        self.assertEqual(await self.gumb("dodaj", ANA), "O tom korisniku je već odlučeno.")
        await self.gumb("odobri", 1)
        self.assertEqual((self.zahtjevi[1]["status"], len(self.dm.poslano), len(self.dm.uredjeno)), (2, 1, 2))
        self.z.p["clanovi"].clear()
        await self.film(ANA)
        await self.gumb("dodaj", ANA)
        self.assertEqual(len(self.korisnici), 31)  # postojeći se račun koristi ponovno

    async def test_odbijen_korisnik(self):
        await self.film(ANA)
        await self.gumb("otkloni", ANA)
        self.assertEqual((len(self.korisnici), self.kanal.poslano[-1][1]["embed"].description), (30, "Zahtjev je odbijen."))
        with self.assertRaisesRegex(Greska, "sutra"):
            await self.film(ANA)
        self.z.p["mole"][str(ANA)]["odbijen"] = 0
        await self.film(ANA)
        self.greska = (409, "Request for this media already exists.")
        await self.gumb("dodaj", ANA)
        self.assertIn("već zatražen", self.kanal.poslano[-1][1]["embed"].description)
        self.assertEqual(self.z.veza(ANA), 31)

    async def test_povezivanje_postojeceg(self):
        await self.film(ANA)
        a = klik(ADMIN)
        a.client.zahtjevi = self.z
        await Gumb("povezi", ANA).callback(a)
        v = a.followup.send.await_args.kwargs["view"]
        self.assertIsInstance(v, IzborRacuna)
        self.assertEqual([len(s.options) for s in v.children], [25, 5])
        with self.assertRaises(Greska):
            await v.odabrano(klik(ANA), "4")
        await v.odabrano(a, "4")
        self.assertEqual((self.novi().veza(ANA), self.pozivi[-1]), (4, ("POST", "request", "4")))  # ostaje i nakon ponovnog pokretanja
        await self.z.trazi(a, "movie", "x")  # vlasnik prvi put bira svoj račun
        await a.followup.send.await_args.kwargs["view"].odabrano(a, "1")
        self.assertIn("filmovi i serije", a.edit_original_response.await_args.kwargs["content"])

    async def test_privatne_poruke_zabranjene(self):
        self.dm.send = mock.AsyncMock(side_effect=discord.Forbidden(mock.MagicMock(status=403), "x"))
        with self.assertLogs("zahtjevi", "WARNING"), self.assertRaisesRegex(Greska, "administratora"):
            await self.film(ANA)
        self.assertIsNone(self.z.molba(ANA))
        self.povezi()
        with self.assertLogs("zahtjevi", "WARNING"):
            await self.film(ANA)  # u Seerru ipak čeka
        self.assertEqual(self.zahtjevi[1]["status"], 1)

    async def test_krivi_kanal_i_bez_kljuca(self):
        with self.assertRaisesRegex(Greska, "u kanalu <#1"):
            await self.z.trazi(klik(ANA, kanal="3" * 18), "movie", "x")
        self.z = self.novi(None)
        with self.assertRaisesRegex(Greska, "ključ"):
            await self.z.trazi(klik(ANA), "movie", "x")
        await self.z.krug()

    async def test_odobravanje(self):
        self.povezi()
        await self.film(ANA)
        self.assertEqual(await self.gumb("odobri", 1, ANA), "To može samo administrator.")  # sam sebi ne može odobriti
        self.assertEqual(self.zahtjevi[1]["status"], 1)
        self.z = self.novi()
        await self.gumb("odobri", 1)
        self.assertEqual(self.zahtjevi[1]["status"], 2)
        self.assertIn("Odobreno", self.dm.uredjeno[0][1]["embed"].description)
        self.assertEqual((await self.gumb("odbij", 1), self.zahtjevi[1]["status"]), ("O tom zahtjevu je već odlučeno.", 2))
        await self.z.krug()
        self.assertEqual(len(self.kanal.poslano), 1)
        self.zahtjevi[1]["media"]["status"] = 5
        await self.z.krug()
        await self.z.krug()
        tekst, k = self.kanal.poslano[-1]
        self.assertEqual((len(self.kanal.poslano), tekst, k["embed"].description), (2, f"<@{ANA}>", "Stiglo je na server!"))
        self.assertEqual([u.id for u in k["allowed_mentions"].users], [ANA])
        self.assertEqual(self.z.p["zahtjevi"], {})

    async def test_odluka_u_seerru_i_brisanje(self):
        self.povezi()
        for _ in range(2):
            await self.film(ANA)
        self.zahtjevi[1]["status"] = 3
        del self.zahtjevi[2]
        await self.z.krug()
        self.assertEqual(self.z.p["zahtjevi"], {})
        self.assertEqual([k["embed"].description for _, k in self.kanal.poslano], ["Zahtjev je odbijen."])

    async def test_admin_odmah(self):
        self.povezi()
        await self.film(ADMIN)
        self.assertEqual(self.dm.poslano, [])

    async def test_ogranicenja(self):
        self.povezi()
        self.o["tjedno"] = 2
        await self.film(ANA)
        self.greska = (403, "Movie Quota exceeded.")
        with self.assertRaisesRegex(Greska, "Potrošen"):
            await self.film(ANA)
        self.greska = (409, "Request for this media already exists.")
        with self.assertRaisesRegex(Greska, "već zatražen"):
            await self.film(ANA)
        self.greska = None
        await self.film(ANA)  # neuspjeli se ne broje
        with self.assertRaisesRegex(Greska, "najviše"):
            await self.film(ANA)
        for _ in range(3):
            await self.film(ADMIN)
        self.assertEqual((self.z.p["ukupno"], self.novi().p["ukupno"]), ({"movie": 5, "tv": 0},) * 2)  # odbijeni se ne broje
        self.z.spremi()
        self.z = self.novi()
        self.z.p["vremena"][str(ANA)] = [0, 1]
        await self.film(ANA)

    async def test_naredbe_su_ispravne(self):
        k = discord.Client(intents=discord.Intents.none())
        k.add_dynamic_items(Gumb)
        s = Zahtjevi(k, self.http, self.o, "k", self.mapa / "x.json").naredbe()
        self.assertEqual(sorted(c.name for c in s.get_commands()), ["disk", "film", "nedavno", "povezi", "preporuka", "sadagleda", "serija", "skida", "statistika", "status", "vrijeme"])
        self.assertIsNone(s.get_command("nedavno").to_dict(s)["default_member_permissions"])
        for ime in ("nedavno", "preporuka", "statistika"):
            self.assertIsNone(s.get_command(ime).to_dict(s)["default_member_permissions"])
        (polje,) = s.get_command("statistika").to_dict(s)["options"]
        self.assertEqual((polje["name"], polje["required"], [c["name"] for c in polje["choices"]]), ("dana", False, ["7 dana", "30 dana"]))
        for ime in ("disk", "sadagleda", "skida", "status"):
            self.assertTrue(s.get_command(ime).to_dict(s)["default_member_permissions"])
        self.assertEqual(s.get_command("povezi").to_dict(s)["default_member_permissions"], discord.Permissions(manage_guild=True).value)
        self.assertEqual(zh.gumbi(("odobri", 3)).children[0].item.custom_id, "pulse:odobri:3")
        await k.close()

    async def test_vrijeme(self):
        k = discord.Client(intents=discord.Intents.none())
        self.z.klijent = k
        naredba = self.z.naredbe().get_command("vrijeme").callback
        with mock.patch.object(zh.vrijeme, "prognoza", mock.AsyncMock(side_effect=["kartica", None, aiohttp.ClientError()])):
            i = klik(ANA)
            await naredba(i, "Zagreb")
            self.assertEqual(i.followup.send.await_args.kwargs, {"embed": "kartica", "ephemeral": True})
            for tekst in ("Ne nalazim", "nije dostupna"):
                with self.assertRaisesRegex(Greska, tekst):
                    await naredba(klik(ANA), "Nema")
        await k.close()

    async def test_pregledi(self):
        k = discord.Client(intents=discord.Intents.none())
        self.z.klijent, self.z.vlasnik_id = k, ADMIN
        self.z.pregledi = {ime: mock.AsyncMock(return_value=[discord.Embed(title=ime)]) for ime in zh.PREGLEDI}
        s = self.z.naredbe()
        for ime, (_, svima) in zh.PREGLEDI.items():
            if svima:
                await s.get_command(ime).callback(klik(ANA))
            else:
                with self.assertRaises(Greska):
                    await s.get_command(ime).callback(klik(ANA))
                self.z.pregledi[ime].assert_not_awaited()
            i = klik(ADMIN)
            await s.get_command(ime).callback(i)
            self.assertEqual([(p.kwargs["ephemeral"], p.kwargs["embeds"][0].title) for p in i.followup.send.await_args_list], [(True, ime)])
        # izbor stiže do pregleda, a uz njega i je li to vlasnik
        self.z.pregledi["statistika"].reset_mock()
        await s.get_command("statistika").callback(klik(ANA), "30 dana")
        await s.get_command("statistika").callback(klik(ADMIN))
        self.assertEqual([p.args for p in self.z.pregledi["statistika"].await_args_list], [(30, False), (7, True)])
        self.z.pregledi["preporuka"].return_value = ([discord.Embed(title="x")], ["slika"])
        i = klik(ANA)
        await s.get_command("preporuka").callback(i, "Serija")
        self.assertEqual(self.z.pregledi["preporuka"].await_args.args, ("Series", False))
        self.assertEqual(i.followup.send.await_args.kwargs["files"], ["slika"])
        await k.close()

    def test_postavke(self):
        p = pst.ucitaj("postavke.toml")
        p["kanal_id"] = "1" * 18
        self.assertFalse(pst.provjeri(p)["zahtjevi"]["ukljuceno"])
        p["zahtjevi"] = {"ukljuceno": True}
        self.assertRaises(pst.Greska, pst.provjeri, p)
        p["zahtjevi"]["kanal"] = "1" * 18
        p = pst.provjeri(p)
        self.assertEqual(pst.provjeri(json.loads(json.dumps(p))), p)


if __name__ == "__main__":
    unittest.main()
