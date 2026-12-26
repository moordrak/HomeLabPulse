import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import aiohttp
import discord
from aiohttp import web

import pulse

GB = 1024**3
GLANCES = {
    "cpu": {"total": 42.4}, "core": {"phys": 4, "log": 8},
    "mem": {"used": 6 * GB, "total": 16 * GB}, "uptime": {"seconds": 262923},
    "fs": {"data": [
        {"device_name": "/dev/sda1", "mnt_point": "/etc/hosts", "used": 50 * GB, "size": 100 * GB},
        {"device_name": "/dev/sda1", "mnt_point": "/rootfs", "used": 50 * GB, "size": 100 * GB},
        {"device_name": "nas:/x", "mnt_point": "/rootfs/nas", "used": 3072 * GB, "size": 4096 * GB},
    ]},
}
GLANCES |= {
    "quicklook": {"cpu_name": "Intel(R) Core(TM) i5-10500 CPU @ 3.10GHz"},
    "sensors": {"data": [{"label": "Core 0", "value": 90}, {"label": "Package id 0", "value": 28}]},
    "gpu": {"data": [{"name": "NVIDIA GeForce RTX 3050", "proc": 15, "mem": 89.2, "temperature": 28},
                     {"name": "Intel GPU", "proc": 30, "mem": None, "temperature": None}]},
    "network": {"data": [{"interface_name": "lo", "bytes_recv_cumul": 1, "bytes_sent_cumul": 1},
                         {"interface_name": "eth1", "bytes_recv_cumul": 5 * GB, "bytes_sent_cumul": 40 * GB}]},
}
OZNAKE = '{id="0",uuid="GPU-1",name="NVIDIA GeForce GTX 1060 3GB"} '
NVIDIA = "".join(f"nvidiasmi_{k}{OZNAKE}{v}\n" for k, v in {
    "utilization_gpu_percent": 7, "fb_memory_usage_used_bytes": "1.0e+09",
    "fb_memory_usage_total_bytes": "4.0e+09", "gpu_temp_celsius": 36}.items())
SESIJE = [
    {"NowPlayingItem": {"Name": "a"}, "PlayState": {"PlayMethod": "Transcode"}},
    {"NowPlayingItem": {"Name": "b"}, "PlayState": {"PlayMethod": "DirectPlay"}},
    {"PlayState": {}},
]


class Kanal:
    def __init__(self):
        self.poslano, self.uredeno, self.obrisana, self.obrisano = [], [], False, []

    async def send(self, content=None, embeds=None):
        self.poslano.append((content, embeds))
        return SimpleNamespace(id=100 + len(self.poslano))

    def get_partial_message(self, mid):
        async def edit(content=None, embeds=None):
            if self.obrisana:
                raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "nema")
            self.uredeno.append((mid, embeds))

        async def delete():
            self.obrisano.append(mid)
        return SimpleNamespace(edit=edit, delete=delete)

    @property
    def dojave(self):
        return [c for c, e in self.poslano if e is None]


class Test(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.jf_radi = self.gl_radi = self.sonarr_radi = True

        async def glances(r):
            if not self.gl_radi:
                raise web.HTTPServiceUnavailable()
            return web.json_response(GLANCES[r.match_info["x"]])

        async def javno(r):
            if not self.jf_radi:
                raise web.HTTPServiceUnavailable()
            return web.json_response({"Version": "12.4.0"})

        def zasticeno(podaci):
            async def h(r):
                if r.headers.get("Authorization") != 'MediaBrowser Token="k"':
                    raise web.HTTPUnauthorized()
                return web.json_response(podaci)
            return h

        async def ping(r):
            if r.match_info["x"] == "sonarr" and not self.sonarr_radi:
                raise web.HTTPInternalServerError()
            return web.json_response({"status": "OK"})

        app = web.Application()
        app.add_routes([web.get("/api/5/{x}", glances), web.get("/System/Info/Public", javno), web.get("/ping/{x}", ping),
                        web.get("/Users", zasticeno([{}] * 5)), web.get("/Sessions", zasticeno(SESIJE))])
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        mjesto = web.TCPSite(runner, "127.0.0.1", 0)
        await mjesto.start()
        url = "http://127.0.0.1:%d" % mjesto._server.sockets[0].getsockname()[1]
        self.server = {"ime": "Server1", "mreza": "eth1", "jellyfin": url, "glances": url,
                       "diskovi": {"/rootfs": "sustav", "/rootfs/nas": "NAS"}}
        self.grupa = {"ime": "Programi", "usluge": {"Sonarr": url + "/ping/sonarr", "Radarr": url + "/ping/radarr"}}
        self.tajne = {"Server1_JELLYFIN_KEY": "k"}
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.datoteka = Path(tmp.name) / "stanje.json"
        self.kanal = Kanal()
        self.bot = self.novi_bot()

    def novi_bot(self):
        return pulse.Pulse({"server": [self.server]}, self.tajne, pulse.Pamcenje(self.datoteka))

    async def test_sve_radi(self):
        st = await pulse.ocitaj(self.http, self.server, self.tajne)
        self.assertEqual((st.cpu, st.jezgri, st.korisnika, st.gleda, st.transkodira), (42.4, 8, 5, 2, 1))
        self.assertEqual([d[0] for d in st.diskovi], ["sustav", "NAS"])
        e = pulse.kartica(st)
        self.assertEqual(e.colour.value, pulse.ZELENA)
        self.assertIn("stroj radi 3 d 1 h", e.footer.text)
        tekst = " ".join(f.name + f.value for f in e.fields)
        for ocekivano in ("42 %", "8 jezgri", "6.0 GB od 16.0 GB", "3.0 TB od 4.0 TB", "Sada gleda: 2"):
            self.assertIn(ocekivano, tekst)

    async def test_tko_gleda(self):
        h = 36_000_000_000
        sesije = [
            {"UserName": "Ana", "Client": "Android TV", "DeviceName": "Dnevni", "RemoteEndPoint": "192.0.2.9", "PlayState": {"PositionTicks": h, "PlayMethod": "Transcode"},
             "NowPlayingItem": {"Name": "Dina", "ProductionYear": 2021, "RunTimeTicks": 2.5 * h}},
            {"UserName": "Iv_o", "Client": "Web", "PlayState": {"PositionTicks": h / 4, "IsPaused": True},
             "NowPlayingItem": {"Name": "Kraj", "SeriesName": "Stick", "ParentIndexNumber": 2, "IndexNumber": 0}},
            {"UserName": "Besposlen"}]
        with mock.patch.object(pulse, "dohvati", mock.AsyncMock(return_value=sesije)):
            k, bez = await pulse.tko_gleda(self.http, [self.server, {"ime": "Server2", "jellyfin": "x"}], self.tajne)
        self.assertEqual((k.title, bez.description), ("Server1: gleda 2", "Nema API ključa."))
        self.assertEqual(k.description, "▶️ **Ana**\n🎬 Dina (2021)\n1 h 0 min od 2 h 30 min · Dnevni · Android TV · transkodira\n\n"
                                        "⏸️ **Iv\\_o**\n📺 Stick, sezona 2, epizoda 0 · Kraj\n15 min · Web")
        with mock.patch.object(pulse, "dohvati", mock.AsyncMock(return_value=[])):
            self.assertIn("Nitko", (await pulse.tko_gleda(self.http, [self.server], self.tajne))[0].description)
        self.jf_radi = False
        self.server["jellyfin"] = "http://127.0.0.1:1"
        self.assertEqual((await pulse.tko_gleda(self.http, [self.server], self.tajne))[0].description, "Jellyfin ne odgovara.")

    async def test_statistika(self):
        odgovori = {"user_activity": [{"user_name": "Ana", "total_count": 1, "total_time": 7300}, {"user_name": "Iv_o", "total_count": 21, "total_time": 90000},
                                      {"user_name": "Zlo", "total_count": 2, "total_time": -5000}],
                    "GetTvShowsReport": [{"label": "Kratka", "count": 9, "time": 1200}, {"label": "Duga", "count": 1, "time": 80000}],
                    "MoviesReport": [{"label": f"Film {n}", "count": n, "time": 60} for n in range(1, 8)]}
        dohvati = mock.AsyncMock(side_effect=lambda http, url, **k: odgovori[url.rsplit("/", 1)[1]])
        with mock.patch.object(pulse, "dohvati", dohvati):
            (sve,), (bez,) = [await pulse.statistika(self.http, [self.server, {"ime": "Drugi", "jellyfin": "x"}], {**self.tajne, "Drugi_JELLYFIN_KEY": "k"}, 30, x) for x in (True, False)]
        self.assertEqual(dohvati.await_count, 6)  # drugi server se ne zbraja
        self.assertEqual(dohvati.await_args.kwargs["params"]["days"], "30")
        self.assertEqual((sve.description, bez.description), ("3 osobe, 24 gledanja, 27 sati",) * 2)
        self.assertEqual(sve.fields[0].value, "1. **Iv\\_o** · 25 h, 21 gledanje\n2. **Ana** · 2 h, 1 gledanje\n3. **Zlo** · 0 min, 2 gledanja")
        self.assertEqual([f.name for f in bez.fields], ["📺 Najgledanije serije", "🎬 Najgledaniji filmovi"])
        self.assertFalse(any(ime in str(bez.to_dict()) for ime in ("Ana", "Iv", "Zlo")))
        self.assertEqual(bez.fields[0].value, "1. **Duga** · 22 h\n2. **Kratka** · 20 min")
        self.assertEqual((bez.fields[1].value.count("\n"), bez.fields[1].value.split("\n")[0]), (4, "1. **Film 7** · 7 gledanja"))
        self.assertIn("Playback Reporting", (await pulse.statistika(self.http, [self.server], self.tajne, 7, True))[0].description)
        self.assertIn("ključa", (await pulse.statistika(self.http, [self.server], {}, 7, True))[0].description)

    async def test_status(self):
        p = {"server": [self.server], "grupa": [self.grupa]}
        (e,) = await pulse.status(self.http, p, self.tajne)
        self.assertEqual((e.title, e.fields[1].value), ("🟢 Sve radi", "🟢 Sonarr\n🟢 Radarr"))
        self.assertIn("Jellyfin 12.4.0 · gleda", e.fields[0].value)
        self.jf_radi = self.sonarr_radi = False
        (e,) = await pulse.status(self.http, p, self.tajne)
        self.assertEqual((e.title, e.colour.value), (f"🔴 Ne radi: {self.server['ime']}, Sonarr", pulse.CRVENA))

    async def test_naredbe_za_pregled(self):
        self.assertIn("Prvo očitanje", pulse.kartice_diskova([])[0].description)
        await self.bot.krug(self.http, self.kanal)
        (k,) = pulse.kartice_diskova(self.bot.pregled)
        self.assertIn("**NAS**: slobodno 1.0 TB od 4.0 TB", k.description)
        c = pulse.Klijent(self.bot, mapa=self.datoteka.parent)
        with mock.patch.object(pulse.Zahtjevi, "ukloni_naredbe", mock.AsyncMock()), mock.patch.object(pulse, "Zahtjevi", wraps=pulse.Zahtjevi) as Z:
            self.bot.postavke["zahtjevi"] = {"ukljuceno": False, "seerr": "x", "odobrava": ""}
            napravljen = []
            Z.side_effect = lambda *a: napravljen.append(pulse.Zahtjevi._mock_wraps(*a)) or napravljen[0]
            await c.pokreni_zahtjeve()
        z = napravljen[0].pregledi
        self.assertEqual(set(z), set(pulse.PREGLEDI))
        self.assertIn("Nema podataka", (await z["skida"]())[0].description)
        c.obavijesti = SimpleNamespace(izvori=[("seedbox", [], 0)])
        self.assertEqual((await z["skida"]())[0].description, "Trenutačno se ništa ne skida.")
        self.assertIn("nisu podešene", (await z["nedavno"]())[0].description)
        self.assertIn("nisu podešene", (await z["preporuka"](None, False))[0].description)
        await c.close()

    async def test_bez_glancesa_je_zuto(self):
        self.gl_radi = False
        st = await pulse.ocitaj(self.http, self.server, self.tajne)
        self.assertEqual(pulse.kartica(st).colour.value, pulse.ZUTA)
        self.assertEqual(st.korisnika, 5)

    async def test_krivi_kljuc_nije_ispad(self):
        st = await pulse.ocitaj(self.http, self.server, {**self.tajne, "Server1_JELLYFIN_KEY": "krivi"})
        self.assertTrue(st.jellyfin_radi)
        self.assertIn("provjeri API ključ", pulse.kartica(st).fields[-1].value)

    async def test_ugasen_stroj(self):
        s = {**self.server, "jellyfin": "http://127.0.0.1:1", "glances": "http://127.0.0.1:1"}
        e = pulse.kartica(await pulse.ocitaj(self.http, s, self.tajne))
        self.assertEqual((e.colour.value, len(e.fields)), (pulse.CRVENA, 0))

    def test_diskovi_bez_popisa_nema_duplih(self):
        self.assertEqual(len(pulse.odaberi_diskove(GLANCES["fs"]["data"], None)), 2)

    async def test_ureduje_istu_poruku_i_nakon_restarta(self):
        await self.bot.krug(self.http, self.kanal)
        await self.bot.krug(self.http, self.kanal)
        await self.novi_bot().krug(self.http, self.kanal)
        self.assertEqual((len(self.kanal.poslano), len(self.kanal.uredeno)), (1, 2))

    async def test_stara_poruka_detalja_se_brise(self):
        self.bot.pamcenje.detalji = 102
        self.bot.pamcenje.spremi()
        await self.bot.krug(self.http, self.kanal)
        self.assertEqual((self.kanal.obrisano, len(self.kanal.poslano)), ([102], 1))
        (e,) = self.kanal.poslano[0][1]
        self.assertEqual([f.name for f in e.fields], ["Procesor", "Grafička", "Memorija", "Pohrana", "Mreža", "Korisnici"])

    async def test_iskljuceni_detalji(self):
        b = self.novi_bot()
        b.postavke["poruke"] = {"detalji": False}
        for _ in range(2):
            await b.krug(self.http, self.kanal)
        self.assertEqual([f.name for f in self.kanal.poslano[0][1][0].fields][:3], ["Procesor", "Memorija", "Disk sustav"])
        self.assertEqual((b.pregled[0]["ime"], b.pregled[0]["cpu"]), ("Server1", 42.4))

    async def test_odabrana_polja(self):
        st = await pulse.ocitaj(self.http, self.server, self.tajne)
        d = await pulse.ocitaj_detalje(self.http, self.server)
        self.assertEqual([f.name for f in pulse.kartica(st, d, ["grafika"]).fields], ["Grafička", "Korisnici"])
        self.assertNotIn("stroj radi", pulse.kartica(st, d, ["grafika"]).footer.text)

    async def test_obrisana_poruka_salje_novu(self):
        await self.bot.krug(self.http, self.kanal)
        self.kanal.obrisana = True
        await self.bot.krug(self.http, self.kanal)
        self.assertEqual(len(self.kanal.poslano), 2)

    async def test_dojava_ispada_i_povratka(self):
        self.jf_radi = False
        for _ in range(2):
            await self.bot.krug(self.http, self.kanal)
        self.assertEqual(self.kanal.dojave, [])
        for _ in range(3):
            await self.bot.krug(self.http, self.kanal)
        self.assertEqual(self.kanal.dojave, ["🔴 **Server1** ne odgovara."])
        bot = self.novi_bot()  # restart bota usred ispada ne ponavlja dojavu
        for _ in range(4):
            await bot.krug(self.http, self.kanal)
        self.assertEqual(len(self.kanal.dojave), 1)
        self.jf_radi = True
        for _ in range(2):
            await bot.krug(self.http, self.kanal)
        self.assertEqual(self.kanal.dojave[1:], ["🟢 **Server1** ponovno radi."])

    async def test_usluge_kartica_i_dojava(self):
        bot = pulse.Pulse({"server": [self.server], "grupa": [self.grupa]}, self.tajne, pulse.Pamcenje(self.datoteka))
        await bot.krug(self.http, self.kanal)
        server, programi = self.kanal.poslano[0][1]
        self.assertEqual((programi.colour.value, programi.description), (pulse.ZELENA, "🟢 **Sonarr** radi\n🟢 **Radarr** radi"))
        self.sonarr_radi = False
        for _ in range(4):
            await bot.krug(self.http, self.kanal)
        server, programi = self.kanal.uredeno[-1][1]
        self.assertEqual((server.colour.value, programi.colour.value), (pulse.ZELENA, pulse.CRVENA))
        self.assertIn("Sonarr", programi.title)
        self.assertNotIn("Radarr", programi.title)
        self.sonarr_radi = True
        await bot.krug(self.http, self.kanal)
        self.assertEqual(self.kanal.dojave, ["🔴 **Sonarr** ne odgovara.", "🟢 **Sonarr** ponovno radi."])

    def test_usluge_jedna_ispod_druge(self):
        self.assertEqual(pulse.kartica_grupe("X", {"a": True, "b": False}).description, "🟢 **a** radi\n🔴 **b** ne odgovara")

    async def test_detalji(self):
        st = await pulse.ocitaj(self.http, self.server, self.tajne)
        d = await pulse.ocitaj_detalje(self.http, self.server)
        self.bot.promet["Server1"] = (pulse.time.monotonic() - 10, 5 * GB - 10_000_000, 40 * GB - 50_000_000)
        self.bot.izracunaj_brzinu("Server1", d)
        tekst = " ".join(f.name + f.value for f in pulse.kartica(st, d).fields)
        for x in ("Intel Core i5-10500\n`████░░░░░░` 42 % · 8 niti · 28 °C", "RTX 3050\n`██░░░░░░░░` 15 % · memorija 89 % · 28 °C",
                  "75 % · NAS: 3.0 TB od 4.0 TB", "↓ 8.0 Mbit/s · ↑ 40.0 Mbit/s", "↑ 40.0 GB"):
            self.assertIn(x, tekst)
        self.assertNotIn("Intel GPU", tekst)

    async def test_detalji_bez_dodatnih_ocitanja(self):
        staro = {k: GLANCES.pop(k) for k in ("quicklook", "sensors", "gpu", "network")}
        self.addCleanup(GLANCES.update, staro)
        await self.bot.krug(self.http, self.kanal)
        kartica = self.kanal.poslano[0][1][0]
        self.assertIn("Nepoznat model", kartica.fields[0].value)
        self.assertEqual(len(kartica.fields), 4)

    def test_brzina_nakon_ponovnog_paljenja_servera(self):
        self.bot.promet["Server1"] = (0, 1000, 1000)
        d = pulse.Detalji(mreza=(5, 5))
        self.bot.izracunaj_brzinu("Server1", d)
        self.assertIsNone(d.brzina)

    def test_nvidia_ispis(self):
        self.assertEqual(pulse.citaj_nvidia(NVIDIA), [("NVIDIA GeForce GTX 1060 3GB", 7.0, 25.0, 36.0)])

    def test_lokalna_temperatura(self):
        mapa = self.datoteka.parent
        for i, (ime, t) in enumerate((("coretemp", 42000), ("coretemp", 37000), ("pch", 56500))):
            h = mapa / f"hwmon{i}"
            h.mkdir()
            (h / "name").write_text(ime + "\n")
            (h / "temp1_input").write_text(f"{t}\n")
        self.assertEqual(pulse.lokalna_temperatura(mapa), 42)


class LazniDiscord:
    """Server s pet praznih glasovnih kanala u kategoriji 999 i dva kanala koja se ne smiju dirati."""
    def __init__(self):
        self.imena, self.promjena, self.clanova = {i: "prazan" for i in range(1, 6)}, 0, 4

    async def fetch_guild(self, gid, with_counts):
        async def fetch_channels():
            glas, tekst = discord.ChannelType.voice, discord.ChannelType.text
            tudji = [SimpleNamespace(id=50, type=glas, category_id=1, position=0),
                     SimpleNamespace(id=51, type=tekst, category_id=999, position=0)]
            return tudji + [self.kanal(i) for i in reversed(self.imena)]
        return SimpleNamespace(approximate_member_count=self.clanova, approximate_presence_count=2,
                               fetch_channels=fetch_channels)

    def kanal(self, kid):
        async def edit(name):
            self.imena[kid] = name
            self.promjena += 1
        return SimpleNamespace(id=kid, type=discord.ChannelType.voice, category_id=999, position=kid, edit=edit)

    async def fetch_channel(self, kid):
        if kid not in self.imena:
            raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "nema")
        return self.kanal(kid)


class TestKanali(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.datoteka = Path(tmp.name) / "stanje.json"
        self.d = LazniDiscord()
        self.bot = self.novi_bot()
        self.stanja = [pulse.Stanje("Server1"), pulse.Stanje("Server2")]
        for s, g in zip(self.stanja, (1, 2)):
            s.korisnika, s.gleda = 27, g

    def novi_bot(self):
        return pulse.Pulse({"kategorija_id": 999}, {}, pulse.Pamcenje(self.datoteka))

    async def krug(self, bot=None):
        await (bot or self.bot).osvjezi_kanale(self.d, 1, self.stanja)

    def ostari(self):
        for k in self.bot.pamcenje.kanali.values():
            k[2] -= pulse.RAZMAK_IMENA + 1

    async def test_preuzima_pet_i_ne_ponavlja(self):
        await self.krug()
        await self.krug(self.novi_bot())
        self.assertEqual(list(self.d.imena.values()), [
            "🟢 · Status: Sve radi", "👥 · Članova: 4", "📶 · Online: 2", "🟪 · Jellyfin računa: 27", "🍿 · Sada gleda: 3"])
        self.assertEqual(self.d.promjena, 5)

    async def test_tekst_i_iskljucena_brojka(self):
        self.bot.postavke["brojke"] = {"clanova": {"ukljuceno": False}, "gleda": {"tekst": "🎬 {broj} gleda"}}
        await self.krug()
        self.assertEqual(list(self.d.imena.values()), [
            "🟢 · Status: Sve radi", "📶 · Online: 2", "🟪 · Jellyfin računa: 27", "🎬 3 gleda", "prazan"])

    async def test_ceka_dok_nema_kanala(self):
        self.d.imena = {}
        await self.krug()
        self.d.imena = {7: "prazan"}
        await self.krug()
        self.assertEqual(self.d.imena, {7: "🟢 · Status: Sve radi"})

    async def test_mijenja_tek_nakon_razmaka(self):
        await self.krug()
        self.d.clanova = 5
        self.bot.pamcenje.pali = {"Sonarr", "Server1"}
        await self.krug()
        self.assertEqual(self.d.promjena, 5)
        self.ostari()
        await self.krug()
        self.assertEqual(self.d.promjena, 7)
        self.assertEqual((self.d.imena[1], self.d.imena[2]), ("🔴 · Ne radi: Server1, Sonarr", "👥 · Članova: 5"))

    async def test_nema_podatka_ostaje_staro(self):
        await self.krug()
        self.ostari()
        self.stanja = [pulse.Stanje("Server1"), pulse.Stanje("Server2")]
        await self.krug()
        self.assertEqual(self.d.promjena, 5)

    async def test_obrisan_kanal_zamijeni_slobodan(self):
        await self.krug()
        self.ostari()
        del self.d.imena[2]
        self.d.clanova = 6
        await self.krug()
        self.d.imena[8] = "prazan"
        await self.krug()
        self.assertEqual(self.d.imena[8], "👥 · Članova: 6")

    async def test_nakon_greske_ne_pokusava_svaki_krug(self):
        poziva = 0

        async def krug(http, kanal):
            return []

        async def osvjezi(*a):
            nonlocal poziva
            poziva += 1
            raise discord.RateLimited(85410)

        async def spavaj(s, krugovi=iter(range(3))):
            if next(krugovi, None) is None:
                raise asyncio.CancelledError
        async def dohvati_kanal(kid):
            return SimpleNamespace(guild=SimpleNamespace(id=1))
        laz = SimpleNamespace(postavke={"kanal_id": 1, "kategorija_id": 999}, krug=krug, osvjezi_kanale=osvjezi)
        ja = SimpleNamespace(pulse=laz, fetch_channel=dohvati_kanal)
        with mock.patch.object(pulse.asyncio, "sleep", spavaj), self.assertRaises(asyncio.CancelledError):
            await pulse.Klijent.vrti(ja)
        self.assertEqual(poziva, 1)


if __name__ == "__main__":
    unittest.main()
