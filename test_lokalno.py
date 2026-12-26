import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import aiohttp
from aiohttp import web

from lokalno import Lokalno, prebroji_dodano

BROJ = {"1": 1, "3": 1, "7": 1, "30": 2, "sve": 2}


class Dodano(unittest.IsolatedAsyncioTestCase):
    def test_razdoblja(self):
        sada = datetime(2026, 12, 26, 15, tzinfo=timezone.utc)
        prije = lambda **k: {"added": (sada - timedelta(**k)).strftime("%Y-%m-%dT%H:%M:%SZ")}  # kako ga pišu Radarr i Sonarr
        naslovi = [prije(hours=1), prije(hours=24), prije(hours=25), prije(days=6), prije(days=29), prije(days=31), {}]
        self.assertEqual(prebroji_dodano(naslovi, sada), {"1": 2, "3": 3, "7": 4, "30": 5, "sve": 7})
        self.assertEqual(prebroji_dodano([], sada), dict.fromkeys(("1", "3", "7", "30", "sve"), 0))

    async def asyncSetUp(self):
        self.upita, self.kvar = [], False

        async def popis(r):
            self.upita.append((r.path, r.headers["X-Api-Key"]))
            if self.kvar and "series" in r.path:
                raise web.HTTPInternalServerError()
            sada = datetime.now(timezone.utc)
            return web.json_response([{"added": sada.isoformat()}, {"added": (sada - timedelta(days=8)).isoformat()}])
        app = web.Application()
        app.add_routes([web.get("/api/v3/{sto:movie|series}", popis)])
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        s = web.TCPSite(runner, "127.0.0.1", 0)
        await s.start()
        adresa = "http://127.0.0.1:%d" % s._server.sockets[0].getsockname()[1]
        novosti = SimpleNamespace(postavke={"kalendar": {"sonarr": adresa, "radarr": adresa}})
        self.l = Lokalno(None, novosti, {"SONARR_API_KEY": "s", "RADARR_API_KEY": "r"}, None)
        self.l.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.l.http.close)

    async def test_cita_u_pozadini_i_ne_precesto(self):
        self.assertIsNone(self.l.dodano_sada())
        await self.l.dodano_posao
        self.assertEqual(self.l.dodano_sada(), {"movie": BROJ, "tv": BROJ})
        self.assertEqual(self.upita, [("/api/v3/movie", "r"), ("/api/v3/series", "s")])
        self.l.dodano_kad -= 601
        self.assertEqual(self.l.dodano_sada(), {"movie": BROJ, "tv": BROJ})  # stari broj dok novi ne stigne
        await self.l.dodano_posao
        self.assertEqual(len(self.upita), 4)
        self.l.dodano_kad -= 5000
        self.assertIsNone(self.l.dodano_sada())
        await self.l.dodano_posao

    async def test_kvar_i_bez_kljuca(self):
        self.kvar = True
        with self.assertLogs("pulse", "WARNING"):
            await self.l.prebroji()
        self.assertEqual(self.l.dodano, {"movie": BROJ})
        self.l.tajne = {}
        await self.l.prebroji()
        self.assertIsNone(self.l.dodano)


if __name__ == "__main__":
    unittest.main()
