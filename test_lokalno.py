import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import aiohttp
from aiohttp import web

from lokalno import Lokalno, od_ponedjeljka


class Dodano(unittest.IsolatedAsyncioTestCase):
    def test_tjedan_pocinje_u_ponedjeljak(self):
        utc = lambda *d: datetime(*d).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # lokalno vrijeme, kako ga pišu Radarr i Sonarr
        naslovi = [{"added": utc(2026, 12, 20, 23, 59)}, {"added": utc(2026, 12, 21, 0, 0)}, {"added": utc(2026, 12, 26, 9, 0)}, {}]
        self.assertEqual(od_ponedjeljka(naslovi, datetime(2026, 12, 26, 15)), 2)
        self.assertEqual(od_ponedjeljka(naslovi, datetime(2026, 12, 27, 23, 59)), 2)
        self.assertEqual(od_ponedjeljka(naslovi, datetime(2026, 12, 28, 0, 1)), 0)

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
        self.assertIsNone(self.l.dodano_tjedan())
        await self.l.dodano_posao
        self.assertEqual(self.l.dodano_tjedan(), {"movie": 1, "tv": 1})
        self.assertEqual(self.upita, [("/api/v3/movie", "r"), ("/api/v3/series", "s")])
        self.l.dodano_kad -= 601
        self.assertEqual(self.l.dodano_tjedan(), {"movie": 1, "tv": 1})  # stari broj dok novi ne stigne
        await self.l.dodano_posao
        self.assertEqual(len(self.upita), 4)
        self.l.dodano_kad -= 5000
        self.assertIsNone(self.l.dodano_tjedan())
        await self.l.dodano_posao

    async def test_kvar_i_bez_kljuca(self):
        self.kvar = True
        with self.assertLogs("pulse", "WARNING"):
            await self.l.prebroji()
        self.assertEqual(self.l.dodano, {"movie": 1})
        self.l.tajne = {}
        await self.l.prebroji()
        self.assertIsNone(self.l.dodano)


if __name__ == "__main__":
    unittest.main()
