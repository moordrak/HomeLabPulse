import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

import aiohttp
from aiohttp import web

from obavijesti import kartica_uzivo, kartice, imena_adresa, Obavijesti, novo_na_seedboxu, sazetak_prijetnji, velicina, zapelo
from postavke import JAVI

T = 1_800_000_000


class Kanal:
    def __init__(self):
        self.poslano, self.kvar, self.poruke, self.last_message_id = [], False, {}, 0

    def get_partial_message(self, id):
        kanal = self

        class Poruka:
            async def edit(self, embed):
                kanal.poruke[id] = embed

            async def delete(self):
                del kanal.poruke[id]
        return Poruka()

    async def send(self, embeds, silent=False):
        if self.kvar:
            raise RuntimeError("Discord ne radi")
        self.poslano += embeds
        self.last_message_id += 1
        self.poruke[self.last_message_id] = embeds[0]
        return SimpleNamespace(id=self.last_message_id)


def poruka(id, kad, tekst="x", naslov="Threat Detected and Blocked"):
    return {"id": id, "time": kad, "event": "message", "title": naslov, "message": tekst}


class Test(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.red, self.torrenti, self.portovi, self.router_kvar = [], [], {}, False

        async def unifi(r):
            if self.router_kvar or r.headers.get("X-API-KEY") != "u":
                return web.json_response({}, status=401)
            if r.path.endswith("/sites"):
                return web.json_response({"data": [{"id": "m"}]})
            if r.path.endswith("/devices"):
                return web.json_response({"data": [{"id": "s", "name": "SWITCH", "state": "ONLINE"}, {"id": "x", "name": "X", "state": "OFFLINE"}]})
            return web.json_response({"interfaces": {"ports": [{"idx": i, "state": s} for i, s in self.portovi.items()]}})

        async def info(r):
            return web.json_response(self.torrenti)

        async def datoteke(r):
            return web.json_response([{}, {}])

        async def queue(r):
            return web.json_response({"records": self.red if r.path.startswith("/son") else []})

        async def rpc(r):
            return web.json_response({"result": self.nzb[(await r.json())["method"]]})
        app = web.Application()
        app.router.add_post("/jsonrpc", rpc)
        app.router.add_get("/proxy/network/integration/v1/{x:.*}", unifi)
        app.add_routes([web.get("/{x}/api/v3/queue", queue), web.get("/api/v2/torrents/info", info),
                        web.get("/api/v2/torrents/files", datoteke)])
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        m = web.TCPSite(runner, "127.0.0.1", 0)
        await m.start()
        self.url = "http://127.0.0.1:%d" % m._server.sockets[0].getsockname()[1]
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.put = Path(tmp.name) / "o.json"
        self.k = Kanal()
        self.on = {k: {"ukljuceno": True, "kanal": "1"} for k in ("alarmi", "prijetnje", "zastoj")}
        self.on["skidanje"] = {"ukljuceno": True, "kanal": "1", "pocetak": True, "i_arr": False, "uzivo": False,
                               "nzbget": {"ukljuceno": False, "adresa": self.url},
                               "seedbox": [{"ime": "seedbox", "adresa": self.url, "ukljuceno": True}]}
        for i in ("sonarr", "radarr"):
            self.on[i] = {"ukljuceno": True, "kanal": "1", "javi": {**JAVI, "stiglo": True}}
        self.on["portovi"] = {"ukljuceno": True, "izostavi": "SWITCH 13, switch 23"}
        self.on["prijetnje"]["nazivi"] = "192.0.2.10 = nginx"
        self.on["prijetnje"]["svakih_min"], self.on["zastoj"]["sati"] = 60, 3

    async def krug(self, sada):
        await self.novi().krug(self.http, sada)

    def novi(self):
        async def dohvati(k):
            return self.k
        return Obavijesti({"router": "127.0.0.1", **self.on}, {"sonarr": self.url + "/son", "radarr": self.url + "/rad"},
                         {"SONARR_API_KEY": "s", "RADARR_API_KEY": "r", **({"UNIFI_API_KEY": "u"} if "unifi" in self.on else {})}, self.put, dohvati)

    async def slusa(self, o):
        runner, mjesto = await o.slusaj(0)
        self.addAsyncCleanup(runner.cleanup)
        url = "http://127.0.0.1:%d/" % mjesto._server.sockets[0].getsockname()[1]

        async def salji(put, **d):
            async with self.http.post(url + put, json=d) as r:
                return r.status
        return salji

    async def test_alarmi_jednom_i_nakon_kvara(self):
        o = self.novi()
        salji = await self.slusa(o)
        self.assertEqual(await salji("router/alarmi", name="Novi uređaj", message="novi *uređaj*"), 200)
        self.k.kvar = True
        with self.assertLogs("obavijesti", "WARNING"):
            await o.krug(self.http, T)
        self.k.kvar = False
        await self.krug(T + 30)  # i nakon ponovnog pokretanja
        await self.krug(T + 60)
        self.assertEqual([(e.title, e.description) for e in self.k.poslano], [("🚨 Novi uređaj", r"novi \*uređaj\*")])
        o.postavke["router"] = "192.0.2.1"
        self.assertEqual(await salji("router/alarmi", name="x"), 403)

    async def test_iskopcan_kabel(self):
        self.on["unifi"] = self.url
        stanja = {13: "UP", 15: "UP", 4: "DOWN", 5: "UNKNOWN"}
        self.portovi = stanja
        await self.krug(T)
        self.assertEqual(self.k.poslano, [])  # zatečeno se samo zapamti
        stanja.update({13: "DOWN", 15: "DOWN"})
        await self.krug(T + 30)
        await self.krug(T + 60)
        stanja[15] = stanja[4] = "UP"
        self.router_kvar = True
        with self.assertLogs("obavijesti", "WARNING"):
            await self.krug(T + 90)
        self.router_kvar = False
        await self.krug(T + 120)
        self.assertEqual([(e.title, e.description.split(".")[0].split(":")[0]) for e in self.k.poslano],
                         [("🚨 Port isključen", "SWITCH, port 15"), ("✅ Port spojen", "SWITCH, port 15"),
                          ("✅ Port spojen", "SWITCH, port 4")])

    @mock.patch("obavijesti.socket.gethostbyaddr", lambda ip: ("skener.example", [], [ip]))
    async def test_prijetnje_se_skupljaju(self):
        o = self.novi()
        salji = await self.slusa(o)
        t = time.time()
        for _ in range(3):
            await salji("router/prijetnje", name="Threat Detected and Blocked",
                        message="A network intrusion attempt from 1.2.3.4 to 192.0.2.10 has been detected and blocked.",
                        parameters={"UNIFIipsSignature": "ET SCAN Zmap", "dpt": 443, "prazno": None, "da": True})
            await o.krug(self.http, t + 200)
        self.assertEqual(self.k.poslano, [])
        await o.krug(self.http, t + 3700)
        await o.krug(self.http, t + 9000)  # bez novih nema poruke
        self.assertEqual([(e.title, e.description) for e in self.k.poslano],
                         [("🛡️ Prijetnje na routeru: 3", "**skener.example** (1.2.3.4) → **nginx** (192.0.2.10) (3×)\n"
                          "↳ ET SCAN Zmap · port 443")])

    async def test_staro_stanje_iz_vremena_ntfy(self):
        self.put.write_text('{"alarmi": {"od": 1, "id": ["a"]}, "prijetnje": {"od": 1, "id": [], "poslano": 1}}', encoding="utf-8")
        await self.krug(T)
        self.assertEqual(self.k.poslano, [])

    async def test_imena_adresa(self):
        def dns(ip):
            if ip == "10.0.0.1":
                return "server1.lan.example", [], [ip]
            raise OSError
        with mock.patch("obavijesti.socket.gethostbyaddr", dns):
            self.assertEqual(await imena_adresa(["10.0.0.1", "10.0.0.2", "televizor aa:bb"]), {"10.0.0.1": "server1"})

    def test_puno_prijetnji_stane_u_poruku(self):
        p = [{"title": "Blocked", "message": f"from 1.2.3.{i} to b has been blocked", "vise": {"signature": "x" * 200, "policyName": "y" * 200}} for i in range(40)]
        e = sazetak_prijetnji(p, {f"1.2.3.{i}": "z" * 200 for i in range(40)})
        self.assertLess(len(e.description), 4097)
        self.assertRegex(e.description, r"… i još \d+$")

    def test_neblokirano_se_istice(self):
        e = sazetak_prijetnji([poruka("1", T, "attempt from a to b has been detected.", "Threat Detected")])
        self.assertIn("NIJE blokirano", e.description)

    async def test_zastoj(self):
        q = {"downloadId": "D", "title": "Serija S01", "status": "downloading", "trackedDownloadStatus": "ok", "sizeleft": 5}
        self.red = [q, dict(q)]
        await self.krug(T)
        await self.krug(T + 3 * 3600)
        await self.krug(T + 4 * 3600)
        self.assertEqual([e.title for e in self.k.poslano], ["⏳ Sonarr: zapelo preuzimanje"])
        self.assertEqual(self.k.poslano[0].description.count("Serija"), 1)

    def test_sto_nije_zastoj(self):
        q = {"downloadId": "D", "title": "S", "status": "downloading", "trackedDownloadStatus": "ok", "sizeleft": 5}
        s, _ = zapelo([q], {}, T, 3)
        s, javi = zapelo([{**q, "sizeleft": 4}], s, T + 99999, 3)  # napreduje
        self.assertEqual(javi, [])
        for st in ("queued", "paused", "completed", "delay"):
            s, _ = zapelo([{**q, "status": st}], {}, T, 3)
            self.assertEqual(zapelo([{**q, "status": st}], s, T + 99999, 3), ({}, []))
        w = {**q, "status": "completed", "trackedDownloadStatus": "warning", "statusMessages": [{"messages": ["No files found"]}]}
        s, _ = zapelo([w], {}, T, 3)
        self.assertEqual(zapelo([w], s, T + 3 * 3600, 3)[1], [("D", "S", "No files found")])

    async def test_sonarr_i_radarr(self):
        o = self.novi()
        salji = await self.slusa(o)
        s = {"title": "Bogu", "year": 2026}
        for e in (2, 1, 3):
            self.assertEqual(await salji("sonarr", eventType="Download", series=s, episodes=[{"seasonNumber": 1, "episodeNumber": e}]), 200)
        await salji("sonarr", eventType="Rename", series=s)  # isključeno
        await salji("sonarr", eventType="Nepoznato")
        await salji("sonarr", eventType="Health", level="error", message="Nema diska")
        await salji("radarr", eventType="Test", movie={"title": "Test Title"})
        self.assertEqual(await salji("drugo", eventType="Test"), 404)
        t = time.time()
        await o.krug(self.http, t)  # epizode još čekaju da stignu i ostale
        self.assertEqual([(e.title, e.description) for e in self.k.poslano],
                         [("⚠️ Sonarr: problem", "Nema diska"), ("🔌 Radarr: veza s Pulseom radi", "**Test Title**")])
        self.k.poslano, self.k.kvar = [], True
        with self.assertLogs("obavijesti", "WARNING"):
            await o.krug(self.http, t + 200)
        self.k.kvar = False
        await self.krug(t + 230)  # i nakon ponovnog pokretanja
        await self.krug(t + 260)
        self.assertEqual([(e.title, e.description) for e in self.k.poslano],
                         [("✅ Sonarr: stiglo", "**Bogu (2026)** · sezona 1, epizode 1–3")])
        o.kalendar["sonarr"] = "http://192.0.2.1:8989"
        self.assertEqual(await salji("sonarr", eventType="Test"), 403)

    def torrent(self, h, **d):
        return {"hash": h, "name": "Knjiga " + h, "size": 1_500_000_000, "downloaded": 1_500_000_000, "progress": 1, "added_on": T,
                "completion_on": T, "state": "downloading", "category": "", "tags": "oznaka", "tracker": "https://t.primjer.org/TAJNA/announce", "save_path": "/mnt/x", **d}

    async def test_seedbox(self):
        self.torrenti = [self.torrent("star")]
        await self.krug(T)
        self.assertEqual(self.k.poslano, [])  # zatečeno se ne javlja
        self.torrenti += [self.torrent("a", size=-1, progress=0, completion_on=-1, downloaded=0)]
        await self.krug(T + 30)
        self.assertEqual(self.k.poslano, [])  # magnet još ne zna što skida
        self.torrenti[1].update(size=1_500_000_000, progress=.1)
        self.torrenti += [self.torrent("s", category="tv-sonarr"), self.torrent("premjesten", downloaded=0)]
        await self.krug(T + 60)
        self.torrenti[1].update(progress=1, completion_on=T + 80, downloaded=1_500_000_000)
        self.k.kvar = True
        with self.assertLogs("obavijesti", "WARNING"):
            await self.krug(T + 90)
        self.k.kvar = False
        await self.krug(T + 120)
        await self.krug(T + 150)
        self.assertEqual([e.title for e in self.k.poslano], ["⏬ Skidanje počelo", "✅ Preuzeto"])
        self.assertEqual([f.value for f in self.k.poslano[1].fields],
                         ["1,5 GB", "2", "bez kategorije", "oznaka · t.primjer.org", "seedbox", "/mnt/x"])
        self.assertNotIn("TAJNA", str(self.k.poslano[1].to_dict()))

    async def test_uzivo_i_nzbget(self):
        self.on["skidanje"].update(uzivo=True, pocetak=False)
        self.on["skidanje"]["nzbget"]["ukljuceno"] = True
        g = {"NZBID": 7, "NZBName": "Film", "FileSizeMB": 1000, "RemainingSizeMB": 250, "Status": "DOWNLOADING", "Category": "Movies",
             "FileCount": 40, "Parameters": []}
        self.nzb = {"listgroups": [], "history": [], "status": {"DownloadRate": 10_000_000}}
        await self.krug(T)
        self.assertEqual([e.description for e in self.k.poruke.values()], ["Trenutačno se ništa ne skida."])
        self.nzb["listgroups"] = [g]
        self.torrenti = [self.torrent("t", progress=.5, dlspeed=1_000_000, completion_on=-1)]
        await self.krug(T + 30)
        (e,) = self.k.poruke.values()  # ista poruka, osvježena
        self.assertEqual(list(self.k.poruke), [1])
        self.assertEqual([(f.name, f.value) for f in e.fields],
                         [("seedbox · 1,0 MB/s", "**Knjiga t**\n▰▰▰▰▰▱▱▱▱▱ 50 % · 1,5 GB · 1,0 MB/s · još 12 min"),
                          ("NZBGet · 10,0 MB/s", "**Film**\n▰▰▰▰▰▰▰▱▱▱ 75 % · 1,0 GB")])
        self.nzb.update(listgroups=[], history=[{"NZBID": 7, "Name": "Film", "Status": "SUCCESS/ALL", "HistoryTime": T + 50, "FileSizeMB": 1000,
                                                 "FileCount": 40, "DestDir": "/mnt/usenet"},
                                                {"NZBID": 8, "Name": "Serija", "Status": "SUCCESS/ALL", "HistoryTime": T + 50, "FileSizeMB": 1,
                                                 "Parameters": [{"Name": "drone", "Value": "x"}]}])
        self.torrenti = []
        await self.krug(T + 60)
        self.assertEqual([e.title for e in self.k.poruke.values()], ["✅ Preuzeto", "⏬ Skidalica uživo"])  # prikaz se spustio na dno
        self.assertIn("Usenet", [f.value for f in self.k.poruke[2].fields])
        self.on["skidanje"]["ukljuceno"] = False
        await self.krug(T + 90)
        self.assertEqual([e.title for e in self.k.poruke.values()], ["✅ Preuzeto"])

    def test_popis_navodi_sve(self):
        k = kartice("radarr", [{"vrsta": "stiglo", "naslov": f"Film broj {i:03} s dugim imenom (2026)", "opis": "", "epizode": []} for i in range(200)])
        self.assertEqual(sum(x.description.count("Film broj") for x in k), 200)
        self.assertLessEqual(max(len(x.description) for x in k), 4096)

    def test_uzivo_prikaze_sve(self):
        def popis(n):
            return [{"name": f"Serija.{i:03}.S01E01.1080p.WEB-DL.DDP5.1.H.264-" + "GRUPA" * 9, "progress": .5, "size": 2 * 10**9,
                     "dlspeed": 10**6, "state": "downloading"} for i in range(n)]
        for n, puno in ((16, True), (40, True), (60, True), (400, False)):
            e = kartica_uzivo([("seedbox01", popis(n), 10**6), ("NZBGet", popis(3), 0), ("seedbox02", None, 0), ("seedbox03", [], 0)])
            sve = "\n".join(f.value for f in e.fields)
            self.assertLessEqual(len(e), 6000)
            self.assertLessEqual(len(e.fields), 25)
            self.assertLessEqual(max(len(f.value) for f in e.fields), 1024)
            self.assertEqual("i još" in sve, not puno, n)
            if puno:
                self.assertEqual(sve.count("**Serija."), n + 3)
            self.assertEqual("▰" in sve, n <= 40)
        self.assertEqual(e.fields[0].name, "seedbox01 · 400 · 1,0 MB/s")

    def test_seedbox_nepotpun_popis(self):
        s, t = {}, self.torrent("a")
        novo_na_seedboxu([t], s, T)
        novo_na_seedboxu([], s, T + 60)  # qBittorrent se tek pokreće
        self.assertEqual(novo_na_seedboxu([t], s, T + 120), [])
        self.assertEqual([velicina(x) for x in (900, 5e6, 2.34e12)], ["900 B", "5,0 MB", "2,34 TB"])

    async def test_iskljuceno_ne_pamti(self):
        self.on = {k: {**v, "ukljuceno": False} for k, v in self.on.items()}
        o = self.novi()
        salji = await self.slusa(o)
        self.assertEqual(await salji("router/alarmi", name="x"), 200)
        await o.krug(self.http, T)
        self.assertEqual((self.k.poslano, self.put.exists()), ([], False))


if __name__ == "__main__":
    unittest.main()
