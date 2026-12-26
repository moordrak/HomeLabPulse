"""Homelab Pulse: stanje servera i usluga u jednoj Discord poruci koja se stalno osvježava."""
import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import aiohttp
import discord

import postavke as pst
from lokalno import Greske, Lokalno
from novosti import Novosti
from obavijesti import Obavijesti, kartica_uzivo
from zahtjevi import PREGLEDI, Gumb, Zahtjevi

log = logging.getLogger("pulse")
RAZMAK_IMENA = 330

ZELENA, ZUTA, CRVENA = 0x2ECC71, 0xF1C40F, 0xE74C3C
GB = 1024**3


@dataclass
class Stanje:
    """Jedno očitanje jednog servera. None znači da podatak nije dostupan."""
    ime: str
    jellyfin_radi: bool = False
    verzija: str | None = None
    korisnika: int | None = None
    gleda: int | None = None
    transkodira: int | None = None
    cpu: float | None = None
    jezgri: int | None = None
    ram_zauzeto: int | None = None
    ram_ukupno: int | None = None
    diskovi: list = field(default_factory=list)  # (ime, zauzeto, ukupno)
    uptime: str | None = None

    @property
    def glances_radi(self):
        return self.cpu is not None


@dataclass
class Detalji:
    """Dodatni podaci o stroju. None znači da podatak nije dostupan."""
    cpu_model: str | None = None
    cpu_temp: float | None = None
    gpu: list = field(default_factory=list)  # (ime, postotak, memorija postotak, temperatura)
    mreza: tuple | None = None  # (primljeno, poslano) u bajtovima od paljenja
    brzina: tuple | None = None  # (prima, šalje) u bajtovima u sekundi, prosjek od prošlog kruga


async def dohvati(http, url, **kw):
    async with http.get(url, **kw) as r:
        r.raise_for_status()
        return await r.json(content_type=None)


def odaberi_diskove(fs, zeljeni):
    """Uz popis iz postavki uzima samo njega, inače svaki uređaj jednom."""
    if zeljeni:
        po_putanji = {d["mnt_point"]: d for d in fs}
        return [(ime, po_putanji[p]["used"], po_putanji[p]["size"])
                for p, ime in zeljeni.items() if p in po_putanji]
    vidjeni = {}
    for d in sorted(fs, key=lambda d: len(d["mnt_point"])):
        if d.get("size"):
            vidjeni.setdefault(d["device_name"], (d["mnt_point"], d["used"], d["size"]))
    return list(vidjeni.values())


async def ocitaj_glances(http, s, st):
    osnova = s["glances"].rstrip("/") + "/api/5/"
    cpu, core, mem, fs, uptime = await asyncio.gather(
        *(dohvati(http, osnova + x) for x in ("cpu", "core", "mem", "fs", "uptime")))
    diskovi = odaberi_diskove(fs["data"], s.get("diskovi"))
    st.jezgri = core["log"]
    st.ram_zauzeto, st.ram_ukupno = mem["used"], mem["total"]
    st.diskovi, st.uptime = diskovi, trajanje(uptime["seconds"])
    st.cpu = cpu["total"]


async def ocitaj_jellyfin(http, s, st, kljuc):
    osnova = s["jellyfin"].rstrip("/")
    info = await dohvati(http, osnova + "/System/Info/Public")
    st.jellyfin_radi, st.verzija = True, info.get("Version")
    if not kljuc:
        return
    zaglavlje = {"Authorization": f'MediaBrowser Token="{kljuc}"'}
    korisnici, sesije = await asyncio.gather(
        dohvati(http, osnova + "/Users", headers=zaglavlje),
        dohvati(http, osnova + "/Sessions", headers=zaglavlje))
    aktivne = [x for x in sesije if x.get("NowPlayingItem")]
    st.korisnika, st.gleda = len(korisnici), len(aktivne)
    st.transkodira = sum((x.get("PlayState") or {}).get("PlayMethod") == "Transcode" for x in aktivne)


async def ocitaj(http, s, tajne):
    st = Stanje(s["ime"])
    rezultati = await asyncio.gather(
        ocitaj_jellyfin(http, s, st, tajne.get(s["ime"] + "_JELLYFIN_KEY")),
        ocitaj_glances(http, s, st),
        return_exceptions=True)
    for izvor, r in zip(("Jellyfin", "Glances"), rezultati):
        if isinstance(r, Exception):
            log.warning("%s %s: %s %s", s["ime"], izvor, type(r).__name__, r)
    return st


async def ocitaj_uslugu(http, ime, url):
    """Usluga radi ako odgovori ispravnim JSON-om."""
    try:
        await dohvati(http, url)
        return True
    except Exception as e:
        log.warning("%s: %s %s", ime, type(e).__name__, e)
        return False


async def ocitaj_grupu(http, g):
    imena = list(g["usluge"])
    rade = await asyncio.gather(*(ocitaj_uslugu(http, i, g["usluge"][i]) for i in imena))
    return dict(zip(imena, rade))


def lokalna_temperatura(mapa="/sys/class/hwmon"):
    """Najtopliji procesor domaćina na kojem je i sam bot (LXC vidi njegove senzore)."""
    t = [int((h / "temp1_input").read_text()) / 1000 for h in Path(mapa).glob("hwmon*")
         if (h / "name").read_text().strip() == "coretemp"]
    return max(t) if t else None


def citaj_nvidia(tekst):
    """Izdvaja grafičke iz prometheus-nvidiasmi ispisa."""
    kartice = {}
    for naziv, uuid, ime, broj in re.findall(
            r'^nvidiasmi_(\w+)\{[^}]*uuid="([^"]*)"[^}]*name="([^"]*)"[^}]*\} (\S+)$', tekst, re.M):
        kartice.setdefault(uuid, {"ime": ime})[naziv] = float(broj)
    return [(k["ime"], k["utilization_gpu_percent"],
             100 * k["fb_memory_usage_used_bytes"] / k["fb_memory_usage_total_bytes"], k["gpu_temp_celsius"])
            for k in kartice.values()]


async def ocitaj_detalje(http, s):
    """Svaki podatak se čita zasebno, pa jedan kvar ne ruši ostale."""
    d = Detalji()
    osnova = s["glances"].rstrip("/") + "/api/5/"

    async def model():
        ime = (await dohvati(http, osnova + "quicklook"))["cpu_name"]
        d.cpu_model = re.sub(r"\((R|TM)\)| CPU|\s+@.*", "", ime).strip()

    async def temperatura():
        if s.get("temperatura") == "lokalno":
            d.cpu_temp = lokalna_temperatura()
        else:
            senzori = (await dohvati(http, osnova + "sensors"))["data"]
            d.cpu_temp = max((x["value"] for x in senzori if x["label"].startswith("Package")), default=None)

    async def grafika():
        if "nvidia" in s:
            async with http.get(s["nvidia"]) as r:
                r.raise_for_status()
                d.gpu = citaj_nvidia(await r.text())
        else:
            d.gpu = [(g["name"], g["proc"], g["mem"], g["temperature"])
                     for g in (await dohvati(http, osnova + "gpu"))["data"] if g["name"].startswith("NVIDIA")]

    async def mreza():
        for m in (await dohvati(http, osnova + "network"))["data"]:
            if m["interface_name"] == s.get("mreza"):
                d.mreza = (m["bytes_recv_cumul"], m["bytes_sent_cumul"])

    for x, r in zip(("procesor", "temperatura", "grafička", "mreža"),
                    await asyncio.gather(model(), temperatura(), grafika(), mreza(), return_exceptions=True)):
        if isinstance(r, Exception):
            log.warning("%s %s: %s %s", s["ime"], x, type(r).__name__, r)
    return d


def traka(postotak):
    puno = max(0, min(10, round(postotak / 10)))
    return "█" * puno + "░" * (10 - puno)


def velicina(b):
    return f"{b / (1024 * GB):.1f} TB" if b >= 1024 * GB else f"{b / GB:.1f} GB"


def trajanje(sekunde):
    dani, ostatak = divmod(int(sekunde), 86400)
    return f"{dani} d {ostatak // 3600} h"


def redak(zauzeto, ukupno):
    p = 100 * zauzeto / ukupno if ukupno else 0
    return f"`{traka(p)}` {p:.0f} %\n{velicina(zauzeto)} od {velicina(ukupno)}"


def kartica(st, d=None, polja=pst.POLJA):
    """S detaljima (d) sve o serveru stoji u jednoj kartici, bez njih samo kratki pregled."""
    if not st.jellyfin_radi:
        boja, naslov = CRVENA, f"🔴 {st.ime}: Jellyfin ne odgovara"
    elif not st.glances_radi:
        boja, naslov = ZUTA, f"🟡 {st.ime}: Jellyfin radi, nema podataka o stroju"
    else:
        boja, naslov = ZELENA, f"🟢 {st.ime}: radi"
    e = discord.Embed(title=naslov, colour=boja)
    if st.glances_radi and d:
        polja_stroja(e, st, d, polja)
    elif st.glances_radi:
        e.add_field(name="Procesor", value=f"`{traka(st.cpu)}` {st.cpu:.0f} %\n{st.jezgri} jezgri (niti)")
        e.add_field(name="Memorija", value=redak(st.ram_zauzeto, st.ram_ukupno))
        for ime, zauzeto, ukupno in st.diskovi[:10]:
            e.add_field(name=f"Disk {ime}", value=redak(zauzeto, ukupno))
    if st.gleda is not None:
        e.add_field(name="Korisnici", value=f"Sada gleda: {st.gleda} (transkodira: {st.transkodira})\n"
                                            f"Računa ukupno: {st.korisnika}")
    elif st.jellyfin_radi:
        e.add_field(name="Korisnici", value="Nema podataka (provjeri API ključ)")
    dno = [f"Jellyfin {st.verzija}"] if st.verzija else []
    if st.uptime and (not d or "uptime" in polja):
        dno.append(f"stroj radi {st.uptime}")
    if dno:
        e.set_footer(text=" · ".join(dno))
    return e


def broj(x, jedinica):
    return "?" if x is None else f"{x:.0f} {jedinica}"


def polja_stroja(e, st, d, polja):
    if "procesor" in polja:
        e.add_field(name="Procesor", value=f"{d.cpu_model or 'Nepoznat model'}\n`{traka(st.cpu)}` {st.cpu:.0f} %"
                                           f" · {st.jezgri} niti · {broj(d.cpu_temp, '°C')}", inline=False)
    for ime, posto, mem, temp in d.gpu if "grafika" in polja else ():
        e.add_field(name="Grafička", value=f"{ime}\n`{traka(posto or 0)}` {broj(posto, '%')} · memorija {broj(mem, '%')}"
                                           f" · {broj(temp, '°C')}", inline=False)
    if "memorija" in polja:
        e.add_field(name="Memorija", value=redak(st.ram_zauzeto, st.ram_ukupno).replace("\n", " · "), inline=False)
    if st.diskovi and "pohrana" in polja:
        e.add_field(name="Pohrana", inline=False, value="\n".join(
            f"`{traka(100 * z / u)}` {100 * z / u:.0f} % · {ime}: {velicina(z)} od {velicina(u)}" for ime, z, u in st.diskovi[:10] if u))
    if d.mreza and "mreza" in polja:
        sada = "mjerim, vidi se za minutu" if d.brzina is None else \
            f"↓ {d.brzina[0] * 8 / 1e6:.1f} Mbit/s · ↑ {d.brzina[1] * 8 / 1e6:.1f} Mbit/s"
        e.add_field(name="Mreža", inline=False, value=f"{sada}\n"
                    f"od paljenja: ↓ {velicina(d.mreza[0])} · ↑ {velicina(d.mreza[1])}")


def kartica_grupe(ime, usluge):
    pale = [i for i, radi in usluge.items() if not radi]
    if pale:
        boja, naslov = CRVENA, f"🔴 {ime}: ne odgovara {', '.join(pale)}"
    else:
        boja, naslov = ZELENA, f"🟢 {ime}: sve radi"
    return discord.Embed(title=naslov, colour=boja, description="\n".join(
        f"🟢 **{i}** radi" if radi else f"🔴 **{i}** ne odgovara" for i, radi in usluge.items()))


def minute(otkucaji):
    m = int(otkucaji or 0) // 600_000_000
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


def gledatelj(x):
    """Jedna osoba koja gleda: tko, što, dokle je stigla i na čemu. IP adresa se ne ispisuje."""
    def cisto(v, n=100):
        return discord.utils.escape_markdown(str(v or "?")[:n])
    n, p = x["NowPlayingItem"], x.get("PlayState") or {}
    if n.get("SeriesName"):
        s, e = n.get("ParentIndexNumber"), n.get("IndexNumber")
        naslov = f"📺 {cisto(n['SeriesName'])}" + (f", sezona {s}, epizoda {e}" if None not in (s, e) else "") + f" · {cisto(n.get('Name'))}"
    else:
        naslov = f"🎬 {cisto(n.get('Name'))}" + (f" ({n['ProductionYear']})" if n.get("ProductionYear") else "")
    dokle = minute(p.get("PositionTicks")) + (f" od {minute(n['RunTimeTicks'])}" if n.get("RunTimeTicks") else "")
    uredaj = " · ".join(dict.fromkeys(cisto(v, 50) for v in (x.get("DeviceName"), x.get("Client")) if v))
    return (f"{'⏸️' if p.get('IsPaused') else '▶️'} **{cisto(x.get('UserName'), 50)}**\n{naslov}\n{dokle}"
            + (f" · {uredaj}" if uredaj else "") + (" · transkodira" if p.get("PlayMethod") == "Transcode" else ""))


async def tko_gleda(http, serveri, tajne):
    """Kartice za naredbu /sadagleda, po jedna za svaki server."""
    async def sesije(s):
        if not (kljuc := tajne.get(s["ime"] + "_JELLYFIN_KEY")):
            return "Nema API ključa."
        try:
            sve = await dohvati(http, s["jellyfin"].rstrip("/") + "/Sessions", headers={"Authorization": f'MediaBrowser Token="{kljuc}"'})
        except Exception as e:
            log.warning("%s, tko gleda: %s", s["ime"], type(e).__name__)
            return "Jellyfin ne odgovara."
        return [gledatelj(x) for x in sve if x.get("NowPlayingItem")]
    kartice = []
    for s, r in zip(serveri, await asyncio.gather(*map(sesije, serveri))):
        if isinstance(r, str):
            kartice.append(discord.Embed(title=s["ime"], description=r, colour=CRVENA))
            continue
        dijelovi = [""]
        for x in r or ["Nitko trenutačno ne gleda."]:  # opis kartice prima 4096 znakova
            if len(dijelovi[-1]) + len(x) > 4000:
                dijelovi.append("")
            dijelovi[-1] += ("\n\n" if dijelovi[-1] else "") + x
        kartice += [discord.Embed(title=f"{s['ime']}: gleda {len(r)}", description=o, colour=ZELENA) for o in dijelovi]
    return kartice


def mnozina(n, jedan, dva, pet):
    """1 sat, 2 sata, 5 sati, 11 sati, 21 sat"""
    n = int(n)
    return f"{n} " + (pet if n % 100 in (11, 12, 13, 14) or n % 10 not in (1, 2, 3, 4) else jedan if n % 10 == 1 else dva)


def sati(sekunde):
    return f"{int(sekunde) // 3600} h" if sekunde >= 3600 else f"{int(sekunde) // 60} min"


async def statistika(http, serveri, tajne, dana, s_imenima):
    """Kartica za naredbu /statistika, iz dodatka Playback Reporting na prvom serveru koji odgovori.
    Serveri se ne zbrajaju, jer pričuvni ima iste zapise. Imena osoba idu samo uz s_imenima."""
    sada, razlog = datetime.now().astimezone(), "Nema API ključa za Jellyfin."
    upit = {"days": str(dana), "endDate": str(sada.date()), "timezoneOffset": str(int(sada.utcoffset().total_seconds() // 3600))}
    for s in serveri:
        if not (kljuc := tajne.get(s["ime"] + "_JELLYFIN_KEY")):
            continue
        osnova, zaglavlje = s["jellyfin"].rstrip("/") + "/user_usage_stats/", {"Authorization": f'MediaBrowser Token="{kljuc}"'}
        try:
            osobe, serije, filmovi = await asyncio.gather(*(
                dohvati(http, osnova + x, params=upit, headers=zaglavlje) for x in ("user_activity", "GetTvShowsReport", "MoviesReport")))
        except Exception as e:
            log.warning("%s, statistika: %s %s", s["ime"], type(e).__name__, getattr(e, "status", ""))
            razlog = "Podaci nisu dostupni. Jellyfin ne odgovara ili nema dodatak Playback Reporting."
            continue

        def red(zapisi, ime, koliko, vrijeme):  # neki zapisi imaju negativno trajanje, to je greška dodatka
            return [(discord.utils.escape_markdown(str(z.get(ime) or "?")[:80]), int(z.get(koliko) or 0), max(0, int(z.get(vrijeme) or 0))) for z in zapisi]
        osobe, serije, filmovi = red(osobe, "user_name", "total_count", "total_time"), red(serije, "label", "count", "time"), red(filmovi, "label", "count", "time")
        gledanja = sum(n for _, n, _ in osobe)
        e = discord.Embed(title=f"📊 Statistika gledanja, zadnjih {dana} dana", colour=0xFFB84D, description="Nitko nije ništa gledao." if not gledanja else
                          f"{mnozina(len(osobe), 'osoba', 'osobe', 'osoba')}, {mnozina(gledanja, 'gledanje', 'gledanja', 'gledanja')}, "
                          f"{mnozina(sum(t for *_, t in osobe) // 3600, 'sat', 'sata', 'sati')}")

        def popis(naslov, zapisi, po, opis):
            if zapisi:
                e.add_field(name=naslov, inline=False, value="\n".join(
                    f"{n}. **{z[0]}** · {opis(z)}" for n, z in enumerate(sorted(zapisi, key=po, reverse=True)[:5], 1)))
        broj_gledanja = lambda z: mnozina(z[1], "gledanje", "gledanja", "gledanja")
        if s_imenima:
            popis("👤 Tko je najviše gledao", osobe, lambda z: z[2], lambda z: f"{sati(z[2])}, {broj_gledanja(z)}")
        popis("📺 Najgledanije serije", serije, lambda z: z[2], lambda z: sati(z[2]))
        popis("🎬 Najgledaniji filmovi", filmovi, lambda z: (z[1], z[2]), broj_gledanja)
        e.set_footer(text=f"Prema Playback Reportingu na {s['ime']}")
        return [e]
    return [discord.Embed(description=razlog, colour=ZUTA)]


async def status(http, postavke, tajne):
    """Kartica za naredbu /status. Sve se provjerava u trenutku kad je netko pokrene."""
    grupe = postavke.get("grupa", [])
    stanja, usluge = await asyncio.gather(
        asyncio.gather(*(ocitaj(http, s, tajne) for s in postavke["server"])),
        asyncio.gather(*(ocitaj_grupu(http, g) for g in grupe)))
    pale = [st.ime for st in stanja if not st.jellyfin_radi] + [i for u in usluge for i, radi in u.items() if not radi]
    e = discord.Embed(title=f"🔴 Ne radi: {', '.join(pale)}"[:250] if pale else "🟢 Sve radi", colour=CRVENA if pale else ZELENA)
    for st in stanja:
        dijelovi = [f"Jellyfin {st.verzija or 'radi'}" if st.jellyfin_radi else "Jellyfin ne odgovara"]
        if st.gleda is not None:
            dijelovi.append(f"gleda {st.gleda}")
        dijelovi.append(f"stroj radi {st.uptime}" if st.glances_radi else "nema podataka o stroju")
        e.add_field(name=f"{'🟢' if st.jellyfin_radi else '🔴'} {st.ime}", value=" · ".join(dijelovi), inline=False)
    for g, u in zip(grupe, usluge):
        e.add_field(name=g["ime"], inline=False, value="\n".join(
            f"🟢 {i}" if radi else f"🔴 **{i}** ne odgovara" for i, radi in u.items())[:1000] or "Nema usluga.")
    return [e]


def kartice_diskova(pregled):
    """Za naredbu /disk, iz zadnjeg očitanja."""
    kartice = []
    for s in pregled:
        if "usluge" not in s:
            redci = [f"**{ime}**: slobodno {velicina(ukupno - zauzeto)} od {velicina(ukupno)}\n`{traka(100 * zauzeto / ukupno)}` {100 * zauzeto / ukupno:.0f} % puno"
                     for ime, zauzeto, ukupno in s["diskovi"] if ukupno]
            kartice.append(discord.Embed(title=f"💾 {s['ime']}", description="\n".join(redci)[:4000] or "Nema podataka.", colour=ZELENA if redci else CRVENA))
    return kartice or [discord.Embed(description="Prvo očitanje stiže za koju sekundu.", colour=ZUTA)]


def imena_kanala(stanja, pali, clanova, online, brojke=None):
    """Imena kanala s brojkama. None znači da podatka nema, pa staro ime ostaje."""
    racuna = next((s.korisnika for s in stanja if s.korisnika is not None), None)
    gleda = [s.gleda for s in stanja if s.gleda is not None]
    vrijednosti = {"status": ", ".join(sorted(pali)), "clanova": clanova, "online": online, "racuna": racuna,
                   "gleda": sum(gleda) if gleda else None}
    imena = {}
    for k, zadano in pst.BROJKE.items():
        b = (brojke or {}).get(k, {})
        if b.get("ukljuceno", True):
            tekst = b.get("tekst_pad", pst.STATUS_PAD) if k == "status" and pali else b.get("tekst", zadano)
            v = vrijednosti[k]
            imena[k] = None if v is None else tekst.replace("{broj}", str(v))[:100]
    return imena


class Pamcenje:
    """ID poruke i ispadi, da ponovno pokretanje bota ne stvara nove poruke."""

    def __init__(self, putanja):
        self.putanja = Path(putanja)
        try:
            d = json.loads(self.putanja.read_text())
        except (OSError, ValueError):
            d = {}
        self.poruka = d.get("poruka")
        self.detalji = d.get("detalji")
        self.kanali = d.get("kanali", {})  # oznaka: [ID, ime, vrijeme zadnje promjene]
        self.pali = set(d.get("pali", []))

    def spremi(self):
        tmp = self.putanja.with_suffix(".tmp")
        tmp.write_text(json.dumps({"poruka": self.poruka, "detalji": self.detalji, "kanali": self.kanali,
                                   "pali": sorted(self.pali)}))
        tmp.replace(self.putanja)


class Pulse:
    def __init__(self, postavke, tajne, pamcenje):
        self.postavke, self.tajne, self.pamcenje = postavke, tajne, pamcenje
        self.promasaji = {}
        self.zadnji_krug, self.pregled = None, []  # za web sučelje
        self.promet = {}  # ime: (vrijeme, primljeno, poslano)

    async def krug(self, http, kanal):
        grupe = self.postavke.get("grupa", [])
        stanja, usluge = await asyncio.gather(
            asyncio.gather(*(ocitaj(http, s, self.tajne) for s in self.postavke["server"])),
            asyncio.gather(*(ocitaj_grupu(http, g) for g in grupe)))
        detalji = await asyncio.gather(*(ocitaj_detalje(http, s) for s in self.postavke["server"]))
        for st, d in zip(stanja, detalji):
            self.izracunaj_brzinu(st.ime, d)
        poruke = self.postavke.get("poruke", {})
        puno, polja = poruke.get("detalji", True), poruke.get("polja", pst.POLJA)
        await self.objavi(kanal, "poruka", "Homelab Pulse", [kartica(st, d if puno else None, polja) for st, d in zip(stanja, detalji)]
                          + [kartica_grupe(g["ime"], u) for g, u in zip(grupe, usluge)])
        for st in stanja:
            await self.dojavi(kanal, st.ime, st.jellyfin_radi)
        for u in usluge:
            for ime, radi in u.items():
                await self.dojavi(kanal, ime, radi)
        if self.pamcenje.detalji:  # nekadašnja zasebna poruka Server details
            try:
                await kanal.get_partial_message(self.pamcenje.detalji).delete()
            except discord.NotFound:
                pass
            self.pamcenje.detalji = None
            self.pamcenje.spremi()
        self.zadnji_krug = time.time()
        self.pregled = [{"ime": st.ime, "radi": st.jellyfin_radi, "cpu": st.cpu, "temp": d.cpu_temp, "model": d.cpu_model,
                         "ram": [st.ram_zauzeto, st.ram_ukupno], "gleda": st.gleda, "uptime": st.uptime,
                         "gpu": [list(g) for g in d.gpu], "diskovi": [list(x) for x in st.diskovi]}
                        for st, d in zip(stanja, detalji)] \
            + [{"ime": g["ime"], "usluge": u} for g, u in zip(grupe, usluge)]
        return stanja

    async def osvjezi_kanale(self, klijent, server_id, stanja):
        """Discord dopušta dvije promjene imena po kanalu u 10 minuta, pa svaki čeka barem RAZMAK_IMENA."""
        server = await klijent.fetch_guild(server_id, with_counts=True)
        imena = imena_kanala(stanja, self.pamcenje.pali, server.approximate_member_count,
                             server.approximate_presence_count, self.postavke.get("brojke"))
        kanali = self.pamcenje.kanali
        slobodni = []
        if set(imena) - set(kanali):  # prazne glasovne kanale pravi korisnik, bot ih preuzima redom
            zauzeti = {k[0] for k in kanali.values()}
            slobodni = sorted((k for k in await server.fetch_channels()
                               if k.type is discord.ChannelType.voice and k.id not in zauzeti
                               and k.category_id == int(self.postavke["kategorija_id"])), key=lambda k: (k.position, k.id))
        for oznaka, ime in imena.items():
            staro = kanali.get(oznaka)
            if ime is None or staro and (staro[1] == ime or time.time() - staro[2] < RAZMAK_IMENA):
                continue
            if staro:
                try:
                    await (await klijent.fetch_channel(staro[0])).edit(name=ime)
                    kanali[oznaka] = [staro[0], ime, time.time()]
                except discord.NotFound:
                    del kanali[oznaka]  # obrisan je, u idućem krugu se preuzima slobodan
            elif slobodni:
                kanal = slobodni.pop(0)
                await kanal.edit(name=ime)
                kanali[oznaka] = [kanal.id, ime, time.time()]
            self.pamcenje.spremi()

    def izracunaj_brzinu(self, ime, d):
        if d.mreza is None:
            return
        sada, prije = time.monotonic(), self.promet.get(ime)
        self.promet[ime] = (sada, *d.mreza)
        if prije and sada > prije[0] and d.mreza[0] >= prije[1] and d.mreza[1] >= prije[2]:
            d.brzina = tuple((novo - staro) / (sada - prije[0]) for novo, staro in zip(d.mreza, prije[1:]))

    async def objavi(self, kanal, koja, naslov, kartice):
        tekst = f"**{naslov}** · osvježeno {discord.utils.format_dt(discord.utils.utcnow(), 'R')}"
        if mid := getattr(self.pamcenje, koja):
            try:
                await kanal.get_partial_message(mid).edit(content=tekst, embeds=kartice)
                return
            except discord.NotFound:
                log.info("Poruka je obrisana, šaljem novu")
        poruka = await kanal.send(content=tekst, embeds=kartice)
        setattr(self.pamcenje, koja, poruka.id)
        self.pamcenje.spremi()

    async def dojavi(self, kanal, ime, radi):
        """Zasebna poruka tek nakon više promašaja zaredom, i jedna kad se vrati."""
        if radi:
            self.promasaji[ime] = 0
            if ime in self.pamcenje.pali:
                await kanal.send(f"🟢 **{ime}** ponovno radi.")
                self.pamcenje.pali.discard(ime)
                self.pamcenje.spremi()
            return
        self.promasaji[ime] = self.promasaji.get(ime, 0) + 1
        if self.promasaji[ime] >= self.postavke.get("promasaja_do_dojave", 3) \
                and ime not in self.pamcenje.pali:
            await kanal.send(f"🔴 **{ime}** ne odgovara.")
            self.pamcenje.pali.add(ime)
            self.pamcenje.spremi()


class Klijent(discord.Client):
    def __init__(self, pulse, novosti=None, lokalno=None, mapa=None):
        super().__init__(intents=discord.Intents.none(),
                         max_ratelimit_timeout=30,  # duža čekanja prekini, da poruke ne stanu
                         allowed_mentions=discord.AllowedMentions.none())
        self.pulse, self.novosti, self.lokalno, self.mapa = pulse, novosti, lokalno, mapa
        self.zahtjevi = self.obavijesti = None

    async def setup_hook(self):
        self.posao = asyncio.create_task(self.vrti())
        if self.lokalno:
            self.http_lokalno = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
            await self.lokalno.pokreni(self.http_lokalno, self.kanal_novosti)
        if self.novosti:
            self.posao_novosti = asyncio.create_task(self.vrti_novosti())
            if self.mapa:
                self.posao_obavijesti = asyncio.create_task(self.vrti_obavijesti())

        if self.mapa:
            self.posao_zahtjevi = asyncio.create_task(self.pokreni_zahtjeve())

    async def pokreni_zahtjeve(self):
        o = self.pulse.postavke["zahtjevi"]
        self.http_zahtjevi = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        z = Zahtjevi(self, self.http_zahtjevi, o, os.environ.get("SEERR_API_KEY"), self.mapa / "zahtjevi.json")
        async def disk():
            return kartice_diskova(self.pulse.pregled)

        async def skida():
            if izvori := getattr(self.obavijesti, "izvori", None):
                return [kartica_uzivo(izvori)]
            return [discord.Embed(description="Nema podataka. Praćenje preuzimanja uključuje se na stranici, kartica Obavijesti.", colour=ZUTA)]

        async def nedavno():
            if self.novosti:
                return await self.novosti.nedavno(self.http_zahtjevi)
            return [discord.Embed(description="Novosti nisu podešene.", colour=ZUTA)]

        async def preporuka(vrsta, _):
            if self.novosti:
                return await self.novosti.preporuka(self.http_zahtjevi, vrsta)
            return await nedavno()
        z.pregledi = {"sadagleda": lambda: tko_gleda(self.http_zahtjevi, self.pulse.postavke["server"], os.environ),
                      "disk": disk, "skida": skida, "nedavno": nedavno, "preporuka": preporuka,
                      "status": lambda: status(self.http_zahtjevi, self.pulse.postavke, os.environ),
                      "statistika": lambda dana, je_vlasnik: statistika(self.http_zahtjevi, self.pulse.postavke["server"], os.environ, dana, je_vlasnik)}
        self.add_dynamic_items(Gumb)
        if self.lokalno:
            self.lokalno.zahtjevi = z
        if o["ukljuceno"]:
            self.zahtjevi = z
            return await z.vrti()
        try:
            await z.ukloni_naredbe()
        except discord.HTTPException as e:
            log.warning("Naredbe za zahtjeve nisu uklonjene: %s", e)

    async def close(self):
        if hasattr(self, "http_zahtjevi"):
            await self.http_zahtjevi.close()
        if hasattr(self, "http_lokalno"):  # s krivim tokenom bot stane prije nego što nastane
            await self.http_lokalno.close()
        await super().close()

    async def kanal_novosti(self):
        return await self.fetch_channel(int(self.novosti.postavke["kanal"]))

    async def kanal_za(self, *imena):
        """Prvi upisani kanal; None ako ga Discord ne da."""
        return await self.probaj(next((k for i in imena if (k := self.novosti.postavke.get(i))), None))

    async def probaj(self, k):
        try:
            return await self.fetch_channel(int(k))
        except Exception as e:
            log.warning("Kanal %s: %s %s", k, type(e).__name__, e)

    async def vrti_novosti(self):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as http:
            while True:
                try:
                    o = self.pulse.postavke.get("obavijesti", {})
                    dodano = {v: await self.probaj(o[k]["kanal"]) for k, v in (("filmovi", "Movie"), ("serije", "Episode"))
                              if o.get(k, {}).get("ukljuceno")}
                    await self.novosti.krug(http, await self.kanal_za("kanal"),
                                            await self.kanal_za("kanal_clanaka", "kanal"), dodano)
                except Exception:
                    log.exception("Novosti nisu uspjele")
                await asyncio.sleep(900)

    async def vrti_obavijesti(self):
        o = Obavijesti(self.pulse.postavke["obavijesti"], self.novosti.postavke["kalendar"], os.environ,
                       self.mapa / "obavijesti.json", lambda k: self.fetch_channel(int(k)))
        self.obavijesti = o
        try:
            await o.slusaj()
        except OSError as e:
            log.warning("Primanje od Sonarra i Radarra ne radi: %s", e)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as http:
            while True:
                try:
                    await o.krug(http)
                except Exception:
                    log.exception("Obavijesti nisu uspjele")
                await asyncio.sleep(30)

    async def vrti(self):
        postavke = self.pulse.postavke
        rok = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=rok) as http:
            kanal, kanali_od = None, 0
            while True:
                try:
                    kanal = kanal or await self.fetch_channel(int(postavke["kanal_id"]))
                    stanja = await self.pulse.krug(http, kanal)
                    if postavke.get("kategorija_id") and time.monotonic() >= kanali_od:
                        try:
                            await self.pulse.osvjezi_kanale(self, kanal.guild.id, stanja)
                        except discord.DiscordException as e:
                            # nikad ne ponavljaj svake minute: tako se potroši Discordovo ograničenje
                            kanali_od = time.monotonic() + max(RAZMAK_IMENA, getattr(e, "retry_after", 0))
                            log.warning("Kanali s brojkama: %s %s", type(e).__name__, e)
                except Exception:
                    log.exception("Krug nije uspio, pokušavam ponovno")
                await asyncio.sleep(postavke.get("interval_s", 60))


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    greske = Greske()
    logging.getLogger().addHandler(greske)
    postavke = pst.provjeri(pst.ucitaj(os.environ.get("PULSE_CONFIG", "/etc/homelab-pulse/postavke.toml")))
    mapa = Path(os.environ.get("STATE_DIRECTORY", "."))
    pulse = Pulse(postavke, os.environ, Pamcenje(mapa / "stanje.json"))
    novosti = None
    if n := postavke.get("novosti"):
        s = postavke["server"][0]  # ostali serveri imaju iste naslove
        novosti = Novosti(n, s, os.environ.get(f"{s['ime']}_JELLYFIN_KEY", ""), mapa / "novosti.json", os.environ)
    Klijent(pulse, novosti, Lokalno(pulse, novosti, os.environ, greske), mapa).run(os.environ["DISCORD_TOKEN"], log_handler=None)


if __name__ == "__main__":
    main()
