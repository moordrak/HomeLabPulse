"""Web sučelje za Homelab Pulse. Radi kao zaseban korisnik bez prava na tajne: nove ključeve samo preda sustavu."""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import quote

import aiohttp
import segno
from aiohttp import web

import postavke as pst
from novosti import citaj_rss

log = logging.getLogger("web")
OVDJE = Path(__file__).parent
KLJUC = re.compile(r"DISCORD_TOKEN|(SONARR|RADARR|UNIFI|SEERR)_API_KEY|[A-Za-z0-9_]{1,20}_JELLYFIN_KEY")
TRAJANJE = 7 * 86400  # i prijava i zapamćeni uređaj: najkasnije nakon 7 dana opet treba kod
KOLACIC, UREDAJ = "pulse", "pulse_uredaj"
SIGURNOST = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}


def sazetak(lozinka, sol):
    return hashlib.scrypt(lozinka.encode(), salt=bytes.fromhex(sol), n=2**14, r=8, p=1).hex()


def kod_za(tajna, korak):
    """Šesteroznamenkasti kod za jedan korak od 30 sekundi (RFC 6238), kakav računa i Google Authenticator."""
    d = hmac.digest(base64.b32decode(tajna), korak.to_bytes(8, "big"), "sha1")
    o = d[-1] & 15
    return f"{(int.from_bytes(d[o:o + 4], 'big') & 0x7fffffff) % 10**6:06}"


def zapisi(putanja, tekst, prava=0o644):
    tmp = putanja.with_name(putanja.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, prava)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(tekst)
    tmp.replace(putanja)


class Sucelje:
    def __init__(self, mapa, bot="http://127.0.0.1:9101", dopusteni=None, siguran=True):
        self.mapa, self.bot, self.dopusteni, self.siguran = Path(mapa), bot, dopusteni, siguran
        self.postavke, self.lozinka = self.mapa / "postavke.json", self.mapa / "lozinka.json"
        self.povijest = self.mapa / "povijest"
        self.povijest.mkdir(exist_ok=True)
        self.sesije, self.promasaji = {}, []
        self.zadnji_korak, self.novi = 0, None  # iskorišten kod ne vrijedi drugi put; novi = povezivanje u tijeku
        self.brava = asyncio.Lock()

    def aplikacija(self):
        app = web.Application(middlewares=[self.straza], client_max_size=300_000)
        app.add_routes([
            web.get("/", self.stranica), web.get("/app.js", self.stranica), web.get("/stil.css", self.stranica),
            web.get("/api/ja", self.ja), web.post("/api/prijava", self.prijava), web.post("/api/odjava", self.odjava),
            web.post("/api/dvokorak", self.dvokorak), web.post("/api/dvokorak/potvrdi", self.dvokorak_potvrdi),
            web.get("/api/stanje", self.stanje), web.get("/api/postavke", self.daj), web.post("/api/postavke", self.spremi),
            web.post("/api/vrati", self.vrati), web.post("/api/pokreni", self.ponovno), web.post("/api/proba", self.proba),
            web.post("/api/provjeri", self.provjeri), web.post("/api/kljuc", self.kljuc),
            web.get("/api/pozadine", self.proslijedi), web.get("/api/pozadina/{vrsta:sonarr|radarr}/{id:\\d+}", self.proslijedi)])
        app.cleanup_ctx.append(self.klijent)
        return app

    async def klijent(self, app):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as self.http:
            yield

    @web.middleware
    async def straza(self, r, handler):
        try:
            if self.dopusteni and r.remote not in self.dopusteni:
                raise web.HTTPForbidden(text="Otvori preko https adrese")
            if r.method == "POST" and r.headers.get("X-Pulse") != "1":
                raise web.HTTPForbidden(text="Zahtjev nije s ove stranice")
            if r.path.startswith("/api/") and r.path not in ("/api/ja", "/api/prijava") and not self.prijavljen(r):
                raise web.HTTPUnauthorized(text="Prijavi se")
            o = await handler(r)
        except web.HTTPException as e:
            if not r.path.startswith("/api/"):
                e.headers.update(SIGURNOST)
                raise
            o = web.json_response({"greska": e.text}, status=e.status)
        except pst.Greska as e:
            o = web.json_response({"greska": str(e)}, status=400)
        o.headers.update(SIGURNOST)
        if not r.path.startswith("/api/pozadina/"):
            o.headers["Cache-Control"] = "no-store"
        return o

    def sesija(self, r):
        return hashlib.sha256(r.cookies.get(KOLACIC, "").encode()).hexdigest()

    def prijavljen(self, r):
        return self.sesije.get(self.sesija(r), 0) > time.time()

    def racun(self):
        return json.loads(self.lozinka.read_text(encoding="utf-8")) if self.lozinka.exists() else {}

    async def stranica(self, r):
        ime = {"/": "index.html"}.get(r.path, r.path[1:])
        return web.FileResponse(OVDJE / "web" / ime)

    async def ja(self, r):
        z = self.racun()
        return web.json_response({"prijavljen": self.prijavljen(r), "lozinka": bool(z), "korisnik": "korisnik" in z, "kod": "totp" in z,
                                  "zapamcen": self.zapamcen_do(r, z) > 0})

    async def tijelo(self, r):
        try:
            t = await r.json()
        except ValueError:
            t = None
        if not isinstance(t, dict):
            raise pst.Greska("Zahtjev nije u dobrom obliku")
        return t

    def kod_vrijedi(self, tajna, kod):
        """Prihvaća i susjedni korak zbog razlike u satovima."""
        kod, sada = re.sub(r"\D", "", str(kod))[:10], int(time.time() // 30)
        for korak in (sada - 1, sada, sada + 1):
            if korak > self.zadnji_korak and hmac.compare_digest(kod_za(tajna, korak), kod):
                self.zadnji_korak = korak
                return True
        return False

    def pokusaj(self):
        self.promasaji = [t for t in self.promasaji if t > time.time() - 300]
        if len(self.promasaji) >= 8:
            raise web.HTTPTooManyRequests(text="Previše pokušaja. Pričekaj pet minuta.")
        self.promasaji.append(time.time())  # broji se odmah, pa istodobni pokušaji ne prolaze pokraj ograničenja

    def potpis_uredaja(self, z, do):
        """Ovisi o lozinci, imenu i tajni mobitela, pa promjena bilo čega od toga zaboravlja sve uređaje."""
        kljuc = f"{z['totp']}:{z['sazetak']}:{z['korisnik']}".encode()
        return hmac.new(kljuc, f"uredaj:{do}".encode(), "sha256").hexdigest()

    def zapamcen_do(self, r, z):
        """Do kada ovaj preglednik ulazi bez koda, ili 0."""
        do, _, potpis = r.cookies.get(UREDAJ, "").partition(".")
        if "totp" not in z or not re.fullmatch(r"[0-9]{1,12}", do) or not re.fullmatch(r"[0-9a-f]{64}", potpis):
            return 0
        return int(do) if int(do) > time.time() and hmac.compare_digest(self.potpis_uredaja(z, do), potpis) else 0

    async def podaci_tocni(self, z, t, i_ime=True, bez_koda=False):
        """Ne kaže što je krivo, da se lozinka ne može pogađati bez koda."""
        self.pokusaj()
        dobra = hmac.compare_digest(await asyncio.to_thread(sazetak, str(t.get("lozinka", ""))[:200], z["sol"]), z["sazetak"])
        ime = not i_ime or "korisnik" not in z or hmac.compare_digest(
            str(t.get("korisnik", "")).strip().casefold().encode(), z["korisnik"].casefold().encode())
        if dobra and ime and ("totp" not in z or bez_koda or self.kod_vrijedi(z["totp"], t.get("kod", ""))):
            self.promasaji.clear()
            return True
        return False

    async def dvokorak(self, r):
        """Prvi korak povezivanja mobitela: provjeri tko traži i pokaži sliku za skeniranje. Ništa se još ne mijenja."""
        t, z = await self.tijelo(r), self.racun()
        ime = str(t.get("korisnik", "")).strip()
        if not re.fullmatch(r"[\w.@-]{3,40}", ime):
            raise pst.Greska("Korisničko ime: 3 do 40 slova ili brojki, bez razmaka")
        if not await self.podaci_tocni(z, t, False):
            raise pst.Greska("Lozinka ili sadašnji kod nije točan" if "totp" in z else "Lozinka nije točna")
        tajna = base64.b32encode(secrets.token_bytes(20)).decode()
        self.novi = {"korisnik": ime, "totp": tajna, "sesija": self.sesija(r), "do": time.time() + 600}
        qr = segno.make(f"otpauth://totp/Homelab%20Pulse:{quote(ime)}?secret={tajna}&issuer=Homelab%20Pulse", error="m", micro=False)
        return web.json_response({"slika": qr.svg_data_uri(scale=6, border=3, dark="#000", light="#fff"), "tajna": tajna})

    async def dvokorak_potvrdi(self, r):
        n = self.novi
        if not n or n["sesija"] != self.sesija(r) or n["do"] < time.time():
            raise pst.Greska("Povezivanje je isteklo, kreni ispočetka")
        self.pokusaj()
        if not self.kod_vrijedi(n["totp"], (await self.tijelo(r)).get("kod", "")):
            raise pst.Greska("Kod nije točan. Provjeri i je li sat na mobitelu točan.")
        self.promasaji.clear()
        zapisi(self.lozinka, json.dumps({**self.racun(), "korisnik": n["korisnik"], "totp": n["totp"]}), 0o600)
        self.novi = None
        self.sesije = {k: v for k, v in self.sesije.items() if k == n["sesija"]}  # ostali se uređaji prijavljuju ispočetka
        return web.json_response({"ok": True})

    async def prijava(self, r):
        t, z = await self.tijelo(r), self.racun()
        if not z:
            raise pst.Greska("Lozinka još nije postavljena")
        do = self.zapamcen_do(r, z)
        if not await self.podaci_tocni(z, t, bez_koda=do > 0):
            raise web.HTTPUnauthorized(text="Podaci za prijavu nisu točni")
        self.sesije = {k: v for k, v in self.sesije.items() if v > time.time()}
        token, kraj = secrets.token_urlsafe(32), do or int(time.time()) + TRAJANJE
        self.sesije[hashlib.sha256(token.encode()).hexdigest()] = kraj
        o = web.json_response({"ok": True})
        kolacic = {"max_age": kraj - int(time.time()), "httponly": True, "secure": self.siguran, "samesite": "Strict"}
        o.set_cookie(KOLACIC, token, **kolacic)
        if not do and "totp" in z and t.get("zapamti") is True:
            o.set_cookie(UREDAJ, f"{kraj}.{self.potpis_uredaja(z, kraj)}", **kolacic)
        return o

    async def odjava(self, r):
        self.sesije.pop(self.sesija(r), None)
        o = web.json_response({"ok": True})
        o.del_cookie(KOLACIC)
        return o

    async def stanje(self, r):
        try:
            async with self.http.get(self.bot + "/stanje", timeout=aiohttp.ClientTimeout(total=4)) as o:
                d = await o.json()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return web.json_response({"bot": False, "povijest": len(self.verzije())})
        return web.json_response({"bot": True, "sada": time.time(), "povijest": len(self.verzije()), **d})

    def verzije(self):
        return sorted(self.povijest.glob("*.json"))

    async def daj(self, r):
        return web.json_response({"postavke": pst.provjeri(pst.ucitaj(self.postavke)),
                                  "ponuda": json.loads((OVDJE / "izvori.json").read_text(encoding="utf-8"))})

    def primijeni(self):
        zapisi(self.mapa / "zahtjev", str(time.time()))

    async def spremi(self, r):
        nove = pst.provjeri(await self.tijelo(r))
        async with self.brava:
            stare = self.postavke.read_text(encoding="utf-8")
            if json.loads(stare) != nove:
                zapisi(self.povijest / f"{time.time_ns()}.json", stare)
                for v in self.verzije()[:-20]:
                    v.unlink()
                zapisi(self.postavke, json.dumps(nove, ensure_ascii=False, indent=2))
                self.primijeni()
        return web.json_response({"ok": True})

    async def vrati(self, r):
        async with self.brava:
            if not (v := self.verzije()):
                raise pst.Greska("Nema ranijih postavki")
            stare = pst.provjeri(pst.ucitaj(v[-1]))
            zapisi(self.postavke, json.dumps(stare, ensure_ascii=False, indent=2))
            v[-1].unlink()
            self.primijeni()
        return web.json_response({"ok": True})

    async def ponovno(self, r):
        self.primijeni()
        return web.json_response({"ok": True})

    async def proba(self, r):
        try:
            async with self.http.post(self.bot + "/proba", timeout=aiohttp.ClientTimeout(total=60)) as o:
                return web.json_response(await o.json(), status=o.status)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise web.HTTPBadGateway(text="Bot ne odgovara") from None

    async def provjeri(self, r):
        """Isproba adresu iz obrasca: RSS izvor vraća naslove, usluga samo radi li."""
        t = await self.tijelo(r)
        adresa = pst._adresa(t.get("adresa"), "Adresa")
        try:
            async with self.http.get(adresa, headers={"User-Agent": "Mozilla/5.0 (compatible; RSS)"},
                                     timeout=aiohttp.ClientTimeout(total=12)) as o:
                if o.status != 200:
                    raise pst.Greska(f"Adresa odgovara greškom {o.status}")
                sirovo = b""
                async for dio in o.content.iter_chunked(65536):
                    sirovo += dio
                    if len(sirovo) > 3_000_000:
                        raise pst.Greska("Odgovor je prevelik")
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            if isinstance(e, pst.Greska):
                raise
            raise pst.Greska("Adresa ne odgovara") from None
        if t.get("vrsta") == "rss":
            try:
                clanci = citaj_rss(sirovo)
            except Exception:
                clanci = []
            if not clanci:
                raise pst.Greska("Na toj adresi nema RSS članaka")
            return web.json_response({"naslovi": [c[1] for c in clanci[:3]]})
        try:
            json.loads(sirovo)
        except ValueError:
            raise pst.Greska("Adresa radi, ali ne vraća JSON pa je bot ne može pratiti") from None
        return web.json_response({"ok": True})

    async def kljuc(self, r):
        t = await self.tijelo(r)
        ime, v = t.get("ime"), t.get("vrijednost")
        if not isinstance(ime, str) or not KLJUC.fullmatch(ime) or not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9._+/=-]{20,120}", v):
            raise pst.Greska("Ključ nije u dobrom obliku")
        if greska := await self.isprobaj(ime, v):
            raise pst.Greska(greska)
        async with self.brava:
            zapisi(self.mapa / "kljuc.novi", f"{ime}={v}\n", 0o600)
            self.primijeni()
        return web.json_response({"ok": True})

    async def isprobaj(self, ime, v):
        p = pst.provjeri(pst.ucitaj(self.postavke))
        if ime == "DISCORD_TOKEN":
            url, z = "https://discord.com/api/v10/users/@me", {"Authorization": "Bot " + v}
        elif ime in ("SONARR_API_KEY", "RADARR_API_KEY"):
            url, z = p["novosti"]["kalendar"][ime.split("_")[0].lower()] + "/api/v3/system/status", {"X-Api-Key": v}
        elif ime == "SEERR_API_KEY":
            url, z = p["zahtjevi"]["seerr"].rstrip("/") + "/api/v1/auth/me", {"X-Api-Key": v}
        elif ime == "UNIFI_API_KEY":
            url, z = f"https://{p['obavijesti']['router']}/proxy/network/integration/v1/sites", {"X-API-KEY": v}
        else:
            s = next((s for s in p["server"] if s["ime"] == ime.removesuffix("_JELLYFIN_KEY")), None)
            if not s:
                return "Taj server nije u postavkama"
            url, z = s["jellyfin"].rstrip("/") + "/Users", {"Authorization": f'MediaBrowser Token="{v}"'}
        try:
            async with self.http.get(url, headers=z, timeout=aiohttp.ClientTimeout(total=10), allow_redirects=False,
                                     ssl=ime != "UNIFI_API_KEY") as o:
                return None if o.status == 200 else "Ključ nije prihvaćen. Ništa nije promijenjeno."
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return "Servis ne odgovara, pa ključ ne mogu provjeriti. Ništa nije promijenjeno."

    async def proslijedi(self, r):
        try:
            async with self.http.get(self.bot + r.path.removeprefix("/api")) as o:
                if o.status != 200:
                    raise web.HTTPNotFound()
                o2 = web.Response(body=await o.read(), content_type=o.content_type)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise web.HTTPNotFound() from None
        if "/pozadina/" in r.path:
            o2.headers["Cache-Control"] = "private, max-age=86400"
        return o2


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    s = Sucelje(os.environ["PULSE_WEB_MAPA"], dopusteni=set(os.environ["PULSE_WEB_DOPUSTENI"].split(",")))
    web.run_app(s.aplikacija(), host=os.environ["PULSE_WEB_HOST"], port=8080, access_log=None, print=None)


if __name__ == "__main__":
    main()
