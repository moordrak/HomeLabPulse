"""Čitanje i provjera postavki. Isto koriste bot i web sučelje, pa stranica ne može spremiti nešto što bot ne razumije."""
import json
import re
import tomllib
from pathlib import Path

POLJA = ("procesor", "grafika", "memorija", "pohrana", "mreza", "uptime")
BROJKE = {
    "status": "🟢 · Status: Sve radi",
    "clanova": "👥 · Članova: {broj}",
    "online": "📶 · Online: {broj}",
    "racuna": "🟪 · Jellyfin računa: {broj}",
    "gleda": "🍿 · Sada gleda: {broj}",
}
STATUS_PAD = "🔴 · Ne radi: {broj}"


class Greska(ValueError):
    pass

ROUTER = "192.0.2.1"  # 192.0.2.x su adrese za primjere, svatko upisuje svoje
OBAVIJESTI = {"filmovi": "Kanal za nove filmove", "serije": "Kanal za nove serije", "alarmi": "Kanal za alarme",
              "prijetnje": "Kanal za prijetnje", "zastoj": "Kanal za zapela preuzimanja",
              "skidanje": "Kanal za seedboxove"}
NZBGET = "http://192.0.2.30:6789"
SEERR = "http://192.0.2.30:5055"

PROGRAMI = {"sonarr": "Sonarr", "radarr": "Radarr"}
JAVI = {"dodano": True, "obrisano": True, "rucno": True, "problem": True, "verzija": True,  # zadano uključeno
        "preuzima": False, "stiglo": False, "preimenovano": False, "datoteka": False}


def ucitaj(putanja):
    p = Path(putanja)
    if p.suffix == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    return tomllib.loads(p.read_text(encoding="utf-8"))


def _tekst(v, sto, najvise=100, prazno=False):
    if not isinstance(v, str) or len(v.strip()) > najvise or (not v.strip() and not prazno) \
            or any(ord(z) < 32 for z in v):
        raise Greska(f"{sto}: upiši tekst do {najvise} znakova")
    return v.strip()


def _broj(v, sto, od, do):
    if isinstance(v, bool) or not isinstance(v, int) or not od <= v <= do:
        raise Greska(f"{sto}: upiši broj od {od} do {do}")
    return v


def _adresa(v, sto):
    v = _tekst(v, sto, 500)
    if not re.fullmatch(r"https?://[^\s/@]+(/\S*)?", v):
        raise Greska(f"{sto}: adresa mora počinjati s http:// ili https://")
    return v


def _id(v, sto):
    if not re.fullmatch(r"\d{15,21}", str(v)):
        raise Greska(f"{sto}: ID kanala je broj od 15 do 21 znamenke")
    return str(v)  # tekst, jer preglednik ovako velike brojeve zaokružuje


def _popis(v, sto, najvise):
    if not isinstance(v, list) or len(v) > najvise:
        raise Greska(f"{sto}: najviše {najvise}")
    return v


def _jedinstveno(imena, sto):
    if len({i.casefold() for i in imena}) != len(imena):
        raise Greska(f"{sto}: dva puta isto ime")


def provjeri(p):
    """Vraća potpune, očišćene postavke ili baca Greska s porukom za korisnika."""
    if not isinstance(p, dict):
        raise Greska("Postavke nisu u dobrom obliku")
    try:
        return _provjeri(p)
    except (KeyError, TypeError, AttributeError) as e:
        raise Greska(f"Nedostaje ili je krivo polje: {e}") from None


def _provjeri(p):
    poruke, brojke, n = p.get("poruke", {}), p.get("brojke", {}), p.get("novosti") or {}
    kal = n.get("kalendar", {})
    izlaz = {
        "kanal_id": _id(p["kanal_id"], "Kanal sa statusom"),
        "kategorija_id": _id(p["kategorija_id"], "Kategorija s brojkama") if p.get("kategorija_id") else "",
        "interval_s": _broj(p.get("interval_s", 60), "Osvježavanje", 30, 3600),
        "promasaja_do_dojave": _broj(p.get("promasaja_do_dojave", 3), "Dojava ispada", 1, 60),
        "poruke": {"detalji": bool(poruke.get("detalji", True)),
                   "polja": [x for x in POLJA if x in poruke.get("polja", POLJA)]},
        "brojke": {}, "server": [], "grupa": [],
    }
    if izlaz["poruke"]["detalji"] and not izlaz["poruke"]["polja"]:
        raise Greska("Podaci o stroju: odaberi barem jedan podatak ili ih isključi")
    for k, zadano in BROJKE.items():
        b = brojke.get(k, {})
        izlaz["brojke"][k] = {"ukljuceno": bool(b.get("ukljuceno", True)),
                              "tekst": _tekst(b.get("tekst", zadano), "Tekst brojke", 80)}
        if k != "status" and "{broj}" not in izlaz["brojke"][k]["tekst"]:
            raise Greska(f"Tekst „{izlaz['brojke'][k]['tekst']}“ mora sadržavati {{broj}}")
    pad = _tekst(brojke.get("status", {}).get("tekst_pad", STATUS_PAD), "Tekst pri ispadu", 80)
    izlaz["brojke"]["status"]["tekst_pad"] = pad

    for s in _popis(p["server"], "Serveri", 10):
        ime = _tekst(s["ime"], "Ime servera", 20)
        if not re.fullmatch(r"[A-Za-z0-9_]+", ime):
            raise Greska("Ime servera: samo slova bez kvačica, brojke i _")
        diskovi = {_tekst(a, "Putanja diska", 200): _tekst(b, "Ime diska", 40) for a, b in s.get("diskovi", {}).items()}
        novi = {"ime": ime, "jellyfin": _adresa(s["jellyfin"], f"{ime} Jellyfin"),
                "glances": _adresa(s["glances"], f"{ime} Glances"), "diskovi": diskovi}
        if s.get("mreza"):
            novi["mreza"] = _tekst(s["mreza"], "Mrežno sučelje", 30)
        if s.get("temperatura") == "lokalno":
            novi["temperatura"] = "lokalno"
        if s.get("nvidia"):
            novi["nvidia"] = _adresa(s["nvidia"], f"{ime} grafička")
        izlaz["server"].append(novi)
    if not izlaz["server"]:
        raise Greska("Mora ostati barem jedan server")
    for g in _popis(p.get("grupa", []), "Grupe usluga", 8):
        ime = _tekst(g["ime"], "Ime grupe", 40)
        if len(g["usluge"]) > 25:
            raise Greska(f"{ime}: najviše 25 usluga")
        izlaz["grupa"].append({"ime": ime, "usluge": {
            _tekst(a, "Ime usluge", 40): _adresa(b, a) for a, b in g["usluge"].items()}})
    if len(izlaz["server"]) + len(izlaz["grupa"]) > 10:
        raise Greska("Discord dopušta najviše 10 kartica (servera i grupa zajedno)")
    _jedinstveno([s["ime"] for s in izlaz["server"]] + [u for g in izlaz["grupa"] for u in g["usluge"]],
                 "Serveri i usluge")

    if n:
        rss = [{"ime": _tekst(r["ime"], "Ime izvora", 60), "adresa": _adresa(r["adresa"], r["ime"]),
                "ukljuceno": bool(r.get("ukljuceno", True)),
                "najvise": _broj(r.get("najvise", 3), f"{r['ime']}: najviše članaka", 1, 10),
                "svakih_sati": _broj(r.get("svakih_sati", 24), f"{r['ime']}: razmak u satima", 1, 168)}
               for r in _popis(n.get("rss", []), "Izvori članaka", 10)]
        _jedinstveno([r["adresa"] for r in rss], "Izvori članaka")
        izlaz["novosti"] = {
            "kanal": _id(n["kanal"], "Kanal za najave"),
            "kanal_clanaka": _id(n["kanal_clanaka"], "Kanal za članke") if n.get("kanal_clanaka") else "",
            "samo_mape": [_tekst(m, "Mapa", 200) for m in _popis(n.get("samo_mape", []), "Mape", 10) if m != ""] or [""],
            "pocetno_sati": _broj(n.get("pocetno_sati", 0), "Početni sati", 0, 72),
            "kalendar": {"ukljuceno": bool(kal.get("ukljuceno", True)), "dana": _broj(kal.get("dana", 7), "Dana unaprijed", 1, 30),
                         "sat": _broj(kal.get("sat", 10), "Sat objave", 0, 23),
                         "sonarr": _adresa(kal["sonarr"], "Sonarr"), "radarr": _adresa(kal["radarr"], "Radarr"),
                         "izostavi": [_tekst(i, "Izostavljena serija", 100)
                                      for i in _popis(kal.get("izostavi", []), "Izostavljene serije", 100)]},
            "rss": rss}

    o = p.get("obavijesti") or {}
    izlaz["obavijesti"] = {"router": _tekst(o.get("router", ROUTER), "Adresa routera", 100)}
    for k, ime in OBAVIJESTI.items():
        s = o.get(k) or {}
        ukljuceno = bool(s.get("ukljuceno", False))
        izlaz["obavijesti"][k] = {"ukljuceno": ukljuceno,
                                  "kanal": _id(s.get("kanal"), ime) if ukljuceno or s.get("kanal") else ""}
    for k, ime in PROGRAMI.items():
        s = o.get(k) or {}
        ukljuceno = bool(s.get("ukljuceno", False))
        izlaz["obavijesti"][k] = {"ukljuceno": ukljuceno, "kanal": _id(s.get("kanal"), ime) if ukljuceno or s.get("kanal") else "",
                                  "javi": {v: bool((s.get("javi") or {}).get(v, zadano)) for v, zadano in JAVI.items()}}
    s = o.get("skidanje") or {}
    izlaz["obavijesti"]["skidanje"].update(
        uzivo=bool(s.get("uzivo", True)), pocetak=bool(s.get("pocetak", False)), i_arr=bool(s.get("i_arr", False)),
        seedbox=[{"ime": _tekst(b["ime"], "Ime seedboxa", 40), "adresa": _adresa(b["adresa"], b["ime"]),
                  "ukljuceno": bool(b.get("ukljuceno", True))} for b in _popis(s.get("seedbox", []), "Seedboxovi", 10)],
        nzbget={"ukljuceno": bool((s.get("nzbget") or {}).get("ukljuceno", False)),
                "adresa": _adresa((s.get("nzbget") or {}).get("adresa", NZBGET), "NZBGet")})
    _jedinstveno([b["ime"] for b in izlaz["obavijesti"]["skidanje"]["seedbox"]], "Seedboxovi")
    izlaz["obavijesti"]["prijetnje"]["svakih_min"] = _broj((o.get("prijetnje") or {}).get("svakih_min", 60), "Prijetnje, razmak u minutama", 5, 1440)
    izlaz["obavijesti"]["prijetnje"]["nazivi"] = _tekst((o.get("prijetnje") or {}).get("nazivi", ""), "Nazivi adresa", 2000, True)
    s = o.get("portovi") or {}
    izlaz["obavijesti"]["portovi"] = {"ukljuceno": bool(s.get("ukljuceno", True)),
                                      "izostavi": _tekst(s.get("izostavi", ""), "Portovi koji se ne javljaju", 300, True),
                                      "nazivi": _tekst(s.get("nazivi", ""), "Nazivi portova", 2000, True)}
    z = p.get("zahtjevi") or {}
    ukljuceno = bool(z.get("ukljuceno", False))
    izlaz["zahtjevi"] = {
        "ukljuceno": ukljuceno, "seerr": _adresa(z.get("seerr", SEERR), "Seerr"),
        "kanal": _id(z.get("kanal"), "Kanal za zahtjeve") if ukljuceno or z.get("kanal") else "",
        "odobrava": _id(z["odobrava"], "Tko odobrava") if z.get("odobrava") else "",
        "tjedno": _broj(z.get("tjedno", 0), "Zahtjeva tjedno", 0, 100)}
    izlaz["obavijesti"]["zastoj"]["sati"] = _broj((o.get("zastoj") or {}).get("sati", 3), "Zapelo preuzimanje, sati", 1, 72)
    return izlaz
