"""Mali HTTP pristup na 127.0.0.1 iz kojeg web sučelje čita stanje bota. Tajne nikad ne izlaze, samo jesu li upisane."""
import asyncio
import logging
import random
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from aiohttp import web

KLJUCEVI = ("DISCORD_TOKEN", "SONARR_API_KEY", "RADARR_API_KEY", "UNIFI_API_KEY", "SEERR_API_KEY")

DODANO_SVAKIH = 600  # popis svih naslova je velik, pa se ne čita češće


RAZDOBLJA = {"1": 1, "3": 3, "7": 7, "30": 30, "sve": None}  # dana unatrag


def prebroji_dodano(naslovi, sada=None):
    """{razdoblje: koliko je naslova dodano}, "sve" je cijeli popis."""
    sada = sada or datetime.now(timezone.utc)
    dodano = [datetime.fromisoformat(x["added"]) for x in naslovi if x.get("added")]
    return {k: len(naslovi) if d is None else sum(1 for v in dodano if v >= sada - timedelta(days=d)) for k, d in RAZDOBLJA.items()}


class Greske(logging.Handler):
    """Zadnja upozorenja, isto upozorenje samo jednom s brojem ponavljanja."""
    def __init__(self):
        super().__init__(logging.WARNING)
        self.zapisi = deque(maxlen=30)

    def emit(self, r):
        if r.name.startswith("discord") and r.levelno < logging.ERROR:
            return  # napomene biblioteke o zvuku i pravima, ne tiču se bota
        tekst = r.getMessage()[:300]
        if r.exc_info and r.exc_info[0]:
            tekst += f": {r.exc_info[0].__name__}"
        for z in self.zapisi:
            if z["tekst"] == tekst:
                z["puta"] += 1
                z["vrijeme"] = time.time()
                return
        self.zapisi.append({"vrijeme": time.time(), "tekst": tekst, "puta": 1})


class Lokalno:
    def __init__(self, pulse, novosti, tajne, greske, port=9101):
        self.pulse, self.novosti, self.tajne, self.greske, self.port = pulse, novosti, tajne, greske, port
        self.pokrenut, self.http, self.kanal_novosti, self.slike = time.time(), None, None, []
        self.zahtjevi = None
        self.dodano, self.dodano_kad, self.dodano_posao = None, 0, None

    async def pokreni(self, http, kanal_novosti):
        self.http, self.kanal_novosti = http, kanal_novosti
        app = web.Application()
        app.add_routes([web.get("/stanje", self.stanje), web.post("/proba", self.proba),
                        web.get("/pozadine", self.pozadine), web.get("/pozadina/{vrsta}/{id:\\d+}", self.pozadina)])
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", self.port).start()

    async def prebroji(self):
        novo = {}
        for vrsta, put, ime in (("radarr", "movie", "movie"), ("sonarr", "series", "tv")):
            adresa, kljuc = self.izvor(vrsta)
            if not (adresa and kljuc):
                continue
            try:
                async with self.http.get(f"{adresa}/api/v3/{put}", headers={"X-Api-Key": kljuc}) as o:
                    o.raise_for_status()
                    novo[ime] = prebroji_dodano(await o.json())
            except Exception as e:
                logging.getLogger("pulse").warning("Brojač dodanih naslova, %s: %s", vrsta, type(e).__name__)
        self.dodano = novo or None

    def dodano_sada(self):
        """Zadnji poznati broj. Čita se u pozadini i samo dok je stranica otvorena, da stranica ne čeka."""
        proslo = time.time() - self.dodano_kad
        if proslo >= DODANO_SVAKIH and (not self.dodano_posao or self.dodano_posao.done()):
            self.dodano_kad = time.time()
            if proslo >= 2 * DODANO_SVAKIH:
                self.dodano = None  # prestaro
            self.dodano_posao = asyncio.create_task(self.prebroji())
        return self.dodano

    async def stanje(self, r):
        return web.json_response({
            "pokrenut": self.pokrenut, "krug": self.pulse.zadnji_krug, "pregled": self.pulse.pregled,
            "pali": sorted(self.pulse.pamcenje.pali), "brojke": {k: v[1] for k, v in self.pulse.pamcenje.kanali.items()},
            "greske": sorted(self.greske.zapisi, key=lambda z: -z["vrijeme"]),
            "dodano": self.dodano_sada(),
            "zatrazeno": self.zahtjevi.p["ukupno"] if self.zahtjevi else None,
            "kljucevi": {k: bool(self.tajne.get(k)) for k in (*KLJUCEVI, *(s["ime"] + "_JELLYFIN_KEY" for s in self.pulse.postavke["server"]))}})

    async def proba(self, r):
        if not self.novosti:
            return web.json_response({"greska": "Kanal za najave nije podešen"}, status=400)
        try:
            n = await self.novosti.kalendar(self.http, await self.kanal_novosti(), proba=True)
        except Exception as e:
            return web.json_response({"greska": f"{type(e).__name__}: {e}"[:300]}, status=502)
        return web.json_response({"naslova": n})

    def izvor(self, vrsta):
        k = (self.novosti.postavke if self.novosti else {}).get("kalendar", {})
        return k.get(vrsta), self.tajne.get(f"{vrsta.upper()}_API_KEY")

    async def pozadine(self, r):
        """Do 24 nasumične slike serija i filmova koje već imaš."""
        if not self.slike:
            for vrsta, put in (("sonarr", "series"), ("radarr", "movie")):
                adresa, kljuc = self.izvor(vrsta)
                if not (adresa and kljuc):
                    continue
                try:
                    async with self.http.get(f"{adresa}/api/v3/{put}", headers={"X-Api-Key": kljuc}) as o:
                        o.raise_for_status()
                        sve = [f"{vrsta}/{x['id']}" for x in await o.json()
                               if any(s.get("coverType") == "fanart" for s in x.get("images", []))]
                    self.slike += random.sample(sve, min(150, len(sve)))
                except Exception as e:
                    logging.getLogger("pulse").warning("Pozadine %s: %s", vrsta, type(e).__name__)
        return web.json_response(random.sample(self.slike, min(24, len(self.slike))))

    async def pozadina(self, r):
        vrsta = r.match_info["vrsta"]
        if vrsta not in ("sonarr", "radarr"):
            raise web.HTTPNotFound()
        adresa, kljuc = self.izvor(vrsta)
        async with self.http.get(f"{adresa}/api/v3/mediacover/{r.match_info['id']}/fanart.jpg",
                                 headers={"X-Api-Key": kljuc or ""}) as o:
            if o.status != 200 or not o.content_type.startswith("image/"):
                raise web.HTTPNotFound()
            return web.Response(body=await o.read(), content_type=o.content_type)
