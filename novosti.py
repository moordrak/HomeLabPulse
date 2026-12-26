"""Kanal novosti: novi naslovi s Jellyfina, kalendar Sonarra i Radarra i članci s RSS adresa."""
import asyncio
import html
import io
import json
import logging
import random
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
import discord

log = logging.getLogger("novosti")
PRICEKAJ = timedelta(minutes=15)  # da Jellyfin stigne preuzeti opis, a sezona se skupi u jednu objavu
DUGO = aiohttp.ClientTimeout(total=90)


def kljucevi(i):
    """Po čemu se naslov pamti. Bolja kopija istog filma ili epizode ima iste ključeve, pa nije novost."""
    if i["Type"] == "Episode":
        return {f"e|{i.get('SeriesName', '')}|{i.get('ParentIndexNumber')}|{i.get('IndexNumber') or i['Name']}".lower()}
    k = {f"f|{i['Name']}|{i.get('ProductionYear')}".lower()}
    if tmdb := (i.get("ProviderIds") or {}).get("Tmdb"):
        k.add(f"tmdb|{tmdb}")
    return k


def u_poruke(kartice):
    """Discord prima najviše 10 kartica i 6000 znakova po poruci, pa se dugačak popis dijeli na više poruka."""
    poruke = []
    for k in kartice:
        if poruke and len(poruke[-1]) < 10 and sum(map(len, poruke[-1])) + len(k) <= 5800:
            poruke[-1].append(k)
        else:
            poruke.append([k])
    return poruke


def rasponi(brojevi):
    """[1, 2, 3, 5] -> "1–3, 5" """
    dijelovi = []
    for b in sorted(set(brojevi)):
        if dijelovi and b == dijelovi[-1][1] + 1:
            dijelovi[-1][1] = b
        else:
            dijelovi.append([b, b])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in dijelovi)


def skrati(tekst, najvise):
    tekst = " ".join(html.unescape(re.sub(r"<[^>]*>", " ", tekst or "")).split())
    return tekst if len(tekst) <= najvise else tekst[:najvise - 1].rsplit(" ", 1)[0] + "…"


def grupiraj(stavke, sada):
    """Epizode iste sezone idu zajedno. Sezona koja još stiže čeka idući krug."""
    grupe = {}
    for i in stavke:
        k = (i.get("SeriesName"), i.get("ParentIndexNumber")) if i["Type"] == "Episode" else i["Id"]
        grupe.setdefault(k, []).append(i)
    return [g for g in grupe.values()
            if all(datetime.fromisoformat(i["DateCreated"]) <= sada - PRICEKAJ for i in g)]


def opis_grupe(g):
    """(naslov, tekst, opis)"""
    p = g[0]
    if p["Type"] == "Movie":
        godina = f" ({p['ProductionYear']})" if p.get("ProductionYear") else ""
        return f"🎬 {p['Name']}{godina}", "Novi film", p.get("Overview")
    sezona = p.get("ParentIndexNumber")
    tekst = "Posebne epizode" if sezona == 0 else f"Sezona {sezona}" if sezona else "Nove epizode"
    brojevi = [i["IndexNumber"] for i in g if i.get("IndexNumber")]
    if len(g) == 1:
        tekst += f", epizoda {brojevi[0]}: {p['Name']}" if brojevi else f": {p['Name']}"
    elif brojevi:
        tekst += f", epizode {rasponi(brojevi)}"
    return f"📺 {p.get('SeriesName') or 'Nepoznata serija'}", tekst, p.get("Overview") if len(g) == 1 else None


DANI = ("pon", "uto", "sri", "čet", "pet", "sub", "ned")


def datum(d):
    return f"{DANI[d.weekday()]} {d.day}. {d.month}."


def uskoro_serije(epizode, danas, dana):
    """[(ključ, datum, naslov, tekst, opis, slika)], epizode iste sezone zajedno."""
    grupe = {}
    for e in epizode:
        if e.get("airDateUtc") and not e.get("hasFile"):
            d = datetime.fromisoformat(e["airDateUtc"]).astimezone().date()
            if danas <= d <= danas + timedelta(days=dana):
                grupe.setdefault((e["seriesId"], e["seasonNumber"]), []).append((d, e))
    izlaz = []
    for (sid, sezona), g in grupe.items():
        g.sort(key=lambda x: (x[0], x[1]["episodeNumber"]))
        d, e = g[0]
        serija = e.get("series") or {}
        tekst = "Posebne epizode" if sezona == 0 else f"Sezona {sezona}"
        if len(g) == 1:
            tekst += f", epizoda {e['episodeNumber']}" + (f": {e['title']}" if e.get("title") not in (None, "", "TBA") else "")
        else:
            tekst += f", epizode {rasponi(x['episodeNumber'] for _, x in g)}"
        nova = sezona and any(x["episodeNumber"] == 1 for _, x in g)
        izlaz.append(([f"s|{sid}|{sezona}|{x['episodeNumber']}" for _, x in g], d, f"📺 {serija.get('title', '?')}",
                      tekst + (" · **nova sezona**" if nova and sezona > 1 else " · **nova serija**" if nova else ""),
                      serija.get("overview") if nova else e.get("overview") or serija.get("overview"), plakat(serija)))
    return izlaz


def uskoro_filmovi(filmovi, danas, dana):
    """Samo digitalno i fizičko izdanje: s premijerom u kinu film još ne može stići."""
    izlaz = []
    for f in filmovi:
        datumi = [datetime.fromisoformat(f[k]).date() for k in ("digitalRelease", "physicalRelease") if f.get(k)]
        if f.get("hasFile") or not datumi or not danas <= min(datumi) <= danas + timedelta(days=dana):
            continue
        izlaz.append(([f"m|{f['tmdbId']}"], min(datumi), f"🎬 {f['title']} ({f.get('year', '?')})", "Film",
                      f.get("overview"), plakat(f)))
    return izlaz


def plakat(x):
    return next((s["remoteUrl"] for s in x.get("images", [])
                 if s.get("coverType") == "poster" and (s.get("remoteUrl") or "").startswith("https://")), None)


def adresa_slike(s):
    """Discord odbije cijelu poruku zbog jedne loše adrese, pa neispravna znači bez slike."""
    s = html.unescape(s or "").strip()
    return s if re.fullmatch(r"https?://[^\s\"'<>]{4,1900}", s) else None


def slika_clanka(e):
    """Slika koju izvor šalje uz članak; ako je nema, prva slika iz teksta."""
    nadjeno = {}
    for x in e.iter():
        ime = x.tag.rsplit("}", 1)[-1]
        if x.get("url") and (ime == "thumbnail" or ime in ("content", "enclosure")
                             and (x.get("medium") == "image" or (x.get("type") or "").startswith("image/"))):
            nadjeno.setdefault(ime, x.get("url"))
        elif x.text and (m := re.search(r"<img[^>]+?\bsrc=[\"']([^\"']+)", x.text)):
            nadjeno.setdefault("tekst", m[1])
    return next((s for k in ("thumbnail", "content", "enclosure", "tekst") if (s := adresa_slike(nadjeno.get(k)))), None)


def citaj_rss(sirovo):
    """RSS i Atom: [(id, naslov, poveznica, opis, slika ili None)], najnovije prvo kako ih izvor daje."""
    def ime(e):
        return e.tag.rsplit("}", 1)[-1]
    clanci = []
    for e in ET.fromstring(sirovo).iter():
        if ime(e) not in ("item", "entry"):
            continue
        d, veza = {}, None
        for x in e:
            d.setdefault(ime(x), "".join(x.itertext()).strip())
            if ime(x) == "link" and x.get("rel", "alternate") == "alternate":
                veza = veza or x.get("href") or (x.text or "").strip()
        if veza and re.match(r"https?://", veza) and d.get("title"):
            clanci.append((d.get("guid") or d.get("id") or veza, skrati(d["title"], 250), veza,
                           skrati(d.get("description") or d.get("summary"), 250), slika_clanka(e)))
    return clanci


class Novosti:
    def __init__(self, postavke, server, kljuc, putanja, tajne=None):
        self.postavke, self.server, self.kljuc, self.tajne = postavke, server, kljuc, tajne or {}
        self.putanja = Path(putanja)
        try:
            self.vidjeno = json.loads(self.putanja.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.vidjeno = {}

    def spremi(self):
        tmp = self.putanja.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.vidjeno), encoding="utf-8")
        tmp.replace(self.putanja)

    async def krug(self, http, kanal, kanal_clanaka, dodano=None):
        """Kanal koji se ne može dohvatiti je None i preskače se, drugi radi dalje.
        dodano: {"Movie": kanal, "Episode": kanal}, samo uključene vrste."""
        poslovi = [("Jellyfin", self.jellyfin(http, dodano))] if dodano else []
        if not dodano and self.vidjeno.pop("jellyfin", None) is not None:
            self.spremi()  # kad se opet uključi, kreni ispočetka i ne šalji sve što je stiglo u međuvremenu
        if kanal and self.postavke.get("kalendar", {}).get("ukljuceno", "kalendar" in self.postavke):
            poslovi.append(("Kalendar", self.kalendar(http, kanal)))
        poslovi += [(r["ime"], self.rss(http, kanal_clanaka, r)) for r in self.postavke.get("rss", [])
                    if kanal_clanaka and r.get("ukljuceno", True)]
        for ime, posao in poslovi:  # jedan izvor koji ne radi ne smije zaustaviti ostale
            try:
                await posao
            except Exception as e:
                log.warning("%s: %s %s", ime, type(e).__name__, e)

    async def stavke(self, http, **upit):
        upit = {"Recursive": "true", "IncludeItemTypes": "Movie,Episode", "EnableUserData": "false", **upit}
        async with http.get(self.server["jellyfin"] + "/Items", params=upit, timeout=DUGO,
                            headers={"Authorization": f'MediaBrowser Token="{self.kljuc}"'}) as r:
            r.raise_for_status()
            sve = (await r.json())["Items"]
        mape = tuple(self.postavke.get("samo_mape", [""]))  # bez "Just for you" i sličnih popisa
        return [i for i in sve if (i.get("Path") or "").startswith(mape)]

    async def nedavno(self, http, koliko=10):
        """Kartice za naredbu /nedavno: zadnje dodani filmovi i sezone."""
        kartice = []
        for vrsta, ime in (("Movie", "filmovi"), ("Episode", "serije")):
            stavke = await self.stavke(http, IncludeItemTypes=vrsta, SortBy="DateCreated", SortOrder="Descending", Limit="500", Fields="DateCreated,Path")
            redci = []
            for g in grupiraj(stavke, datetime.now(timezone.utc) + PRICEKAJ)[:koliko]:
                naslov, tekst, _ = opis_grupe(g)
                kada = int(max(datetime.fromisoformat(i["DateCreated"]) for i in g).timestamp())
                redci.append(f"**{discord.utils.escape_markdown(naslov[:150])}**" + (f" · {tekst[:100]}" if vrsta == "Episode" else "") + f" · <t:{kada}:R>")
            kartice.append(discord.Embed(title=f"Zadnje dodano: {ime}", description="\n".join(redci) or "Nema ničega.", colour=0xAA5CC3))
        return kartice

    async def preporuka(self, http, vrsta=None):
        """Za naredbu /preporuka: (kartice, slike) s jednim nasumičnim, dobro ocijenjenim naslovom."""
        vrste = [vrsta] if vrsta else random.sample(["Movie", "Series"], 2)
        for v in vrste:
            for ocjena in ({"minCommunityRating": "6.5"}, {}):  # ako ništa nema ocjenu, bilo koji naslov
                if not (stavke := await self.stavke(http, IncludeItemTypes=v, SortBy="Random", Limit="30", Fields="Path,Overview,Genres", **ocjena)):
                    continue
                n = stavke[0]
                podaci = [f"⭐ {n['CommunityRating']:.1f}" if n.get("CommunityRating") else None,
                          f"{int(n['RunTimeTicks'] / 600_000_000)} min" if v == "Movie" and n.get("RunTimeTicks") else None,
                          ", ".join(n.get("Genres", [])[:3])]
                e = discord.Embed(title=f"{'🎬' if v == 'Movie' else '📺'} {n['Name'][:200]}" + (f" ({n['ProductionYear']})" if n.get("ProductionYear") else ""),
                                  description=f"{' · '.join(filter(None, podaci))}\n\n{skrati(n.get('Overview'), 500)}".strip(), colour=0xAA5CC3)
                e.set_footer(text="Za drugi prijedlog ponovi /preporuka")
                slike = []
                if slika := await self.slika(http, n["Id"]):
                    slike.append(discord.File(io.BytesIO(slika), "plakat.jpg"))
                    e.set_thumbnail(url="attachment://plakat.jpg")
                return [e], slike
        return [discord.Embed(description="Nema ničega za preporučiti.", colour=0xAA5CC3)], []

    async def jellyfin(self, http, kanali, sada=None):
        sada = sada or datetime.now(timezone.utc)
        if "jellyfin" not in self.vidjeno:
            # Prvi put: sve postojeće je viđeno, osim onoga što je stiglo zadnjih sati
            od = sada - timedelta(hours=self.postavke.get("pocetno_sati", 0))
            sve = await self.stavke(http, Fields="ProviderIds,DateCreated,Path")
            self.vidjeno["jellyfin"] = sorted({k for i in sve if datetime.fromisoformat(i["DateCreated"]) < od
                                               for k in kljucevi(i)})
            self.spremi()
        vidjeno = set(self.vidjeno["jellyfin"])
        zadnje = await self.stavke(http, SortBy="DateCreated", SortOrder="Descending", Limit="500",
                                   Fields="ProviderIds,DateCreated,Overview,Path")
        nove = [i for i in zadnje if not kljucevi(i) & vidjeno]
        for vrsta in ("Movie", "Episode"):
            grupe = grupiraj([i for i in nove if i["Type"] == vrsta], sada)
            if not grupe or (vrsta in kanali and not kanali[vrsta]):
                continue  # kanal trenutačno ne radi: pokušaj opet idući krug
            if vrsta in kanali:
                async for poslano in self.objavi(http, kanali[vrsta], grupe):
                    vidjeno = self.zapamti(vidjeno, poslano)  # nakon svake poruke, da se ne ponovi ako iduća ne prođe
            vidjeno = self.zapamti(vidjeno, grupe)

    def zapamti(self, vidjeno, grupe):
        vidjeno = vidjeno.union(*(kljucevi(i) for g in grupe for i in g))
        self.vidjeno["jellyfin"] = sorted(vidjeno)
        self.spremi()
        return vidjeno

    async def objavi(self, http, kanal, grupe):
        """Svaki naslov dobije svoju karticu. Vraća grupe iz svake poslane poruke."""
        kartice = []
        for g in grupe:
            naslov, tekst, opis = opis_grupe(g)
            kartice.append(discord.Embed(title=naslov[:250], colour=0xAA5CC3,
                                         description=f"**{tekst[:300]}**\n{skrati(opis, 300)}".strip()))
        red = iter(grupe)
        for prva, poruka in enumerate(u_poruke(kartice)):
            dio, slike = [next(red) for _ in poruka], []
            for n, (g, e) in enumerate(zip(dio, poruka)):
                if slika := await self.slika(http, g[0].get("SeriesId") or g[0]["Id"]):
                    slike.append(discord.File(io.BytesIO(slika), f"slika{n}.jpg"))
                    e.set_thumbnail(url=f"attachment://slika{n}.jpg")
            await kanal.send(content=None if prva else "**Novo na serveru**", embeds=poruka, files=slike)
            yield dio

    async def kalendar(self, http, kanal, sada=None, proba=False):
        """Proba objavljuje sve što je u kalendaru, bez pamćenja, i vraća broj naslova."""
        sada = sada or datetime.now().astimezone()
        k, danas = self.postavke["kalendar"], sada.date()
        if not proba and (self.vidjeno.get("kalendar_dan") == str(danas) or sada.hour < k.get("sat", 10)):
            return
        dana, sve, procitano, greske = k.get("dana", 7), [], 0, []
        for ime, citaj in (("sonarr", uskoro_serije), ("radarr", uskoro_filmovi)):
            kljuc = self.tajne.get(f"{ime.upper()}_API_KEY")
            if not (k.get(ime) and kljuc):
                continue
            upit = {"start": str(danas - timedelta(days=1)), "end": str(danas + timedelta(days=dana + 1)),
                    "includeSeries": "true", "unmonitored": "false"}
            try:
                async with http.get(k[ime] + "/api/v3/calendar", params=upit, headers={"X-Api-Key": kljuc}) as r:
                    r.raise_for_status()
                    sve += citaj(await r.json(), danas, dana)
                procitano += 1
            except Exception as e:
                greske.append(f"{ime} {type(e).__name__} {getattr(e, 'status', '')}")
        if greske:
            raise RuntimeError(", ".join(greske))  # pokušaj opet za 15 minuta, bez pola popisa
        if not procitano:
            if proba:
                raise RuntimeError("nema ključa za Sonarr ni Radarr")
            return
        izostavi = [i.casefold() for i in k.get("izostavi", [])]
        sve = [x for x in sve if not any(i in x[2].casefold() for i in izostavi)]
        najavljeno = [] if proba else self.vidjeno.get("kalendar", [])
        nove = sorted((x for x in sve if set(x[0]) - set(najavljeno)), key=lambda x: (x[1], x[2]))
        kartice = []
        for _, d, naslov, tekst, opis, slika in nove:
            e = discord.Embed(title=naslov[:250], colour=0xF1C40F,
                              description=f"**{datum(d)}** · {tekst[:300]}\n{skrati(opis, 300)}".strip())
            kartice.append(e.set_thumbnail(url=slika) if slika else e)
        red = iter(nove)
        for prva, poruka in enumerate(u_poruke(kartice)):
            await kanal.send(content=None if prva else "**Uskoro na serveru**" + (" (proba)" if proba else ""), embeds=poruka)
            poslano = [i for _ in poruka for i in next(red)[0]]
            if not proba:  # nakon svake poruke, da se ne ponovi ako iduća ne prođe
                najavljeno = (najavljeno + [i for i in poslano if i not in najavljeno])[-3000:]
                self.vidjeno["kalendar"] = najavljeno
                self.spremi()
        if proba:
            return len(nove)
        self.vidjeno["kalendar_dan"] = str(danas)
        self.spremi()

    async def slika(self, http, sid):
        try:
            async with http.get(f"{self.server['jellyfin']}/Items/{sid}/Images/Primary",
                                params={"maxHeight": "400", "format": "Jpg"}) as r:
                r.raise_for_status()
                return await r.read()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None

    async def slika_sa_stranice(self, http, veza, izvor):
        """Naslovna slika stranice članka. Otvara se samo stranica istog portala; bez slike članak ide svejedno."""
        def portal(u):
            return (urlsplit(u).hostname or "").split(".")[-2:]
        if portal(veza) != portal(izvor["adresa"]):
            return None
        try:
            async with http.get(veza, headers={"User-Agent": "Mozilla/5.0 (compatible; RSS)"}, max_redirects=3) as r:
                tekst = b""
                while r.status == 200 and len(tekst) < 1_000_000 and (dio := await r.content.read(100_000)):
                    tekst += dio
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None
        for m in re.finditer(r"<meta\b[^>]*>", tekst.decode("utf-8", "replace")):
            if re.search(r"""property=["']og:image["']""", m[0]) and (s := re.search(r"""content=["']([^"']+)""", m[0])):
                return adresa_slike(s[1])

    async def rss(self, http, kanal, izvor):
        zadnje = self.vidjeno.setdefault("rss_vrijeme", {})
        if time.time() - zadnje.get(izvor["adresa"], 0) < izvor.get("svakih_sati", 6) * 3600:
            return
        async with http.get(izvor["adresa"], headers={"User-Agent": "Mozilla/5.0 (compatible; RSS)"}) as r:
            r.raise_for_status()
            sirovo = await r.content.read(3_000_000)
            while dio := await r.content.read(3_000_000):
                sirovo += dio
                if len(sirovo) > 3_000_000:
                    raise ValueError("prevelik odgovor")
        clanci = citaj_rss(sirovo)
        sve = self.vidjeno.setdefault("rss", {})
        prvi_put = izvor["adresa"] not in sve
        vidjeno = sve.get(izvor["adresa"], [])
        novi = [c for c in clanci if c[0] not in vidjeno][:1 if prvi_put else izvor.get("najvise", 3)]
        if novi:
            await kanal.send(embeds=[
                discord.Embed(title=f"📰 {naslov}", url=veza, description=opis or None, colour=0x3498DB)
                .set_footer(text=izvor["ime"]).set_image(url=slika or await self.slika_sa_stranice(http, veza, izvor))
                for _, naslov, veza, opis, slika in reversed(novi)])
            zadnje[izvor["adresa"]] = time.time()
        svi = [c[0] for c in clanci]
        sve[izvor["adresa"]] = (svi + [v for v in vidjeno if v not in svi])[:500]
        self.spremi()
