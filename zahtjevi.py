"""Traženje filmova i serija s Discorda preko Seerra: /film, /serija i /povezi, odobravanje i dojava kad naslov stigne.

Seerr zahtjev uvijek prima u ime računa osobe koja traži, pa vrijede njezina prava i ograničenja u Seerru.
Odobrenja i dodavanje novih korisnika idu privatnom porukom jednoj osobi i samo ona može odlučiti."""
import asyncio
import json
import logging
import secrets
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

import aiohttp
import discord
from discord import app_commands
from yarl import URL

import vrijeme
from novosti import u_poruke

log = logging.getLogger("zahtjevi")
ZLATNA, ZELENA, CRVENA, SIVA = 0xFFB84D, 0x2ECC71, 0xE74C3C, 0x95A5A6
TJEDAN = 7 * 86400
MALA = "https://image.tmdb.org/t/p/w185"
CEKA, ODOBREN, ODBIJEN, NEUSPIO, GOTOV = 1, 2, 3, 4, 5  # stanje zahtjeva u Seerru
NEMA, STIGLO, OBRISANO = (1, None), 5, 7  # stanje naslova u Seerru
STANJA = {2: "🕓 Čeka odobrenje", 3: "⬇️ Zatraženo, skida se", 4: "🟡 Dio je već na serveru", 5: "✅ Već je na serveru", 6: "🚫 Blokirano u Seerru"}
PREGLEDI = {"sadagleda": ("Tko trenutačno gleda i što", False), "skida": ("Što se upravo skida i koliko je ostalo", False),
            "disk": ("Koliko je mjesta ostalo na diskovima", False), "nedavno": ("Zadnje dodani filmovi i serije", True),
            "preporuka": ("Predloži nešto za gledanje", True), "statistika": ("Što se najviše gledalo", True),
            "status": ("Rade li serveri i usluge", False)}  # True = smiju svi
# Naredbe s izborom: (ime polja, opis, {ponuđeno: vrijednost}, vrijednost bez izbora)
IZBORI = {"statistika": ("dana", "Za koliko zadnjih dana, inače 7", {"7 dana": 7, "30 dana": 30}, 7),
          "preporuka": ("vrsta", "Film ili serija, inače bilo što", {"Film": "Movie", "Serija": "Series"}, None)}
SMIJE_ODMAH = {"movie": 2 | 16 | 128 | 256, "tv": 2 | 16 | 128 | 512}  # prava u Seerru kojima zahtjev prolazi bez odobrenja


class Greska(Exception):
    """Poruka je napisana za korisnika."""


def cisto(tekst, najvise=100):
    return discord.utils.escape_markdown(str(tekst or "")[:najvise])


def skrati(tekst, n=100):
    return tekst if len(tekst) <= n else tekst[:n - 1] + "…"


def naslov(d):
    ime = d.get("title") or d.get("name") or "?"
    godina = (d.get("releaseDate") or d.get("firstAirDate") or "")[:4]
    return f"{ime} ({godina})" if godina else ime


def slobodne_sezone(d):
    """[(broj, epizoda)] koje još nitko nije zatražio i kojih nema na serveru."""
    m = d.get("mediaInfo") or {}
    zauzete = {s["seasonNumber"] for s in m.get("seasons") or [] if s.get("status") not in (*NEMA, OBRISANO)}
    zauzete |= {s["seasonNumber"] for z in m.get("requests") or [] if z.get("status") not in (ODBIJEN, GOTOV) and not z.get("is4k")
                for s in z.get("seasons") or []}
    return [(s["seasonNumber"], s.get("episodeCount") or 0) for s in d.get("seasons") or []
            if s["seasonNumber"] > 0 and s.get("episodeCount") and s["seasonNumber"] not in zauzete]


def moze_se(vrsta, d):
    status = (d.get("mediaInfo") or {}).get("status")
    return status != 6 and (bool(slobodne_sezone(d)) if vrsta == "tv" else status in (*NEMA, OBRISANO))


def kartica(vrsta, d):
    k = discord.Embed(title=skrati(("📺 " if vrsta == "tv" else "🎬 ") + naslov(d), 250), description=skrati(d.get("overview") or "Nema opisa.", 700), colour=ZLATNA)
    if zanrovi := ", ".join(z["name"] for z in (d.get("genres") or [])[:4]):
        k.add_field(name="Žanr", value=zanrovi)
    if ocjena := d.get("voteAverage"):
        k.add_field(name="Ocjena", value=f"{ocjena:.1f}".replace(".", ","))
    if vrsta == "tv" and (n := d.get("numberOfSeasons")):
        k.add_field(name="Sezona", value=str(n))
    if (s := (d.get("mediaInfo") or {}).get("status")) in STANJA:
        k.add_field(name="Stanje", value=STANJA[s], inline=False)
    if d.get("posterPath"):
        k.set_image(url="https://image.tmdb.org/t/p/w500" + d["posterPath"])
    return k


def razlog(status, poruka):
    p = (poruka or "").lower()
    if "quota" in p:
        return "Potrošen je tvoj broj zahtjeva u Seerru. Pokušaj ponovno kasnije."
    if "blocklist" in p:
        return "Taj naslov je blokiran u Seerru."
    if "already exists" in p or status == 409:
        return "Taj naslov je već zatražen."
    if "no seasons" in p or status == 202:
        return "Te sezone su već zatražene ili ih već ima."
    if status in (401, 403):
        return "Tvoj Seerr račun nema pravo na taj zahtjev. Javi se administratoru."
    return "Seerr nije prihvatio zahtjev. Pokušaj ponovno kasnije."


class Seerr:
    def __init__(self, http, adresa, kljuc):
        self.http, self.adresa, self.kljuc = http, adresa.rstrip("/") + "/api/v1/", kljuc

    async def zovi(self, put, za=None, tijelo=None, metoda=None):
        z = {"X-Api-Key": self.kljuc}
        if za is not None:
            z["X-API-User"] = str(int(za))
        try:
            async with self.http.request(metoda or ("POST" if tijelo is not None else "GET"), URL(self.adresa + put, encoded=True),
                                         headers=z, json=tijelo, allow_redirects=False) as o:
                d = await o.json(content_type=None) if o.status != 204 else {}
                if o.status in (200, 201):
                    return d
                poruka = d.get("message") if isinstance(d, dict) else ""
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            log.warning("Seerr %s: %s", put.split("?")[0], type(e).__name__)
            raise Greska("Seerr trenutačno ne odgovara. Pokušaj ponovno za koju minutu.") from None
        g = Greska(razlog(o.status, poruka))
        g.status = o.status
        raise g

    async def trazi(self, vrsta, upit, za):
        d = await self.zovi(f"search?query={quote(upit, safe='')}&page=1&language=en", za)
        return [x for x in d.get("results", []) if x.get("mediaType") == vrsta][:25]

    async def detalji(self, vrsta, tmdb, za):
        put = f"{'tv' if vrsta == 'tv' else 'movie'}/{int(tmdb)}?language="
        d = await self.zovi(put + "en", za)
        try:
            d["overview"] = (await self.zovi(put + "hr", za)).get("overview") or d.get("overview")
        except Greska:
            pass
        return d

    async def novi_korisnik(self, clan, ime):
        """Seerr traži lozinku, pa dobije nasumičnu koju nitko ne zna. Smije samo tražiti, a svaki zahtjev čeka odobrenje."""
        oznaka = f"discord-{int(clan)}"
        u = next((u for u in await self.racuni() if (u.get("email") or "").lower() == oznaka), None)
        if not u:
            u = await self.zovi("user", tijelo={"email": oznaka, "username": ime[:50], "password": secrets.token_urlsafe(32)})
        await self.zovi(f"user/{int(u['id'])}/settings/permissions", tijelo={"permissions": 32})
        return {**u, "permissions": 32}

    async def racuni(self):
        return (await self.zovi("user?take=500&skip=0&sort=displayname"))["results"]


def ime_racuna(u):
    return u.get("displayName") or u.get("username") or u.get("jellyfinUsername") or f"račun {u['id']}"


class Prozor(discord.ui.View):
    """Privatna poruka s izborom. Nakon 10 minuta prestaje raditi."""
    def __init__(self, z):
        super().__init__(timeout=600)
        self.z = z

    async def on_error(self, i, e, item):
        await self.z.greska(i, e)


class IzborNaslova(Prozor):
    def __init__(self, z, vrsta, rezultati):
        super().__init__(z)
        self.vrsta = vrsta
        self.izbor = discord.ui.Select(placeholder="Odaberi naslov…", options=[
            discord.SelectOption(label=skrati(naslov(r)), value=str(r["id"]),
                                 description=skrati(STANJA.get((r.get("mediaInfo") or {}).get("status")) or r.get("overview") or "", 100) or None)
            for r in rezultati])
        self.izbor.callback = self.odabrano
        self.add_item(self.izbor)

    async def odabrano(self, i):
        await i.response.defer()
        d = await self.z.seerr.detalji(self.vrsta, self.izbor.values[0], self.z.veza(i.user.id))
        await i.edit_original_response(content=None, embed=kartica(self.vrsta, d), view=Potvrda(self.z, self.vrsta, d, self))


class Potvrda(Prozor):
    def __init__(self, z, vrsta, d, natrag):
        super().__init__(z)
        self.vrsta, self.d, self.natrag, self.sezone = vrsta, d, natrag, None
        moze = moze_se(vrsta, d)
        if vrsta == "tv" and moze:
            self.slobodne = [n for n, _ in slobodne_sezone(d)]
            prikaz = slobodne_sezone(d)[-24:]  # Discord dopušta 25 stavki
            self.izbor = discord.ui.Select(placeholder="Odaberi sezone…", min_values=1, max_values=len(prikaz) + 1, options=[
                discord.SelectOption(label="Sve što nedostaje", value="sve"),
                *(discord.SelectOption(label=f"Sezona {n}", value=str(n), description=f"Epizoda: {e}") for n, e in prikaz)])
            self.izbor.callback = self.odabrane
            self.add_item(self.izbor)
        self.gumb = discord.ui.Button(label="Zatraži", style=discord.ButtonStyle.success, disabled=vrsta == "tv")
        self.gumb.callback = self.zatrazi
        if moze:
            self.add_item(self.gumb)
        nazad = discord.ui.Button(label="Natrag na popis", style=discord.ButtonStyle.secondary)
        nazad.callback = self.vrati
        self.add_item(nazad)

    async def odabrane(self, i):
        v = self.izbor.values
        self.sezone = self.slobodne if "sve" in v else sorted(int(x) for x in v)
        for o in self.izbor.options:
            o.default = o.value in v
        self.gumb.disabled = False
        await i.response.edit_message(view=self)

    async def vrati(self, i):
        await i.response.edit_message(content="Što tražiš?", embed=None, view=self.natrag)

    async def zatrazi(self, i):
        await i.response.edit_message(view=None)  # drugi klik više nema na što kliknuti
        tekst = await self.z.posalji_zahtjev(i, self.vrsta, self.d, self.sezone)
        await i.edit_original_response(content=tekst)


class IzborRacuna(Prozor):
    """Administrator bira Seerr račun za člana. Računa može biti više od 25, pa je izbornika do pet."""
    def __init__(self, z, clan, ime, racuni):
        super().__init__(z)
        self.clan, self.ime = clan, ime
        self.imena = {str(u["id"]): u for u in racuni[:125]}
        for n in range(0, len(racuni[:125]), 25):
            dio = racuni[n:n + 25]
            izbor = discord.ui.Select(placeholder=skrati(f"{ime_racuna(dio[0])} … {ime_racuna(dio[-1])}", 150),
                                      options=[discord.SelectOption(label=skrati(ime_racuna(u)), value=str(u["id"])) for u in dio])
            izbor.callback = lambda i, izbor=izbor: self.odabrano(i, izbor.values[0])
            self.add_item(izbor)

    async def odabrano(self, i, rid):
        if i.user.id != await self.z.vlasnik():
            raise Greska("To može samo administrator.")
        await i.response.edit_message(content="Povezujem…", view=None)
        async with self.z.brava:
            tekst = await self.z.povezi(self.clan, self.ime, self.imena[rid])
        await i.edit_original_response(content=tekst)


class Gumb(discord.ui.DynamicItem[discord.ui.Button], template=r"pulse:(?P<sto>odobri|odbij|dodaj|povezi|otkloni):(?P<id>[0-9]{1,21})"):
    """Gumbi u privatnoj poruci rade i nakon ponovnog pokretanja, jer sve što trebaju piše u njima."""
    IZGLED = {"odobri": ("Odobri", discord.ButtonStyle.success), "odbij": ("Odbij", discord.ButtonStyle.danger),
              "dodaj": ("Dodaj korisnika", discord.ButtonStyle.success), "povezi": ("Već ima Seerr račun", discord.ButtonStyle.secondary),
              "otkloni": ("Odbij", discord.ButtonStyle.danger)}

    def __init__(self, sto, id_):
        self.sto, self.id_ = sto, int(id_)
        super().__init__(discord.ui.Button(label=self.IZGLED[sto][0], style=self.IZGLED[sto][1], custom_id=f"pulse:{sto}:{id_}"))

    @classmethod
    async def from_custom_id(cls, i, item, m):
        return cls(m["sto"], m["id"])

    async def callback(self, i):
        z = i.client.zahtjevi
        if z is None:
            return await i.response.send_message("Zahtjevi su isključeni.", ephemeral=True)
        try:
            await i.response.defer()  # kartica se uređuje sama
            if i.user.id != await z.vlasnik():
                raise Greska("To može samo administrator.")
            if self.sto == "povezi":
                if not (m := z.molba(self.id_)):
                    raise Greska("O tom korisniku je već odlučeno.")
                tekst = await z.ponudi_racune(i, self.id_, m["ime"])
            elif self.sto in ("odobri", "odbij"):
                tekst = await z.odluci(self.id_, self.sto == "odobri")
            else:
                tekst = await z.novi_clan(self.id_, self.sto == "dodaj")
            if tekst:
                await i.followup.send(tekst, ephemeral=True)
        except Exception as e:
            await z.greska(i, e)


def gumbi(*popis):
    v = discord.ui.View(timeout=None)
    for sto, id_ in popis:
        v.add_item(Gumb(sto, id_))
    return v


class Zahtjevi:
    def __init__(self, klijent, http, postavke, kljuc, putanja):
        self.klijent, self.o, self.putanja = klijent, postavke, Path(putanja)
        self.seerr = Seerr(http, postavke["seerr"], kljuc) if kljuc else None
        self.http = http
        self.pregledi = {}  # ime naredbe: funkcija koja vraća kartice, upisuje ih pulse.py
        self.brava, self.vlasnik_id = asyncio.Lock(), int(postavke["odobrava"] or 0)
        try:
            self.p = json.loads(self.putanja.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.p = {}
        self.p.setdefault("ukupno", {"movie": 0, "tv": 0})

    def spremi(self):
        tmp = self.putanja.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.p, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.putanja)

    # ---------- naredbe
    def naredbe(self):
        stablo = app_commands.CommandTree(self.klijent)

        @stablo.command(name="film", description="Zatraži film")
        @app_commands.describe(naziv="Naziv filma")
        async def film(i: discord.Interaction, naziv: app_commands.Range[str, 1, 100]):
            await self.trazi(i, "movie", naziv)

        @stablo.command(name="serija", description="Zatraži seriju")
        @app_commands.describe(naziv="Naziv serije")
        async def serija(i: discord.Interaction, naziv: app_commands.Range[str, 1, 100]):
            await self.trazi(i, "tv", naziv)

        @stablo.command(name="vrijeme", description="Vrijeme sada i prognoza za četiri dana")
        @app_commands.describe(grad="Grad, po želji i država: Rijeka, Hrvatska")
        async def vrijeme_(i: discord.Interaction, grad: app_commands.Range[str, 1, 80]):
            await i.response.defer(ephemeral=True, thinking=True)
            try:
                kartica = await vrijeme.prognoza(self.http, grad)
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                log.warning("Vrijeme: %s %s", type(e).__name__, getattr(e, "status", ""))
                raise Greska("Prognoza trenutačno nije dostupna. Pokušaj ponovno za koju minutu.") from None
            if not kartica:
                raise Greska(f"Ne nalazim grad „{cisto(grad)}“.")
            await i.followup.send(embed=kartica, ephemeral=True)

        @stablo.command(name="povezi", description="Poveži člana s njegovim Seerr računom")
        @app_commands.describe(clan="Član Discorda", ukloni="Ukloni vezu, pa član više ne može tražiti")
        @app_commands.default_permissions(manage_guild=True)
        async def povezi(i: discord.Interaction, clan: discord.User, ukloni: bool = False):
            await i.response.defer(ephemeral=True, thinking=True)
            if i.user.id != await self.vlasnik():
                raise Greska("To može samo administrator.")
            if ukloni:
                bio = self.p.get("clanovi", {}).pop(str(clan.id), None)
                self.spremi()
                await i.followup.send("Veza je uklonjena." if bio else "Taj član nije ni bio povezan.", ephemeral=True)
            else:
                await self.ponudi_racune(i, clan.id, clan.display_name)

        for ime, (opis, svima) in PREGLEDI.items():
            stablo.add_command(self.pregled(ime, opis, svima))

        @stablo.error
        async def greska(i, e):
            await self.greska(i, getattr(e, "original", e))
        return stablo

    async def greska(self, i, e):
        if not isinstance(e, Greska):
            log.error("Zahtjev nije uspio: %s", type(e).__name__, exc_info=e)
        tekst = str(e) if isinstance(e, Greska) else "Nešto nije uspjelo. Pokušaj ponovno."
        try:
            if i.response.is_done():
                await i.followup.send(tekst, ephemeral=True)
            else:
                await i.response.send_message(tekst, ephemeral=True)
        except discord.HTTPException:
            pass  # prozor je u međuvremenu istekao

    def pregled(self, ime, opis, svima):
        """Naredba koja samo pokaže podatke. Odgovor vidi samo onaj tko ju je pokrenuo."""
        async def pokazi(i, *izbor):
            await i.response.defer(ephemeral=True, thinking=True)
            je_vlasnik = i.user.id == await self.vlasnik()
            if not svima and not je_vlasnik:
                raise Greska("To može samo administrator.")
            r = await self.pregledi[ime](*izbor, *([je_vlasnik] if izbor else []))
            kartice, slike = r if isinstance(r, tuple) else (r, [])  # slike pripadaju prvoj poruci
            for n, poruka in enumerate(u_poruke(kartice)):
                await i.followup.send(embeds=poruka, ephemeral=True, **({"files": slike} if slike and not n else {}))
        if ime in IZBORI:
            polje, objasnjenje, ponuda, inace = IZBORI[ime]

            @app_commands.rename(izbor=polje)
            @app_commands.describe(izbor=objasnjenje)
            @app_commands.choices(izbor=[app_commands.Choice(name=k, value=k) for k in ponuda])
            async def naredba(i: discord.Interaction, izbor: str = ""):
                await pokazi(i, ponuda.get(izbor, inace))
        else:
            async def naredba(i: discord.Interaction):
                await pokazi(i)
        if not svima:
            naredba = app_commands.default_permissions(manage_guild=True)(naredba)
        return app_commands.Command(name=ime, description=opis, callback=naredba)

    # ---------- tko je tko
    async def vlasnik(self):
        """Jedina osoba koja odobrava: upisana u postavkama, inače vlasnik Discord servera."""
        if not self.vlasnik_id:
            self.vlasnik_id = (await self.klijent.fetch_guild((await self.kanal()).guild.id)).owner_id
        return self.vlasnik_id

    def kanal(self):
        return self.klijent.fetch_channel(int(self.o["kanal"]))

    async def privatno(self):
        return await (await self.klijent.fetch_user(await self.vlasnik())).create_dm()

    async def kartica_vlasniku(self, poruka, k, popis=()):
        """Pošalje novu ili uredi postojeću privatnu poruku i vrati njezin broj."""
        if poruka:
            await (await self.privatno()).get_partial_message(poruka).edit(embed=k, view=gumbi(*popis) if popis else None)
            return poruka
        return (await (await self.privatno()).send(embed=k, **({"view": gumbi(*popis)} if popis else {}))).id

    def veza(self, clan):
        """Broj Seerr računa ili None. None smije samo u pretragu, nikad u slanje zahtjeva."""
        return (self.p.get("clanovi", {}).get(str(clan)) or {}).get("racun")

    def molba(self, clan):
        m = self.p.get("mole", {}).get(str(clan))
        return m if m and "id" in m else None

    async def trazi(self, i, vrsta, upit):
        if not self.seerr:
            raise Greska("Zahtjevi još nisu podešeni: nedostaje Seerr ključ.")
        if str(i.channel_id) != self.o["kanal"]:
            raise Greska(f"Filmove i serije možeš tražiti u kanalu <#{self.o['kanal']}>.")
        await i.response.defer(ephemeral=True, thinking=True)
        if not self.veza(i.user.id):
            if i.user.id == await self.vlasnik():
                return await self.ponudi_racune(i, i.user.id, i.user.display_name)
            self.smije_moliti(i.user.id)
        rezultati = await self.seerr.trazi(vrsta, upit.strip() or "?", self.veza(i.user.id))
        if not rezultati:
            raise Greska(f"Nema rezultata za „{cisto(upit)}“. Probaj izvorni, engleski naslov.")
        await i.followup.send("Što tražiš?", view=IzborNaslova(self, vrsta, rezultati), ephemeral=True)

    def smije_moliti(self, clan):
        if self.molba(clan):
            raise Greska("Tvoj prvi zahtjev još čeka da te administrator doda. Javit ću ti u kanalu.")
        if time.time() - self.p.get("mole", {}).get(str(clan), {}).get("odbijen", 0) < 86400:
            raise Greska("Administrator te nije dodao. Možeš pokušati ponovno sutra.")

    async def ponudi_racune(self, i, clan, ime):
        if not self.seerr:
            raise Greska("Nedostaje Seerr ključ. Upiši ga u Pulseu, na kartici Postavke.")
        racuni = await self.seerr.racuni()
        sada = self.p.get("clanovi", {}).get(str(clan))
        await i.followup.send(f"Koji je Seerr račun od **{cisto(ime)}**?" + (f" Sada: {cisto(sada['seerr'])}." if sada else ""),
                              view=IzborRacuna(self, clan, ime[:80], racuni), ephemeral=True)

    async def povezi(self, clan, ime, u):
        """Zove se pod bravom. Ako osoba već čeka s prvim zahtjevom, odmah ga preda."""
        self.p.setdefault("clanovi", {})[str(clan)] = {"racun": int(u["id"]), "ime": ime, "seerr": ime_racuna(u)}
        m = self.molba(clan)
        self.p.get("mole", {}).pop(str(clan), None)
        self.spremi()
        prava = int(u.get("permissions") or 0)
        odmah = [t for v, t in (("movie", "filmovi"), ("tv", "serije")) if prava & SMIJE_ODMAH[v]]
        tekst = f"✅ **{cisto(ime)}** je povezan s računom **{cisto(ime_racuna(u))}**.\n" \
            + (f"Bez odobrenja prolaze: {' i '.join(odmah)}, jer tako piše u Seerru." if odmah else "Zahtjevi čekaju odobrenje.")
        if m:
            try:
                await self.predaj(clan, ime, m["vrsta"], m["id"], m["naslov"], m["slika"], m["sezone"], m.get("poruka"))
            except Greska as e:
                await self.uredi(m.get("poruka"), discord.Embed(title=skrati(f"⚠️ {self.opis(m)}", 250), colour=SIVA,
                                 description=f"**{cisto(ime)}** je dodan, ali zahtjev nije poslan: {e}"))
                await self.javi_clanu(clan, discord.Embed(title=skrati(self.opis(m), 250), colour=SIVA, description=f"Administrator te dodao. {e}"))
        return tekst

    async def novi_clan(self, clan, da):
        async with self.brava:
            if not (m := self.molba(clan)):
                return "O tom korisniku je već odlučeno."
            if da:
                await self.povezi(clan, m["ime"], await self.seerr.novi_korisnik(clan, m["ime"]))
                return None
            self.p["mole"][str(clan)] = {"odbijen": time.time()}
            self.spremi()
            await self.uredi(m.get("poruka"), discord.Embed(title=skrati(f"❌ {self.opis(m)}", 250), colour=CRVENA,
                             description=f"**{cisto(m['ime'])}** nije dodan."))
            await self.javi_clanu(clan, discord.Embed(title=skrati(f"❌ {self.opis(m)}", 250), colour=SIVA, description="Zahtjev je odbijen."))

    # ---------- zahtjev
    async def posalji_zahtjev(self, i, vrsta, d, sezone):
        clan, ime = i.user.id, i.user.display_name[:80]
        async with self.brava:  # da dva brza klika ne prođu pokraj ograničenja
            if self.veza(clan):
                return await self.predaj(clan, ime, vrsta, d["id"], naslov(d)[:200], d.get("posterPath"), sezone)
            self.smije_moliti(clan)
            m = {"ime": ime, "vrsta": vrsta, "id": int(d["id"]), "naslov": naslov(d)[:200], "slika": d.get("posterPath"), "sezone": sezone}
            k = discord.Embed(title=skrati(f"👤 Novi korisnik: {cisto(ime)}", 250), colour=ZLATNA,
                              description=f"<@{clan}> još nema Seerr račun, a traži:\n**{cisto(self.opis(m), 200)}**\n\n"
                                          "Kad ga dodaš, o samom naslovu odlučuješ posebno.")
            if m["slika"]:
                k.set_thumbnail(url=MALA + m["slika"])
            try:
                m["poruka"] = await self.kartica_vlasniku(None, k, (("dodaj", clan), ("povezi", clan), ("otkloni", clan)))
            except discord.HTTPException as e:
                log.warning("Privatna poruka administratoru nije poslana, provjeri dopušta li Discord privatne poruke članova servera: %s", e)
                raise Greska("Ne mogu obavijestiti administratora. Javi mu se izravno.") from None
            self.p.setdefault("mole", {})[str(clan)] = m
            self.spremi()
        return "📨 Zahtjev je poslan. Prvo te administrator mora dodati, a zatim odlučuje o naslovu. Javit ću ti u kanalu."

    async def predaj(self, clan, ime, vrsta, tmdb, naziv, slika, sezone, poruka=None):
        """Šalje zahtjev Seerru u ime računa te osobe. Zove se pod bravom."""
        if not (racun := self.veza(clan)):
            raise Greska("Tvoj Discord nije povezan sa Seerr računom.")
        sada, kljuc = time.time(), str(clan)
        nedavni = [t for t in self.p.get("vremena", {}).get(kljuc, []) if t > sada - TJEDAN]
        if self.o["tjedno"] and len(nedavni) >= self.o["tjedno"] and clan != await self.vlasnik():
            kad = discord.utils.format_dt(discord.utils.utcnow() + timedelta(seconds=nedavni[0] + TJEDAN - sada), "R")
            raise Greska(f"Ovaj tjedan imaš već {len(nedavni)} zahtjeva, a to je najviše. Sljedeći možeš poslati {kad}.")
        tijelo = {"mediaType": vrsta, "mediaId": int(tmdb)}
        if vrsta == "tv":
            tijelo["seasons"] = sezone
        o = await self.seerr.zovi("request", racun, tijelo)
        self.p.setdefault("vremena", {})[kljuc] = [*nedavni, sada]
        self.p["ukupno"][vrsta] += 1
        z = {"clan": clan, "ime": ime, "vrsta": vrsta, "naslov": naziv, "sezone": sezone if vrsta == "tv" else None,
             "slika": slika, "status": o["status"], "sat": sada, "poruka": poruka}
        self.p.setdefault("zahtjevi", {})[str(o["id"])] = z
        self.spremi()
        ceka = o["status"] == CEKA
        if ceka or poruka:
            k = discord.Embed(title=skrati(f"{'📨' if ceka else '✅'} {self.opis(z)}", 250), colour=ZLATNA if ceka else ZELENA,
                              description=f"Traži <@{clan}> ({cisto(ime)})" + ("" if ceka else "\nProšlo je bez odobrenja, jer tako piše u Seerru."))
            if slika:
                k.set_thumbnail(url=MALA + slika)
            try:
                z["poruka"] = await self.kartica_vlasniku(poruka, k, (("odobri", o["id"]), ("odbij", o["id"])) if ceka else ())
                self.spremi()
            except discord.HTTPException as e:
                log.warning("Zahtjev čeka u Seerru, ali privatna poruka administratoru nije poslana: %s", e)
        if ceka:
            return "📨 Zahtjev je poslan i čeka odobrenje. Javit ću ti u kanalu."
        return "✅ Zatraženo. Javit ću ti u kanalu kad stigne na server."

    def opis(self, z):
        if not z["sezone"]:
            return z["naslov"]
        return f"{z['naslov']}, sezon{'a' if len(z['sezone']) == 1 else 'e'} {', '.join(map(str, z['sezone']))}"

    async def uredi(self, poruka, k):
        if poruka:
            try:
                await self.kartica_vlasniku(poruka, k)
            except discord.HTTPException as e:
                log.info("Privatna poruka nije uređena: %s", e)

    async def javi_clanu(self, clan, k):
        await (await self.kanal()).send(content=f"<@{clan}>", embed=k, allowed_mentions=discord.AllowedMentions(users=[discord.Object(clan)]))

    async def odluci(self, id_, da):
        async with self.brava:
            if not self.seerr:
                raise Greska("Nedostaje Seerr ključ.")
            sada = await self.seerr.zovi(f"request/{id_}")
            if vec := sada["status"] != CEKA:
                await self.promjena(str(id_), sada)
            else:
                await self.promjena(str(id_), await self.seerr.zovi(f"request/{id_}/{'approve' if da else 'decline'}", metoda="POST"))
            return "O tom zahtjevu je već odlučeno." if vec else None

    async def promjena(self, id_, sada):
        """Usporedi sa zadnjim poznatim stanjem, uredi karticu i javi osobi koja je tražila."""
        z = self.p.get("zahtjevi", {}).get(id_)
        if not z:
            return
        s = GOTOV if z["vrsta"] == "movie" and sada["status"] == ODOBREN and (sada.get("media") or {}).get("status") == STIGLO else sada["status"]
        if s == z["status"]:
            return
        prije, z["status"] = z["status"], s
        if s in (ODBIJEN, GOTOV):
            del self.p["zahtjevi"][id_]
        self.spremi()  # prvo zapamti, da se zbog kvara Discorda ista poruka ne ponavlja
        if prije == CEKA and z.get("poruka"):
            tekst, boja = ("Odbijeno", CRVENA) if s == ODBIJEN else ("Odobreno", ZELENA)
            await self.uredi(z["poruka"], discord.Embed(title=skrati(("❌ " if s == ODBIJEN else "✅ ") + self.opis(z), 250), colour=boja,
                                                        description=f"Traži <@{z['clan']}> ({cisto(z['ime'])})\n{tekst}"))
        if s == NEUSPIO:
            await self.kartica_vlasniku(None, discord.Embed(title=skrati(f"⚠️ {self.opis(z)}", 250), colour=CRVENA,
                                        description="Seerr nije uspio predati zahtjev Sonarru ili Radarru. Pogledaj ga u Seerru."))
            return
        poruka = {ODBIJEN: ("❌", "Zahtjev je odbijen.", SIVA), GOTOV: ("🍿", "Stiglo je na server!", ZELENA),
                  ODOBREN: ("✅", "Zahtjev je odobren. Javim kad stigne.", ZELENA)}.get(s)
        if poruka and not (s == ODOBREN and prije != CEKA):
            k = discord.Embed(title=skrati(f"{poruka[0]} {self.opis(z)}", 250), description=poruka[1], colour=poruka[2])
            if z.get("slika"):
                k.set_thumbnail(url=MALA + z["slika"])
            await self.javi_clanu(z["clan"], k)

    async def krug(self):
        """Pregleda otvorene zahtjeve, pa se vidi i ono što je odlučeno u samom Seerru."""
        if not self.seerr:
            return
        for id_ in list(self.p.get("zahtjevi", {})):
            async with self.brava:
                try:
                    await self.promjena(id_, await self.seerr.zovi(f"request/{id_}"))
                except Greska as e:
                    if getattr(e, "status", 0) != 404:
                        return log.warning("Zahtjevi: %s", e)
                    self.p["zahtjevi"].pop(id_, None)  # obrisan je u Seerru
                    self.spremi()
                except discord.HTTPException as e:
                    log.warning("Zahtjevi, Discord: %s", e)

    async def vrti(self):
        stablo = self.naredbe()
        prijavljeno = False
        while True:
            try:
                if not prijavljeno:
                    server = discord.Object((await self.kanal()).guild.id)
                    stablo.copy_global_to(guild=server)
                    await stablo.sync(guild=server)
                    self.p["server"], prijavljeno = server.id, True
                    self.spremi()
                await self.krug()
            except Exception:
                log.exception("Zahtjevi nisu uspjeli")
            await asyncio.sleep(120)

    async def ukloni_naredbe(self):
        """Kad se zahtjevi isključe, naredbe nestanu i s Discorda."""
        if s := self.p.get("server"):
            await app_commands.CommandTree(self.klijent).sync(guild=discord.Object(s))
            del self.p["server"]
            self.spremi()
