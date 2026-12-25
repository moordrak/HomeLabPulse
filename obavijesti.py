"""Alarmi i prijetnje koje šalje router, zapela preuzimanja, poruke Sonarra i Radarra
i što seedboxovi (qBittorrent) i NZBGet upravo skidaju i što su preuzeli."""
import asyncio
import collections
import ipaddress
import json
import logging
import re
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit

import discord
from aiohttp import web

from novosti import rasponi, u_poruke

log = logging.getLogger("obavijesti")
ZASTOJ_SVAKIH = 600
PRIMA = 9102      # ovamo šalju Webhook: /sonarr, /radarr, /router/alarmi, /router/prijetnje
SKUPLJAJ = 90     # sekundi: epizode koje stignu jedna za drugom idu u istu poruku
DOGADAJI = {"SeriesAdd": "dodano", "MovieAdded": "dodano", "SeriesDelete": "obrisano", "MovieDelete": "obrisano",
            "ManualInteractionRequired": "rucno", "Health": "problem", "HealthRestored": "problem",
            "ApplicationUpdate": "verzija", "Grab": "preuzima", "Download": "stiglo", "Rename": "preimenovano",
            "EpisodeFileDelete": "datoteka", "MovieFileDelete": "datoteka", "Test": "proba"}
IZGLED = {"dodano": ("➕", "dodano", 0x3498DB), "obrisano": ("🗑️", "obrisano", 0x95A5A6),
          "rucno": ("✋", "treba tvoja ruka", 0xE67E22), "problem": ("⚠️", "problem", 0xE74C3C),
          "verzija": ("⬆️", "nova verzija", 0x9B59B6), "preuzima": ("⏬", "preuzimanje počelo", 0x3498DB),
          "stiglo": ("✅", "stiglo", 0x2ECC71), "preimenovano": ("✏️", "preimenovano", 0x95A5A6),
          "datoteka": ("🗑️", "obrisana datoteka", 0x95A5A6), "proba": ("🔌", "veza s Pulseom radi", 0x2ECC71)}


def cisto(t, najvise=1000):
    return discord.utils.escape_markdown(" ".join(str(t or "").split()))[:najvise]


def izravnaj(d, najvise=60):
    """Sve jednostavne vrijednosti iz poruke routera kao {ključ: tekst}, ma kako bile ugniježđene."""
    van, red = {}, [("", d)]
    while red and len(van) < najvise:
        k, v = red.pop(0)
        if isinstance(v, dict):
            red += list(v.items())
        elif isinstance(v, list):
            red += [(k, x) for x in v]
        elif isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip():
            van.setdefault(str(k)[:60], str(v)[:200])
    return van


def prvi(vise, *dijelovi):
    """Prva vrijednost čiji ključ završava nekim od zadanih naziva."""
    return next((v for d in dijelovi for k, v in vise.items() if k.lower().endswith(d)), None)


def nazivi(tekst):
    """„adresa ili port = naziv, ...“ kao {adresa ili port malim slovima: naziv}."""
    return {k.strip().casefold(): v.strip() for k, _, v in (x.partition("=") for x in tekst.split(",")) if k.strip() and v.strip()}


def ime_adrese(ip):
    """Ime iz DNS-a ili None; za privatne adrese bez domene."""
    try:
        a = ipaddress.ip_address(ip)
        ime = socket.gethostbyaddr(str(a))[0]
        return ime.split(".")[0] if a.is_private else ime
    except (OSError, ValueError):
        return None


async def imena_adresa(adrese):
    async def jedno(ip):
        try:
            return await asyncio.wait_for(asyncio.to_thread(ime_adrese, ip), 5)
        except TimeoutError:
            return None
    adrese = list(adrese)
    return {ip: ime for ip, ime in zip(adrese, await asyncio.gather(*(jedno(a) for a in adrese))) if ime and ime != ip}


def tko_kome(p):
    m = re.search(r"from (.+?) to (.+?) has been", p.get("message", ""))
    return (m[1], m[2]) if m else None


def sazetak_prijetnji(poruke, imena=None):
    """Jedna kartica za sve prijetnje; isti izvor, cilj i vrsta idu u istu stavku."""
    imena, stavke = imena or {}, collections.Counter()

    def s_imenom(x):
        return f"**{cisto(imena[x], 80)}** ({cisto(x, 60)})" if x in imena else f"**{cisto(x, 80)}**"
    for p in poruke:
        par, vise = tko_kome(p), p.get("vise") or {}
        tekst = f"{s_imenom(par[0])} → {s_imenom(par[1])}" if par else cisto(p.get("message") or p.get("title"), 200)
        port = prvi(vise, "dpt", "dstport", "destinationport", "dst_port")
        opis = [cisto(x, 120) for x in (prvi(vise, "signature", "signaturename"), prvi(vise, "policyname"),
                                        port and f"port {port}", prvi(vise, "srcregion", "srccountry", "sourcecountry")) if x]
        blok = "block" in (p.get("title", "") + p.get("message", "")).lower()
        stavke[("" if blok else "⚠️ NIJE blokirano: ") + tekst, "\n↳ " + " · ".join(opis) if opis else ""] += 1
    popis, duljina = [], 0
    poredano = sorted(stavke.items(), key=lambda x: (not x[0][0].startswith("⚠️"), -x[1]))
    for (tekst, opis), n in poredano:
        red = tekst + (f" ({n}×)" if n > 1 else "") + opis
        if len(popis) == 15 or duljina + len(red) > 3900:
            popis.append(f"… i još {len(poredano) - len(popis)}")
            break
        popis.append(red)
        duljina += len(red) + 1
    lose = any(t.startswith("⚠️") for t, _ in stavke)
    return discord.Embed(title=f"🛡️ Prijetnje na routeru: {len(poruke)}", description="\n".join(popis),
                         colour=0xE74C3C if lose else 0x95A5A6)


def zapelo(red, prije, sada, sati):
    """(novo stanje, [(ime, razlog)] za dojavu). Cijela sezona u redu ima više stavki s istim downloadId."""
    stanje, javi = {}, []
    for q in red:
        k = q.get("downloadId") or f"q{q.get('id')}"
        if k in stanje:
            continue
        poruke = [m for s in q.get("statusMessages") or [] for m in s.get("messages") or []]
        greska = q.get("trackedDownloadStatus") in ("warning", "error") or q.get("status") in ("warning", "failed")
        if not greska and q.get("status") != "downloading":
            continue  # u redu, pauzirano ili dovršeno
        ostalo, staro = q.get("sizeleft"), prije.get(k)
        z = dict(staro) if staro and (greska == staro["greska"]) and (greska or ostalo == staro["ostalo"]) \
            else {"od": sada, "javljeno": bool(staro and staro["javljeno"] and greska)}
        z.update(ostalo=ostalo, greska=greska)
        if not z["javljeno"] and sada - z["od"] >= sati * 3600:
            javi.append((k, q.get("title") or "?", q.get("errorMessage") or (poruke[0] if poruke else "")
                         or ("upozorenje bez opisa" if greska else "preuzimanje se ne miče")))
        stanje[k] = z
    return stanje, javi


def velicina(b):
    for j in ("B", "KB", "MB", "GB"):
        if b < 1000:
            return f"{b:.0f} {j}" if j in ("B", "KB") else f"{b:.1f} {j}".replace(".", ",")
        b /= 1000
    return f"{b:.2f} TB".replace(".", ",")


def novo_na_seedboxu(torrenti, stanje, sada):
    """[("krenulo" ili "gotovo", torrent)]. Pri prvom čitanju sve zatečeno se samo zapamti.
    stanje = {"krenulo": {hash: sat}, "gotovo": {hash: sat}}, sat je zadnji put kad je torrent viđen."""
    prvi, sat, javi = not stanje, int(sada // 3600), []
    for vrsta in ("krenulo", "gotovo"):
        zna = stanje.setdefault(vrsta, {})
        for t in torrenti:
            gotov = t["progress"] >= 1 and t.get("completion_on", 0) > 0
            if t["size"] <= 0 or (vrsta == "gotovo" and not gotov):
                continue  # magnet još ne zna što skida
            if t["hash"] not in zna and not prvi:
                kad = t["completion_on"] if vrsta == "gotovo" else t["added_on"]
                # dodan s već postojećim datotekama (premještanje, provjera) nije preuzimanje
                skida = t.get("downloaded", 0) >= t["size"] / 2 if vrsta == "gotovo" else not gotov
                if skida and sada - kad < 86400:
                    javi.append((vrsta, t))
                    continue  # upiši tek kad poruka ode
            zna[t["hash"]] = sat
        for h in [h for h, v in zna.items() if sat - v > 48]:
            del zna[h]  # qBittorrent pri pokretanju nakratko vrati nepotpun popis, zato ne briši odmah
    return javi


STANJA = {"downloading": "", "forcedDL": "", "stalledDL": "čeka izvore", "metaDL": "traži popis datoteka",
          "forcedMetaDL": "traži popis datoteka", "queuedDL": "u redu čekanja", "pausedDL": "pauzirano", "stoppedDL": "pauzirano",
          "checkingDL": "provjera", "checkingResumeData": "provjera", "error": "⚠️ greška", "missingFiles": "⚠️ nedostaju datoteke",
          "DOWNLOADING": "", "QUEUED": "u redu čekanja", "PAUSED": "pauzirano", "FETCHING": "dohvaća NZB"}


def trajanje(s):
    if s < 3600:
        return f"{max(1, round(s / 60))} min"
    return f"{int(s // 3600)} h {int(s % 3600 // 60)} min" if s < 86400 else "više od dana"


def redak_uzivo(t, kratko=False):
    puno = min(10, int(t["progress"] * 10))
    stanje = STANJA.get(t["state"], "raspakiravanje i provjera" if t["state"].isupper() else t["state"])
    brzina, ostalo = t.get("dlspeed") or 0, t["size"] * (1 - t["progress"])
    dijelovi = [f"{int(t['progress'] * 100)} %", velicina(t["size"]) if t["size"] > 0 else "", stanje]
    if brzina > 0 and t["size"] > 0:
        dijelovi += [f"{velicina(brzina)}/s", f"još {trajanje(ostalo / brzina)}"]
    if kratko:
        return f"**{cisto(t['name'], 40)}** " + " · ".join(x for x in (dijelovi[0], stanje, *dijelovi[4:]) if x)
    return f"**{cisto(t['name'], 70)}**\n{'▰' * puno}{'▱' * (10 - puno)} " + " · ".join(x for x in dijelovi if x)


def kartica_uzivo(izvori):
    """izvori = [(ime, popis u tijeku ili None ako ne odgovara, ukupna brzina)]
    Prikazuje sve. Discord prima najviše 6000 znakova u poruci, pa dugačak popis ide u kratke retke, a tek ono što ni tako ne stane u „i još“."""
    najvise = max((len(p) for _, p, _ in izvori if p), default=0)
    for kratko, koliko in ((False, najvise), *((True, n) for n in range(najvise, 0, -1))):
        e = slozi_uzivo(izvori, kratko, koliko)
        if len(e) <= 5800 and len(e.fields) <= 25:
            break
    return e


def slozi_uzivo(izvori, kratko, koliko):
    e = discord.Embed(title="⏬ Skidalica uživo", colour=0x3498DB)
    miruje = [ime for ime, p, _ in izvori if p == []]
    for ime, popis, brzina in izvori:
        if popis is None:
            e.add_field(name=ime, value="🔴 ne odgovara", inline=False)
        elif popis:
            popis = sorted(popis, key=lambda t: (-(t.get("dlspeed") or 0), -t["progress"]))
            redci = [redak_uzivo(t, kratko) for t in popis[:koliko]] + ([f"… i još {len(popis) - koliko}"] if len(popis) > koliko else [])
            dijelovi = [redci[0]]
            for r in redci[1:]:  # jedno polje prima najviše 1024 znaka
                if len(dijelovi[-1]) + len(r) < 1000:
                    dijelovi[-1] += "\n" + r
                else:
                    dijelovi.append(r)
            for i, d in enumerate(dijelovi):
                e.add_field(name="\u200b" if i else ime + (f" · {len(popis)}" if len(popis) > 1 else "") + (f" · {velicina(brzina)}/s" if brzina else ""),
                            value=d, inline=False)
    if miruje:
        e.description = ("Trenutačno se ništa ne skida." if len(miruje) == len(izvori) else "") or None
        e.set_footer(text="Miruje: " + ", ".join(miruje))
    return e


def kartica_torrenta(vrsta, seedbox, t, datoteka):
    domacin = urlsplit(t.get("tracker") or "").hostname  # nikad cijela adresa, u njoj je osobni ključ
    tracker = " · ".join(x for x in (t.get("tags"), domacin) if x) or "nepoznat"
    naslov, boja = (("⏬ Skidanje počelo", "preuzima") if vrsta == "krenulo" else ("❌ Nije uspjelo", "problem") if t.get("greska")
                    else ("✅ Preuzeto", "stiglo"))
    e = discord.Embed(title=naslov, description=f"**{cisto(t['name'], 300)}**", colour=IZGLED[boja][2])
    for ime, v, uz in (("Veličina", velicina(t["size"]), True), ("Datoteka", str(datoteka or "?"), True),
                       ("Kategorija", t.get("category") or "bez kategorije", True),
                       ("Tracker", "Usenet" if t.get("usenet") else tracker, True),
                       ("Skinuo", seedbox, True), ("Mapa", t.get("save_path") or "?", False)):
        e.add_field(name=ime, value=cisto(v, 300), inline=uz)
    return e


def procitaj(d):
    """Iz poruke Sonarra ili Radarra samo ono što treba za Discord; None ako vrsta nije poznata."""
    vrsta = DOGADAJI.get(d.get("eventType"))
    if not vrsta:
        return None
    n = d.get("series") or d.get("movie") or {}
    naslov = (n.get("title") or "") + (f" ({n['year']})" if n.get("year") else "")
    z = {"vrsta": vrsta, "naslov": naslov, "opis": "", "epizode": []}
    if vrsta == "problem":
        z["naslov"] = "Riješeno" if d["eventType"] == "HealthRestored" else ""
        z["opis"] = d.get("message") or ""
    elif vrsta == "verzija":
        z["opis"] = f"{d.get('previousVersion', '?')} → {d.get('newVersion', '?')}"
    elif vrsta == "rucno":
        poruke = [m for s in d.get("downloadStatusMessages") or [] for m in s.get("messages") or []]
        z["naslov"] = naslov or (d.get("downloadInfo") or {}).get("title") or "Preuzimanje"
        z["opis"] = poruke[0] if poruke else "otvori Activity → Queue"
    elif vrsta == "obrisano" and d.get("deletedFiles"):
        z["opis"] = "zajedno s datotekama"
    elif vrsta == "stiglo" and d.get("isUpgrade"):
        z["opis"] = "bolja kopija"
    if vrsta in ("preuzima", "stiglo", "datoteka"):
        z["epizode"] = [[e.get("seasonNumber", 0), e.get("episodeNumber", 0)] for e in d.get("episodes") or []]
    return z


def kartice(ime, dogadaji):
    """Po jedna kartica za svaku vrstu; isti naslov i sezona u istom retku."""
    izlaz = []
    for vrsta in dict.fromkeys(z["vrsta"] for z in dogadaji):
        redci = {}
        for z in dogadaji:
            if z["vrsta"] == vrsta:
                for sezona in sorted({s for s, _ in z["epizode"]}) or [None]:
                    redci.setdefault((z["naslov"], z["opis"], sezona), set()).update(e for s, e in z["epizode"] if s == sezona)
        popis = []
        for (naslov, opis, sezona), ep in redci.items():
            dijelovi = [f"**{cisto(naslov, 150)}**" if naslov else "",
                        f"sezona {sezona}, {'epizoda' if len(ep) == 1 else 'epizode'} {rasponi(ep)}" if ep else "", cisto(opis, 300)]
            popis.append(" · ".join(x for x in dijelovi if x))
        znak, tekst, boja = IZGLED[vrsta]
        dijelovi = [""]
        for x in filter(None, popis):  # opis kartice prima 4096 znakova, ostatak ide u iduću
            if len(dijelovi[-1]) + len(x) > 4000:
                dijelovi.append("")
            dijelovi[-1] += ("\n" if dijelovi[-1] else "") + x
        izlaz += [discord.Embed(title=f"{znak} {ime.capitalize()}: {tekst}", description=o or None, colour=boja) for o in dijelovi]
    return izlaz


class Obavijesti:
    def __init__(self, postavke, kalendar, tajne, putanja, dohvati):
        self.postavke, self.kalendar, self.tajne, self.dohvati = postavke, kalendar, tajne, dohvati
        self.putanja, self.zastoj_zadnje, self.kvar = Path(putanja), 0, set()
        self.izvori = []  # zadnje pročitano stanje preuzimanja, za naredbu /skida
        try:
            self.p = json.loads(self.putanja.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.p = {}

    def spremi(self):
        tmp = self.putanja.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.p), encoding="utf-8")
        tmp.replace(self.putanja)

    async def slusaj(self, port=PRIMA):
        app = web.Application()
        app.add_routes([web.post("/{ime:sonarr|radarr}", self.primi),
                        web.post("/router/{tema:alarmi|prijetnje}", self.primi_router)])
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        mjesto = web.TCPSite(runner, "0.0.0.0", port)
        await mjesto.start()
        return runner, mjesto

    async def samo_od(self, r, domacin):
        try:
            smiju = {a[4][0] for a in await asyncio.get_running_loop().getaddrinfo(domacin, None)} if domacin else set()
        except OSError:
            smiju = set()
        if r.remote not in smiju:
            raise web.HTTPForbidden()

    async def primi_router(self, r):
        await self.samo_od(r, self.postavke["router"])
        try:
            d = await r.json()
            m = {"title": str(d.get("name") or ""), "message": str(d.get("message") or "")}
            if r.match_info["tema"] == "prijetnje":
                m["vise"] = izravnaj(d)
        except (ValueError, AttributeError):
            raise web.HTTPBadRequest() from None
        tema = r.match_info["tema"]
        if self.postavke[tema]["ukljuceno"]:
            red = self.p.setdefault(tema, {"poslano": time.time()}).setdefault("cekaju", [])
            red.append(m)
            del red[:-1000]
            self.spremi()
        return web.Response(text="ok")

    async def portovi(self, http, sada):
        """Router sam ne javlja iskopčan kabel, pa se stanje svakog porta čita iz njegova sučelja."""
        if not (kljuc := self.tajne.get("UNIFI_API_KEY")):
            return
        api = (self.postavke.get("unifi") or f"https://{self.postavke['router']}") + "/proxy/network/integration/v1/sites"

        async def daj(put=""):
            # router ima vlastiti certifikat; ključ ide samo na njegovu adresu, bez preusmjeravanja
            async with http.get(api + put, headers={"X-API-KEY": kljuc}, ssl=False, allow_redirects=False) as r:
                if r.status != 200:
                    raise RuntimeError(f"router je vratio {r.status}")
                return await r.json()
        opisi = nazivi(self.postavke["portovi"].get("nazivi", ""))
        izostavi = {x.strip().casefold() for x in self.postavke["portovi"]["izostavi"].split(",")}
        zna = self.p.setdefault("portovi", {})
        prije = json.dumps(zna)
        for mjesto in (await daj())["data"]:
            for u in (await daj(f"/{mjesto['id']}/devices?limit=200"))["data"]:
                if u.get("state") != "ONLINE":
                    continue  # cijeli uređaj javlja router
                for port in ((await daj(f"/{mjesto['id']}/devices/{u['id']}")).get("interfaces") or {}).get("ports") or []:
                    k, stanje = f"{u['name']} {port['idx']}", port.get("state")
                    if stanje not in ("UP", "DOWN"):
                        continue
                    if k in zna and zna[k] != stanje and k.casefold() not in izostavi:
                        opis = f"{u['name']}, port {port['idx']}" + (f": {opisi[k.casefold()]}" if k.casefold() in opisi else "")
                        self.u_alarme({"title": "Port spojen", "message": opis, "ok": True} if stanje == "UP" else
                                      {"title": "Port isključen", "message": opis + ". Kabel je iskopčan ili je uređaj ugašen."})
                    zna[k] = stanje
        if json.dumps(zna) != prije:
            self.spremi()

    def u_alarme(self, m):
        if self.postavke["alarmi"]["ukljuceno"]:
            self.p.setdefault("alarmi", {}).setdefault("cekaju", []).append(m)

    async def primi(self, r):
        """Prima samo od računala na kojem su Sonarr i Radarr."""
        ime = r.match_info["ime"]
        await self.samo_od(r, urlsplit(self.kalendar.get(ime) or "").hostname)
        try:
            z = procitaj(await r.json())
        except (ValueError, AttributeError, TypeError):
            raise web.HTTPBadRequest() from None
        p = self.postavke[ime]
        if z and p["ukljuceno"] and p["javi"].get(z["vrsta"], z["vrsta"] == "proba"):
            red = self.p.setdefault(ime, [])
            red.append({**z, "stiglo": time.time()})
            del red[:-1000]
            self.spremi()
        return web.Response(text="ok")

    async def torrenti(self, http, b, sada):
        api = b["adresa"].rstrip("/") + "/api/v2/torrents/"
        async with http.get(api + "info") as r:
            r.raise_for_status()
            sve = await r.json()

        async def datoteka(t):
            async with http.get(api + "files", params={"hash": t["hash"]}) as r:
                return len(await r.json()) if r.status == 200 else None
        aktivni = [t for t in sve if t["progress"] < 1 and t["state"] not in ("pausedDL", "stoppedDL")]
        return sve, aktivni, sum(t.get("dlspeed") or 0 for t in aktivni), datoteka

    async def nzbget(self, http, b, sada):
        """Isti oblik kao torrenti."""
        async def pitaj(metoda, *p):
            async with http.post(b["adresa"].rstrip("/") + "/jsonrpc", json={"method": metoda, "params": list(p), "id": 1}) as r:
                r.raise_for_status()
                return (await r.json(content_type=None))["result"]
        MB, grupe, povijest = 1048576, await pitaj("listgroups", 0), await pitaj("history", False)

        def zapis(g, **d):
            arr = any(x.get("Name") == "drone" for x in g.get("Parameters") or [])  # tako ih označe Sonarr i Radarr
            return {"hash": str(g["NZBID"]), "size": g.get("FileSizeMB", 0) * MB, "category": g.get("Category") or "", "arr": arr,
                    "datoteka": g.get("FileCount"), "usenet": True, "save_path": g.get("FinalDir") or g.get("DestDir"), **d}
        aktivni = [zapis(g, name=g["NZBName"], state=g["Status"], added_on=sada,
                         progress=min(.999, 1 - g["RemainingSizeMB"] / g["FileSizeMB"]) if g.get("FileSizeMB") else 0) for g in grupe]
        gotovi = [zapis(g, name=g["Name"], state=g["Status"], added_on=g["HistoryTime"], completion_on=g["HistoryTime"], progress=1,
                        downloaded=g.get("FileSizeMB", 0) * MB, greska=g["Status"].startswith("FAILURE"))
                  for g in povijest if g.get("Kind", "NZB") == "NZB" and not g["Status"].startswith("DELETED")]

        async def datoteka(t):
            return t["datoteka"]
        return aktivni + gotovi, aktivni, (await pitaj("status")).get("DownloadRate", 0) if aktivni else 0, datoteka

    async def skidanje(self, http, sada):
        p, svi, greske, izvori = self.postavke["skidanje"], self.p.setdefault("skidanje", {}), [], []
        for b, citaj in [(b, self.torrenti) for b in p["seedbox"]] + [({"ime": "NZBGet", **p["nzbget"]}, self.nzbget)]:
            if not b["ukljuceno"]:
                svi.pop(b["ime"], None)
                continue
            try:
                sve, aktivni, brzina, datoteka = await citaj(http, b, sada)
            except Exception as e:
                izvori.append((b["ime"], None, 0))
                greske.append(f"{b['ime']} {type(e).__name__} {getattr(e, 'status', '')}".strip())
                continue
            izvori.append((b["ime"], aktivni, brzina))
            s = svi.setdefault(b["ime"], {})
            prije = json.dumps(s)
            for vrsta, t in novo_na_seedboxu(sve, s, sada):
                arr = t.get("arr") or any(x in (t.get("category") or "").lower() for x in ("sonarr", "radarr"))
                if (p["i_arr"] or not arr) and (p["pocetak"] or vrsta == "gotovo"):
                    kanal = await self.dohvati(p["kanal"])
                    await kanal.send(embeds=[kartica_torrenta(vrsta, b["ime"], t, await datoteka(t))])
                s[vrsta][t["hash"]] = int(sada // 3600)
                self.spremi()
            if json.dumps(s) != prije:
                self.spremi()
        self.izvori = izvori
        if p["uzivo"] and izvori:
            await self.uzivo(kartica_uzivo(izvori))
        else:
            await self.makni_uzivo()
        if greske:
            raise RuntimeError(", ".join(greske))

    async def uzivo(self, kartica):
        """Jedna poruka koja se osvježava i uvijek ostaje na dnu kanala."""
        k, staro = self.postavke["skidanje"]["kanal"], self.p.get("uzivo") or {}
        slika = json.dumps(kartica.to_dict(), sort_keys=True)
        kanal = await self.dohvati(k)
        if staro.get("kanal") == k and kanal.last_message_id == staro["poruka"]:
            if slika != staro["slika"]:
                try:
                    await kanal.get_partial_message(staro["poruka"]).edit(embed=kartica)
                    staro["slika"] = slika
                    self.spremi()
                    return
                except discord.NotFound:
                    pass
            else:
                return
        await self.makni_uzivo()
        nova = await kanal.send(embeds=[kartica], silent=True)
        self.p["uzivo"] = {"kanal": k, "poruka": nova.id, "slika": slika}
        self.spremi()

    async def makni_uzivo(self):
        staro = self.p.get("uzivo")
        if staro:
            try:
                await (await self.dohvati(staro["kanal"])).get_partial_message(staro["poruka"]).delete()
            except discord.NotFound:
                pass
            self.p.pop("uzivo", None)
            self.spremi()

    async def program(self, ime, sada):
        red = self.p.get(ime) or []
        skupne = ("preuzima", "stiglo", "preimenovano", "datoteka", "dodano", "obrisano")
        zadnje = max((z["stiglo"] for z in red if z["vrsta"] in skupne), default=0)
        prvo = min((z["stiglo"] for z in red if z["vrsta"] in skupne), default=0)
        cekaj = sada - zadnje < SKUPLJAJ and sada - prvo < 10 * SKUPLJAJ  # još stižu, ali ne čekaj unedogled
        idu = [z for z in red if not (cekaj and z["vrsta"] in skupne)]
        if idu:
            kanal = await self.dohvati(self.postavke[ime]["kanal"])
            for poruka in u_poruke(kartice(ime, idu)):
                await kanal.send(embeds=poruka)
            self.p[ime] = [z for z in self.p.get(ime, []) if not any(z is x for x in idu)]  # novo je moglo stići tijekom slanja
            self.spremi()

    async def krug(self, http, sada=None):
        sada = sada or time.time()
        poslovi = [("portovi", self.portovi), ("alarmi", self.alarmi), ("prijetnje", self.prijetnje)]
        poslovi.append(("skidanje", self.skidanje))
        poslovi += [(i, lambda http, sada, i=i: self.program(i, sada)) for i in ("sonarr", "radarr")]
        if sada - self.zastoj_zadnje >= ZASTOJ_SVAKIH:
            self.zastoj_zadnje = sada
            poslovi.append(("zastoj", self.zastoj))
        for ime, posao in poslovi:
            if not self.postavke[ime]["ukljuceno"]:
                if ime == "skidanje":
                    try:
                        await self.makni_uzivo()
                    except Exception as e:
                        log.warning("Živi prikaz: %s", type(e).__name__)
                if self.p.pop(ime, None) is not None:
                    self.spremi()  # kad se opet uključi, ne šalji staro
                continue
            try:
                await posao(http, sada)
                self.kvar.discard(ime)
            except Exception as e:
                if ime not in self.kvar:  # jednom po kvaru, ne svakih pola minute
                    log.warning("%s: %s %s", ime.capitalize(), type(e).__name__, e)
                self.kvar.add(ime)

    async def alarmi(self, http, sada):
        s = self.p.get("alarmi") or {}
        while dio := (s.get("cekaju") or [])[:10]:
            kanal = await self.dohvati(self.postavke["alarmi"]["kanal"])
            await kanal.send(embeds=[discord.Embed(title=f"{'✅' if m.get('ok') else '🚨'} {cisto(m['title'] or 'Alarm s routera', 200)}",
                                                   description=cisto(m["message"]), colour=0x2ECC71 if m.get("ok") else 0xE74C3C) for m in dio])
            del s["cekaju"][:len(dio)]
            self.spremi()

    async def prijetnje(self, http, sada):
        s = self.p.get("prijetnje") or {}
        if s.get("cekaju") and sada - s.get("poslano", 0) >= self.postavke["prijetnje"]["svakih_min"] * 60:
            dio = list(s["cekaju"])
            kanal = await self.dohvati(self.postavke["prijetnje"]["kanal"])
            imena = await imena_adresa({x for m in dio for x in tko_kome(m) or ()}) | nazivi(self.postavke["prijetnje"].get("nazivi", ""))
            await kanal.send(embeds=[sazetak_prijetnji(dio, imena)])
            s["primjer"] = dio[-1].get("vise")  # što router sve šalje, za kasnije dorade
            del s["cekaju"][:len(dio)]
            s["poslano"] = sada
            self.spremi()

    async def zastoj(self, http, sada):
        greske = []
        for ime in ("sonarr", "radarr"):
            kljuc = self.tajne.get(f"{ime.upper()}_API_KEY")
            if not (kljuc and self.kalendar.get(ime)):
                continue
            try:
                async with http.get(self.kalendar[ime] + "/api/v3/queue", params={"pageSize": "1000"},
                                    headers={"X-Api-Key": kljuc}) as r:
                    r.raise_for_status()
                    red = (await r.json())["records"]
            except Exception as e:
                greske.append(f"{ime} {type(e).__name__} {getattr(e, 'status', '')}")
                continue
            svi = self.p.setdefault("zastoj", {})
            svi[ime], javi = zapelo(red, svi.get(ime, {}), sada, self.postavke["zastoj"]["sati"])
            if javi:
                redci = [f"**{cisto(n, 150)}**\n{cisto(raz, 200)}" for _, n, raz in javi[:10]]
                if len(javi) > 10:
                    redci.append(f"… i još {len(javi) - 10}")
                kanal = await self.dohvati(self.postavke["zastoj"]["kanal"])
                await kanal.send(embeds=[discord.Embed(title=f"⏳ {ime.capitalize()}: zapelo preuzimanje",
                                                       description="\n".join(redci)[:4000], colour=0xE67E22)])
                for k, *_ in javi:
                    svi[ime][k]["javljeno"] = True
            self.spremi()
        if greske:
            raise RuntimeError(", ".join(greske))
