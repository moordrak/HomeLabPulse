#!/bin/bash
# Pokreće se kao root u Debian 13 kontejneru, iz mape s ovim datotekama. Isto za novu instalaciju i za nadogradnju.
set -eo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
O=/opt/homelab-pulse W=/var/lib/pulse-web
install -d -m 755 $O $O/web /etc/homelab-pulse
if [ ! -x $O/venv/bin/python ]; then
    # svjež Debian nakon paljenja sam osvježava pakete i drži ih zaključane, pa pričekaj do 5 minuta
    for i in {1..60}; do apt-get update -qq && break; [ $i -lt 60 ]; sleep 5; done
    apt-get -y -qq -o DPkg::Lock::Timeout=300 install --no-install-recommends python3-venv >/dev/null
    python3 -m venv $O/venv
    $O/venv/bin/pip install -q discord.py==2.7.1
fi
$O/venv/bin/python -c "import segno" 2>/dev/null || $O/venv/bin/pip install -q --no-deps segno==1.6.6
if [ ! -f /etc/homelab-pulse/web.env ]; then
    # stranica prima samo adrese HTTPS proxyja, da lozinka nikad ne ide bez https-a
    read -rp "IP adresa ovog stroja: " host
    read -rp "IP adresa HTTPS proxyja (više njih odvoji zarezom): " proxy
    [[ $host =~ ^[0-9a-fA-F.:]+$ && $proxy =~ ^[0-9a-fA-F.:,]+$ ]] || { echo "Adresa nije u dobrom obliku."; exit 1; }
    printf 'PULSE_WEB_HOST=%s\nPULSE_WEB_DOPUSTENI=%s\n' "$host" "$proxy" > /etc/homelab-pulse/web.env
fi
$O/venv/bin/python -B -m unittest test_pulse test_novosti test_postavke test_web test_obavijesti test_zahtjevi test_lokalno test_vrijeme 2>&1 | tail -3
id pulseweb >/dev/null 2>&1 || useradd --system --home-dir $W --no-create-home --shell /usr/sbin/nologin pulseweb
install -d -m 755 -o pulseweb -g pulseweb $W
if [ ! -f $W/postavke.json ]; then
    T=/etc/homelab-pulse/postavke.toml; [ -f $T ] || T=postavke.toml
    $O/venv/bin/python -B - "$T" > $W/postavke.json <<'P'
import json, sys, postavke as p
d = p.ucitaj(sys.argv[1])
d["kanal_id"] = d["kanal_id"] or "0" * 18  # upisuje ga pulse-tajne
print(json.dumps(p.provjeri(d), ensure_ascii=False, indent=2))
P
    chown pulseweb:pulseweb $W/postavke.json
fi
install -m 644 pulse.py novosti.py obavijesti.py zahtjevi.py postavke.py lokalno.py vrijeme.py web.py izvori.json $O/
install -m 644 web/index.html web/app.js web/stil.css $O/web/
install -m 700 pulse-tajne pulse-kljucevi pulse-lozinka pulse-primijeni /usr/local/sbin/
install -m 644 homelab-pulse.service homelab-pulse-web.service homelab-pulse-primijeni.path homelab-pulse-primijeni.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q homelab-pulse-web homelab-pulse-primijeni.path
systemctl restart homelab-pulse-web homelab-pulse-primijeni.path
if [ -f /etc/homelab-pulse/tajne.env ]; then
    systemctl enable -q homelab-pulse
    systemctl restart homelab-pulse
else
    echo "Instalirano. Još pokreni: pulse-tajne, pulse-kljucevi, pulse-lozinka"
fi
