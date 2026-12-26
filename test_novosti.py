import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
from aiohttp import web

import novosti

SADA = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)


def prije(**k):
    return (SADA - timedelta(**k)).strftime("%Y-%m-%dT%H:%M:%S.1233567Z")


def film(ime, kad, tmdb=None, **k):
    return {"Type": "Movie", "Id": ime, "Name": ime, "ProductionYear": 2026, "DateCreated": kad,
            "ProviderIds": {"Tmdb": tmdb} if tmdb else {}, "Overview": "Opis " + ime, **k}


def epizoda(serija, s, e, kad):
    return {"Type": "Episode", "Id": f"{serija}{s}{e}", "Name": f"Ep {e}", "SeriesName": serija, "SeriesId": serija,
            "ParentIndexNumber": s, "IndexNumber": e, "DateCreated": kad}


def rss(*n):
    return "<rss><channel>" + "".join(
        f"<item><title>Vijest {i} &amp;amp; co</title><link>https://x.hr/{i}</link><guid>{i}</guid>"
        f"<description>&lt;p&gt;Tekst&lt;/p&gt;</description></item>" for i in n) + "</channel></rss>"


class Kanal:
    def __init__(self):
        self.poslano, self.kvar = [], False

    async def send(self, content=None, embeds=None, files=()):
        if self.kvar:
            raise RuntimeError("Discord ne radi")
        self.poslano.append((content, embeds, files))


class Test(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stavke = [film("Stari", prije(days=90), "1"), epizoda("Stick", 2, 8, prije(days=7))]
        self.rss, self.slike = rss(2, 1), True

        async def items(r):
            if r.headers.get("Authorization") != 'MediaBrowser Token="k"':
                raise web.HTTPUnauthorized()
            return web.json_response({"Items": self.stavke})

        async def slika(r):
            if not self.slike:
                raise web.HTTPNotFound()
            return web.Response(body=b"jpg")

        async def feed(r):
            return web.Response(body=self.rss.encode())

        async def clanak(r):
            return web.Response(text='<meta property="og:title" content="x"><meta property="og:image" content="https://a.hr/naslovna.jpg?w=1&#038;h=2" />')

        async def kalendar(r):
            if r.headers.get("X-Api-Key") != "s" or self.kal_kvar:
                raise web.HTTPUnauthorized()
            return web.json_response(self.kal[r.match_info["x"]])
        self.kal, self.kal_kvar = {"son": [], "rad": []}, False
        app = web.Application()
        app.add_routes([web.get("/Items", items), web.get("/Items/{x}/Images/Primary", slika), web.get("/rss", feed), web.get("/clanak", clanak),
                        web.get("/{x}/api/v3/calendar", kalendar)])
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        mjesto = web.TCPSite(runner, "127.0.0.1", 0)
        await mjesto.start()
        self.url = "http://127.0.0.1:%d" % mjesto._server.sockets[0].getsockname()[1]
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.datoteka = Path(tmp.name) / "novosti.json"
        self.kanal = Kanal()
        self.izvor = {"ime": "Portal", "adresa": self.url + "/rss", "svakih_sati": 0}

    def bot(self, **k):
        return novosti.Novosti({"rss": [self.izvor], **k}, {"jellyfin": self.url}, "k", self.datoteka)

    async def jf(self, sada=SADA, **k):
        await self.bot(**k).jellyfin(self.http, {"Movie": self.kanal, "Episode": self.kanal}, sada)

    async def test_prvi_put_ne_zatrpa_kanal(self):
        await self.jf()
        self.assertEqual(self.kanal.poslano, [])

    async def test_prvi_put_objavi_zadnja_24_sata(self):
        self.stavke += [epizoda("Stick", 2, 9, prije(hours=16))]
        await self.jf(pocetno_sati=24)
        e = self.kanal.poslano[0][1][0]
        self.assertEqual((e.title, e.description), ("📺 Stick", "**Sezona 2, epizoda 9: Ep 9**"))
        await self.jf(pocetno_sati=24)
        self.assertEqual(len(self.kanal.poslano), 1)

    async def test_novi_film_i_sezona(self):
        await self.jf()
        self.stavke += [film("Novi", prije(hours=1), "2")] + [epizoda("Bogu", 1, e, prije(hours=1)) for e in (3, 1, 2, 5)]
        await self.jf()
        kartice, slike = [sum((list(p[n]) for p in self.kanal.poslano), []) for n in (1, 2)]
        self.assertEqual([k.title for k in kartice], ["🎬 Novi (2026)", "📺 Bogu"])
        self.assertIn("Opis Novi", kartice[0].description)
        self.assertIn("Sezona 1, epizode 1–3, 5", kartice[1].description)
        self.assertEqual(len(slike), 2)

    async def test_just_for_you_nije_novost(self):
        await self.jf()
        self.stavke += [film("Preporuka", prije(hours=1), Path="/config/data/plugins/LocalRecs/x/movies/P.strm"),
                        film("Pravi", prije(hours=1), Path="/mnt/media/movies/P.mkv")]
        await self.jf(samo_mape=["/mnt/media/"])
        self.assertEqual([k.title for k in self.kanal.poslano[0][1]], ["🎬 Pravi (2026)"])

    async def test_nedavno(self):
        self.stavke = [film("Novi", prije(hours=1)), epizoda("Bogu", 1, 2, prije(hours=2)), epizoda("Bogu", 1, 1, prije(hours=2))]
        filmovi, serije = await self.bot().nedavno(self.http)
        self.assertIn("**🎬 Novi (2026)** · <t:", filmovi.description)
        self.assertIn("**📺 Bogu** · Sezona 1, epizode 1–2 · <t:", serije.description)
        self.assertEqual(self.kanal.poslano, [])

    async def test_preporuka(self):
        self.stavke = [film("Popis", prije(hours=1), Path="/drugo/P.mkv"),
                       film("Dina", prije(hours=1), Path="/filmovi/D.mkv", CommunityRating=8.04, RunTimeTicks=155 * 600_000_000, Genres=["Drama", "SF"])]
        b = self.bot(samo_mape=["/filmovi/"])
        (e,), slike = await b.preporuka(self.http, "Movie")
        self.assertEqual((e.title, e.description, len(slike)), ("🎬 Dina (2026)", "⭐ 8.0 · 155 min · Drama, SF\n\nOpis Dina", 1))
        self.stavke = []
        (e,), slike = await b.preporuka(self.http)
        self.assertEqual((e.description, slike), ("Nema ničega za preporučiti.", []))

    async def test_bolja_kopija_nije_novost(self):
        await self.jf()
        self.stavke += [film("Stari film", prije(hours=1), "1", Id="b"), epizoda("Stick", 2, 8, prije(hours=1))]
        await self.jf()
        self.assertEqual(self.kanal.poslano, [])

    async def test_sezona_koja_jos_stize_ceka(self):
        await self.jf()
        self.stavke += [epizoda("Bogu", 1, 1, prije(hours=1)), epizoda("Bogu", 1, 2, prije(minutes=2))]
        await self.jf()
        self.assertEqual(self.kanal.poslano, [])
        await self.jf(SADA + timedelta(minutes=20))
        self.assertEqual(len(self.kanal.poslano), 1)

    async def test_svaki_film_ima_karticu(self):
        await self.jf()
        self.stavke += [film(f"F{i}", prije(hours=1), Overview="Dug opis " * 60) for i in range(40)]
        await self.jf()
        self.assertEqual([p[0] for p in self.kanal.poslano], ["**Novo na serveru**"] + [None] * (len(self.kanal.poslano) - 1))
        self.assertEqual(sorted(k.title for p in self.kanal.poslano for k in p[1]), sorted(f"🎬 F{i} (2026)" for i in range(40)))
        for _, kartice, slike in self.kanal.poslano:
            self.assertLessEqual(len(kartice), 10)
            self.assertLessEqual(sum(map(len, kartice)), 6000)
            self.assertEqual([k.thumbnail.url for k in kartice], [f"attachment://{s.filename}" for s in slike])

    async def test_kvar_usred_objave_ne_ponavlja_poslano(self):
        await self.jf()
        self.stavke += [film(f"F{i}", prije(hours=1)) for i in range(13)]
        posalji = self.kanal.send

        async def jednom(**k):
            await posalji(**k)
            self.kanal.kvar = True
        self.kanal.send = jednom
        with self.assertRaises(RuntimeError):
            await self.jf()
        self.kanal.kvar, self.kanal.send = False, posalji
        await self.jf()
        self.assertEqual([len(p[1]) for p in self.kanal.poslano], [10, 3])
        self.assertEqual(len({k.title for p in self.kanal.poslano for k in p[1]}), 13)

    async def test_neuspjela_objava_se_ponavlja(self):
        await self.jf()
        self.stavke += [film("Novi", prije(hours=1))]
        self.kanal.kvar = True
        with self.assertRaises(RuntimeError):
            await self.jf()
        self.kanal.kvar = False
        await self.jf()
        self.assertEqual(len(self.kanal.poslano), 1)

    async def kal_krug(self, sat=11, dan=23, tajne=None, proba=False, **vise):
        k = {"dana": 7, "sat": 10, "sonarr": self.url + "/son", "radarr": self.url + "/rad", **vise}
        b = novosti.Novosti({"kalendar": k}, {"jellyfin": self.url}, "k", self.datoteka,
                            {"SONARR_API_KEY": "s", "RADARR_API_KEY": "s"} if tajne is None else tajne)
        return await b.kalendar(self.http, self.kanal, datetime(2026, 12, dan, sat).astimezone(), proba)

    async def test_uskoro_navodi_sve_i_ne_ponavlja(self):
        self.kal["son"] = [self.ep(1, 25, seriesId=n, series={"title": f"S{n}", "overview": "Opis", "images": []}) for n in range(23)]
        posalji = self.kanal.send

        async def jednom(**k):
            await posalji(**k)
            self.kanal.kvar = True
        self.kanal.send = jednom
        with self.assertRaises(RuntimeError):
            await self.kal_krug()
        self.kanal.kvar, self.kanal.send = False, posalji
        await self.kal_krug()
        self.assertEqual([len(p[1]) for p in self.kanal.poslano], [10, 10, 3])
        self.assertEqual(len({k.title for p in self.kanal.poslano for k in p[1]}), 23)
        await self.kal_krug()
        self.assertEqual(len(self.kanal.poslano), 3)

    def ep(self, n, dan, sezona=2, **k):
        return {"seriesId": 5, "seasonNumber": sezona, "episodeNumber": n, "title": f"Ep {n}", "overview": "Opis ep",
                "airDateUtc": f"2026-12-{dan}T12:00:00Z", "hasFile": False,
                "series": {"title": "Stick", "overview": "O seriji",
                           "images": [{"coverType": "poster", "remoteUrl": "https://a.hr/p.jpg"}]}, **k}

    async def test_kalendar(self):
        self.kal["son"] = [self.ep(3, 25), self.ep(4, 24, hasFile=True), self.ep(1, 26, sezona=3), self.ep(2, 26, sezona=3)]
        self.kal["rad"] = [
            {"tmdbId": 1, "title": "Izlazi", "year": 2026, "overview": "O filmu", "digitalRelease": "2026-12-24T00:00:00Z"},
            {"tmdbId": 2, "title": "Samo kino", "year": 2026, "inCinemas": "2026-12-24T00:00:00Z"}]
        await self.kal_krug(sat=9)
        self.assertEqual(self.kanal.poslano, [])
        await self.kal_krug()
        (_, k, _), = self.kanal.poslano
        self.assertEqual([x.title for x in k], ["🎬 Izlazi (2026)", "📺 Stick", "📺 Stick"])
        self.assertEqual(k[0].description, "**čet 24. 12.** · Film\nO filmu")
        self.assertEqual(k[1].description, "**pet 25. 12.** · Sezona 2, epizoda 3: Ep 3\nOpis ep")
        self.assertIn("Sezona 3, epizode 1–2 · **nova sezona**\nO seriji", k[2].description)
        self.assertEqual(k[1].thumbnail.url, "https://a.hr/p.jpg")
        await self.kal_krug(sat=12)
        await self.kal_krug(dan=24)  # sutradan se isto ne najavljuje ponovno
        self.assertEqual(len(self.kanal.poslano), 1)
        self.kal["son"].append(self.ep(5, 31))
        await self.kal_krug(dan=25)
        self.assertEqual(len(self.kanal.poslano[1][1]), 1)

    async def test_proba_i_izostavljanje(self):
        self.kal["son"] = [self.ep(3, 25)]
        self.kal["rad"] = [{"tmdbId": 1, "title": "Izlazi", "digitalRelease": "2026-12-24T00:00:00Z"}]
        self.assertEqual(await self.kal_krug(sat=3, proba=True, izostavi=["stick"]), 1)
        await self.kal_krug()  # proba se ne pamti, prava objava i dalje ide
        self.assertEqual([len(p[1]) for p in self.kanal.poslano], [1, 2])

    async def test_kalendar_kvar_i_bez_kljuca(self):
        self.kal["son"] = [self.ep(3, 25)]
        await self.kal_krug(tajne={})
        self.kal_kvar = True
        with self.assertRaises(RuntimeError):
            await self.kal_krug()
        self.assertEqual(self.kanal.poslano, [])
        self.kal_kvar = False
        await self.kal_krug()
        self.assertEqual(len(self.kanal.poslano), 1)

    async def test_rss(self):
        await self.bot().rss(self.http, self.kanal, self.izvor)
        self.assertEqual([e.title for e in self.kanal.poslano[0][1]], ["📰 Vijest 2 & co"])  # prvi put samo najnovija
        self.rss = rss(7, 6, 5, 4, 3, 2)
        for _ in range(2):
            await self.bot().rss(self.http, self.kanal, self.izvor)
        self.assertEqual(len(self.kanal.poslano), 2)
        e = self.kanal.poslano[1][1]
        self.assertEqual([x.url for x in e], ["https://x.hr/5", "https://x.hr/6", "https://x.hr/7"])
        self.assertEqual((e[0].description, e[0].footer.text), ("Tekst", "Portal"))

    async def test_slike_uz_clanke(self):
        def c(n, slika="", veza=None):
            return f"<item><title>V{n}</title><link>{veza or self.url + '/clanak'}</link>{slika}</item>"
        m = 'xmlns:m="http://search.yahoo.com/mrss/"'
        self.rss = f"<rss {m}><channel>" + "".join((
            c(1, '<m:content url="https://a.hr/v.mp4" type="video/mp4"/><enclosure url="https://a.hr/1.jpg" type="image/jpeg"/>'),
            c(2, '<description>&lt;p&gt;&lt;img alt="x" src="https://a.hr/2.jpg?a=1&amp;amp;b=2"&gt;&lt;/p&gt;</description>'),
            c(3, '<m:thumbnail url="nije adresa"/>'), c(4, veza="https://drugi.hr/x"))) + "</channel></rss>"
        self.assertEqual([x[4] for x in novosti.citaj_rss(self.rss)], ["https://a.hr/1.jpg", "https://a.hr/2.jpg?a=1&b=2", None, None])
        b = self.bot()
        b.vidjeno["rss"] = {self.izvor["adresa"]: []}
        await b.rss(self.http, self.kanal, {**self.izvor, "najvise": 4})
        self.assertEqual([e.image.url for e in self.kanal.poslano[0][1]],
                         [None, "https://a.hr/naslovna.jpg?w=1&h=2", "https://a.hr/2.jpg?a=1&b=2", "https://a.hr/1.jpg"])

    async def test_rss_ceka_razmak(self):
        self.izvor["svakih_sati"] = 6
        await self.bot().rss(self.http, self.kanal, self.izvor)
        self.rss = rss(3, 2, 1)
        await self.bot().rss(self.http, self.kanal, self.izvor)
        self.assertEqual(len(self.kanal.poslano), 1)
        b = self.bot()
        b.vidjeno["rss_vrijeme"][self.izvor["adresa"]] -= 6 * 3600 + 1
        await b.rss(self.http, self.kanal, self.izvor)
        self.assertEqual([e.title for e in self.kanal.poslano[1][1]], ["📰 Vijest 3 & co"])

    def test_atom_i_opasna_poveznica(self):
        a = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A</title><id>1</id><link href="https://a.hr/1"/>'
             '<summary>s</summary></entry><entry><title>B</title><id>2</id><link href="javascript:x"/></entry></feed>')
        self.assertEqual(novosti.citaj_rss(a), [("1", "A", "https://a.hr/1", "s", None)])

    async def test_filmovi_i_serije_u_svoje_kanale(self):
        await self.jf()
        self.stavke += [film("Novi", prije(hours=1), "9"), epizoda("Stick", 3, 1, prije(hours=1))]
        f, s = Kanal(), Kanal()
        b = self.bot()
        await b.jellyfin(self.http, {"Movie": None, "Episode": s}, SADA)  # kanal za filmove trenutačno ne radi
        self.assertEqual((len(f.poslano), len(s.poslano)), (0, 1))
        await b.jellyfin(self.http, {"Movie": f, "Episode": s}, SADA)
        self.assertEqual((len(f.poslano), len(s.poslano)), (1, 1))
        self.stavke += [film("Drugi", prije(hours=1), "10")]
        await b.jellyfin(self.http, {"Episode": s}, SADA)  # filmovi isključeni: zapamti bez objave
        await b.jellyfin(self.http, {"Movie": f, "Episode": s}, SADA)
        self.assertEqual((len(f.poslano), len(s.poslano)), (1, 1))

    async def test_clanci_idu_u_svoj_kanal(self):
        clanci = Kanal()
        await self.bot().krug(self.http, self.kanal, None)  # kanal za članke ne radi: ništa ne ide u krivi
        self.assertEqual(self.kanal.poslano, [])
        await self.bot().krug(self.http, None, clanci)
        self.assertEqual((len(clanci.poslano), self.kanal.poslano), (1, []))

    async def test_novo_iskljuceno(self):
        self.izvor = {"ime": "P", "adresa": self.url + "/rss"}
        await self.bot(rss=[]).krug(self.http, self.kanal, self.kanal)
        self.assertEqual((self.kanal.poslano, self.bot().vidjeno), ([], {}))

    async def test_kvar_jednog_izvora_ne_rusi_drugi(self):
        self.rss = "nije xml"
        self.stavke += [film("Novi", datetime.now(timezone.utc).strftime("2020-%m-%dT%H:%M:%SZ"))]
        with self.assertLogs("novosti", "WARNING"):
            await self.bot().krug(self.http, self.kanal, self.kanal, {"Movie": self.kanal})
        self.assertIn("jellyfin", self.bot().vidjeno)


if __name__ == "__main__":
    unittest.main()
