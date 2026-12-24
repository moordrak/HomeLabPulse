"""Pokretanje u Dockeru: pri prvom pokretanju napravi postavke iz .env, a zatim drži bota i web stranicu.
Kao i bez Dockera, stranica radi kao zaseban korisnik i ne može pročitati ključeve."""
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import postavke as pst

PODACI = Path(os.environ.get("PULSE_PODACI", "/data"))
WEB, BOT, TAJNE = PODACI / "web", PODACI / "bot", PODACI / "tajne.env"
OVDJE = Path(__file__).parent
PRVI = ("PULSE_LOZINKA", "DISCORD_TOKEN", "KANAL_ID", "JELLYFIN_IME", "JELLYFIN_ADRESA", "JELLYFIN_KLJUC", "GLANCES_ADRESA")


def zapisi(put, tekst, prava=0o600):
    put.write_text(tekst, encoding="utf-8")
    put.chmod(prava)


def prvi_put(o):
    if fali := [k for k in PRVI if not o.get(k, "").strip()]:
        sys.exit("U .env nedostaje: " + ", ".join(fali))
    o = {k: o[k].strip() for k in PRVI}
    if len(o["PULSE_LOZINKA"]) < 10:
        sys.exit("PULSE_LOZINKA mora imati najmanje 10 znakova")
    if any("\n" in v for v in o.values()):
        sys.exit("Vrijednosti u .env moraju biti u jednom retku")
    try:
        p = pst.provjeri({
            "kanal_id": o["KANAL_ID"],
            "server": [{"ime": o["JELLYFIN_IME"], "jellyfin": o["JELLYFIN_ADRESA"], "glances": o["GLANCES_ADRESA"]}],
            # najave su isključene dok ih ne uključiš na stranici
            "novosti": {"kanal": o["KANAL_ID"], "kalendar": {"ukljuceno": False, "sonarr": "http://127.0.0.1:8989", "radarr": "http://127.0.0.1:7878"}}})
    except pst.Greska as e:
        sys.exit(f"Provjeri .env. {e}")
    sol = secrets.token_hex(16)
    sazetak = hashlib.scrypt(o["PULSE_LOZINKA"].encode(), salt=bytes.fromhex(sol), n=2**14, r=8, p=1).hex()
    zapisi(TAJNE, f"DISCORD_TOKEN={o['DISCORD_TOKEN']}\n{o['JELLYFIN_IME']}_JELLYFIN_KEY={o['JELLYFIN_KLJUC']}\n")
    zapisi(WEB / "lozinka.json", json.dumps({"sol": sol, "sazetak": sazetak}))
    zapisi(WEB / "postavke.json", json.dumps(p, ensure_ascii=False, indent=2), 0o644)  # zadnje: znak da je sve gotovo


def kao(ime):
    """Korisnik za podproces; bez root prava sve radi pod istim korisnikom."""
    return {"user": ime, "group": ime, "extra_groups": []} if os.name == "posix" and os.geteuid() == 0 else {}


def pokreni(sto):
    okolina = {k: v for k, v in os.environ.items() if k not in PRVI}  # tajne iz .env ne idu dalje
    if sto == "bot":
        okolina |= dict(r.split("=", 1) for r in TAJNE.read_text(encoding="utf-8").splitlines() if "=" in r)
        okolina |= {"PULSE_CONFIG": str(WEB / "postavke.json"), "STATE_DIRECTORY": str(BOT)}
    else:
        okolina |= {"PULSE_WEB_MAPA": str(WEB), "PULSE_WEB_HOST": "0.0.0.0", "PULSE_WEB_DOPUSTENI": os.environ["PULSE_PROXY"].replace(" ", "")}
    return subprocess.Popen([sys.executable, str(OVDJE / {"bot": "pulse.py", "web": "web.py"}[sto])], env=okolina, cwd=OVDJE,
                            **kao({"bot": "pulsebot", "web": "pulseweb"}[sto]))


def main():
    if not os.environ.get("PULSE_PROXY", "").strip():
        sys.exit("U .env nedostaje: PULSE_PROXY")
    for m in (PODACI, WEB, BOT):
        m.mkdir(parents=True, exist_ok=True)
    if not (WEB / "postavke.json").exists():
        prvi_put(os.environ)
    if kao("x"):
        for m, ime in ((WEB, "pulseweb"), (BOT, "pulsebot")):
            for f in (m, *m.rglob("*")):
                shutil.chown(f, ime, ime)
        PODACI.chmod(0o755)
        WEB.chmod(0o755)
        BOT.chmod(0o700)
        TAJNE.chmod(0o600)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    procesi, cekaj = {}, {"bot": 0, "web": 0}
    try:
        while True:
            if (WEB / "zahtjev").exists():  # stranica je spremila postavke ili novi ključ
                subprocess.run([sys.executable, str(OVDJE / "pulse-primijeni"), str(WEB), str(TAJNE)], check=False)
                if "bot" in procesi:
                    procesi["bot"].terminate()
                    procesi.pop("bot").wait(15)
                cekaj["bot"] = 0
            for ime in cekaj:
                if ime in procesi and procesi[ime].poll() is not None:
                    print(f"{ime} je stao, ponovno ga pokrećem za 30 s", flush=True)
                    del procesi[ime]
                    cekaj[ime] = time.monotonic() + 30
                if ime not in procesi and time.monotonic() >= cekaj[ime]:
                    procesi[ime] = pokreni(ime)
            time.sleep(1)
    finally:
        for p in procesi.values():
            p.terminate()


if __name__ == "__main__":
    main()
