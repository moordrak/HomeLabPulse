#!/usr/bin/env bash
# Homelab Pulse: instalacija na Proxmox VE. Pokreće se kao root u konzoli Proxmox hosta:
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/moordrak/HomeLabPulse/main/proxmox.sh)"
# Napravi Debian 13 kontejner, instalira Homelab Pulse i upiše početne postavke. Ostale kontejnere ne dira.
set -uo pipefail
export LC_ALL=C.UTF-8

PAKET=${PULSE_PAKET:-https://github.com/moordrak/HomeLabPulse/archive/refs/heads/main.tar.gz}  # može i putanja do .tar.gz
NATRAG="Homelab Pulse  ·  instalacija na Proxmox VE"
Z=$'\e[38;5;84m' P=$'\e[38;5;141m' C=$'\e[38;5;203m' S=$'\e[38;5;245m' B=$'\e[1m' N=$'\e[0m'
export NEWT_COLORS='root=white,black window=white,black border=magenta,black title=brightmagenta,black
textbox=white,black button=white,magenta compactbutton=white,black entry=white,blue
listbox=white,black actlistbox=white,magenta actsellistbox=white,magenta sellistbox=white,black
checkbox=white,black actcheckbox=white,magenta shadow=black,black roottext=brightmagenta,black'

CTID="" NAPRAVLJEN="" ZAPIS=$(mktemp) RADNA=$(mktemp -d)
trap 'rm -rf "$RADNA"; tput cnorm 2>/dev/null' EXIT

naslov() {
    clear
    printf '%s' "$P$B"
    cat <<'E'
    ____        __
   / __ \__  __/ /_______
  / /_/ / / / / / ___/ _ \
 / ____/ /_/ / (__  )  __/     __/\  __/\____
/_/    \__,_/_/____/\___/  ___/    \/
E
    printf '%s\n  %sHomelab Pulse, instalacija na Proxmox VE%s\n\n' "$N" "$S" "$N"
}

# ---------- prozori
prozor() { local t=$1; shift; whiptail --backtitle "$NATRAG" --title " $t " --ok-button "Dalje" --cancel-button "Odustani" "$@" 3>&1 1>&2 2>&3; }
odustani() { clear; echo "Prekinuto. Ništa nije napravljeno."; exit 0; }
poruka() { whiptail --backtitle "$NATRAG" --title " $1 " --ok-button "U redu" --msgbox "$2" "${3:-12}" 72; }
pitaj() { whiptail --backtitle "$NATRAG" --title " $1 " --yes-button "Da" --no-button "Ne" "${@:3}" --yesno "$2" 14 72; }

# upis VARIJABLA naslov tekst zadano uzorak poruka_greške; prazan uzorak = može bilo što
upis() {
    local v=$4
    while :; do
        v=$(prozor "$2" --inputbox "$3" 14 72 "$v") || odustani
        v="${v#"${v%%[![:space:]]*}"}"; v="${v%"${v##*[![:space:]]}"}"
        [[ -z $5 || $v =~ $5 ]] && { printf -v "$1" %s "$v"; return; }
        poruka "Provjeri upis" "$6" 9
    done
}
tajna() {  # isto, ali se upisano ne vidi
    local v
    while :; do
        v=$(prozor "$2" --passwordbox "$3" 14 72) || odustani
        [[ $v =~ $4 ]] && { printf -v "$1" %s "$v"; return; }
        poruka "Provjeri upis" "$5" 9
    done
}

# ---------- koraci
korak() {  # korak "tekst" naredba...
    local tekst=$1 znak='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏' i=0 pid; shift
    echo "== $tekst" >> "$ZAPIS"
    ("$@") >> "$ZAPIS" 2>&1 < /dev/null &
    pid=$!
    tput civis 2>/dev/null
    while kill -0 $pid 2>/dev/null; do
        printf '\r  %s%s%s  %s' "$P" "${znak:i++%10:1}" "$N" "$tekst"
        sleep 0.1
    done
    tput cnorm 2>/dev/null
    if wait $pid; then printf '\r  %s✔%s  %s\e[K\n' "$Z" "$N" "$tekst"
    else printf '\r  %s✖%s  %s\e[K\n' "$C" "$N" "$tekst"; pad; fi
}
pad() {
    printf '\n%sZadnji redci zapisa:%s\n' "$C" "$N"
    tail -n 12 "$ZAPIS" | sed 's/^/    /'
    printf '\n  Cijeli zapis: %s\n' "$ZAPIS"
    if [[ -n $NAPRAVLJEN ]]; then
        read -rp "  Obrisati kontejner $CTID koji je ova instalacija napravila? (d/N) " o < /dev/tty
        if [[ ${o,,} == d ]]; then pct stop "$CTID" 2>/dev/null; pct destroy "$CTID" && echo "  Kontejner $CTID je obrisan."; fi
    fi
    exit 1
}
u_ct() { pct exec "$CTID" -- env LC_ALL=C.UTF-8 "$@"; }

slobodan() { ! pct config "$1" >/dev/null 2>&1 && ! qm config "$1" >/dev/null 2>&1 && pvesh get /cluster/nextid --vmid "$1" >/dev/null 2>&1; }

predlozak() {
    pveam update || true  # bez osvježenog popisa može poslužiti i stari
    PRED=$(pveam available --section system | awk -v a="_$(dpkg --print-architecture)." '$2 ~ /^debian-13-standard/ && index($2, a) {print $2}' | sort -V | tail -1)
    [[ -n $PRED ]] || { echo "Nema predloška za Debian 13"; return 1; }
    pveam list "$SPREM_PRED" | grep -qF "/$PRED" || pveam download "$SPREM_PRED" "$PRED" || return 1
    echo "$PRED" > "$RADNA/predlozak"
}
napravi() {
    local mreza="name=eth0,bridge=$MOST,ip=$IP"
    [[ $IP != dhcp ]] && mreza+=",gw=$GW"
    [[ -n $VLAN ]] && mreza+=",tag=$VLAN"
    pct create "$CTID" "$SPREM_PRED:vztmpl/$(cat "$RADNA/predlozak")" --hostname "$IME" --unprivileged 1 --features nesting=1 \
        --cores "$JEZGRE" --memory "$RAM" --swap 256 --rootfs "$SPREM:$DISK" --net0 "$mreza" --onboot 1 --ostype debian \
        --description "Homelab Pulse: https://github.com/moordrak/HomeLabPulse"
}
cekaj_mrezu() {
    pct start "$CTID" || return 1
    for _ in {1..40}; do u_ct getent hosts deb.debian.org && return 0; sleep 1; done
    echo "Kontejner nema mrežu ili DNS"; return 1
}
preuzmi() {
    if [[ -f $PAKET ]]; then cp "$PAKET" "$RADNA/pulse.tgz"; else curl -fsSL --retry 2 -o "$RADNA/pulse.tgz" "$PAKET"; fi || return 1
    pct push "$CTID" "$RADNA/pulse.tgz" /root/pulse.tgz || return 1
    u_ct bash -c 'mkdir -p /root/pulse && tar xzf /root/pulse.tgz -C /root/pulse --strip-components=1 --no-same-owner && rm /root/pulse.tgz'
}
postavke() {
    local i
    {
        printf 'kanal_id = "%s"\nkategorija_id = "%s"\n' "$KANAL" "$KATEGORIJA"
        for i in "${!S_IME[@]}"; do
            printf '\n[[server]]\nime = "%s"\njellyfin = "%s"\nglances = "%s"\n' "${S_IME[i]}" "${S_JF[i]}" "${S_GL[i]}"
        done
        # najave su isključene dok ih ne uključiš na stranici
        printf '\n[novosti]\nkanal = "%s"\n[novosti.kalendar]\nukljuceno = false\nsonarr = "%s"\nradarr = "%s"\n' "$KANAL" "$SONARR" "$RADARR"
    } > "$RADNA/postavke.toml"
    printf 'PULSE_WEB_HOST=0.0.0.0\nPULSE_WEB_DOPUSTENI=%s\n' "$PROXY" > "$RADNA/web.env"
    u_ct mkdir -p /etc/homelab-pulse && pct push "$CTID" "$RADNA/postavke.toml" /etc/homelab-pulse/postavke.toml --perms 644 &&
        pct push "$CTID" "$RADNA/web.env" /etc/homelab-pulse/web.env --perms 644
}
instaliraj() { u_ct bash -c 'cd /root/pulse && bash instaliraj.sh' && u_ct test -f /var/lib/pulse-web/postavke.json; }
# tajne idu kroz cijev: ne vide se u popisu procesa i ne zapisuju se na disk hosta
upisi_tajne() { printf '%s\n' "$KANAL" "$TOKEN" "${S_KLJUC[@]}" | pct exec "$CTID" -- /usr/local/sbin/pulse-tajne; }
upisi_lozinku() { printf '%s\n' "$LOZINKA" "$LOZINKA" | pct exec "$CTID" -- /usr/local/sbin/pulse-lozinka; }
provjeri() {
    sleep 3; u_ct systemctl is-active homelab-pulse || { u_ct journalctl -u homelab-pulse -n 15 --no-pager; return 1; }
}
stranica_radi() { for _ in {1..10}; do u_ct systemctl is-active homelab-pulse-web && return 0; sleep 1; done; return 1; }

# ---------- provjere
[[ $EUID -eq 0 ]] || { echo "Pokreni kao root u konzoli Proxmox hosta."; exit 1; }
for n in pct pveam pvesm pvesh whiptail curl; do
    command -v $n >/dev/null || { echo "Nedostaje $n. Skripta radi samo na Proxmox VE hostu."; exit 1; }
done
[[ -t 0 ]] || { echo 'Pokreni ovako: bash -c "$(curl -fsSL ADRESA_SKRIPTE)"'; exit 1; }

naslov
pitaj "Homelab Pulse" "Napravit ću novi Debian 13 kontejner i u njega postaviti Homelab Pulse. Tvoji ostali kontejneri i virtualke ostaju kakvi jesu.

Pripremi:
  - token Discord bota i ID kanala za stanje servera
  - adresu i API ključ Jellyfina (na tom serveru treba raditi Glances)
  - adresu svog HTTPS proxyja

Krećemo?" || odustani

# ---------- kontejner
CTID=$(pvesh get /cluster/nextid) IME=homelab-pulse JEZGRE=1 RAM=512 DISK=4 MOST=vmbr0 VLAN="" IP=dhcp GW=""
mapfile -t DISKOVI < <(pvesm status --content rootdir | awk 'NR>1 && $3=="active" {printf "%s\n%.0f GB slobodno\n", $1, $6/1048576}')
SPREM_PRED=$(pvesm status --content vztmpl | awk 'NR>1 && $3=="active" {print $1; exit}')
[[ ${#DISKOVI[@]} -gt 0 && -n $SPREM_PRED ]] || { poruka "Nema prostora" "Na ovom hostu nema pohrane za kontejnere (Container) ili za predloške (CT templates). Uključi ih u Datacenter, Storage."; exit 1; }

VRSTA=$(prozor "Kontejner" --menu "Kako želiš postaviti kontejner?" 13 72 2 \
    zadano "Preporučeno: 1 jezgra, 512 MB, 4 GB, DHCP" napredno "Biraš broj, resurse i mrežu") || odustani
if [[ ${#DISKOVI[@]} -eq 2 ]]; then SPREM=${DISKOVI[0]}
else SPREM=$(prozor "Pohrana" --menu "Gdje će biti disk kontejnera?" 17 72 8 "${DISKOVI[@]}") || odustani; fi

if [[ $VRSTA == napredno ]]; then
    while :; do
        upis CTID "Broj" "Broj kontejnera (CT ID):" "$CTID" '^[1-9][0-9]{2,8}$' "Broj mora biti 100 ili veći."
        slobodan "$CTID" && break
        poruka "Zauzeto" "Broj $CTID se već koristi. Odaberi drugi." 8
    done
    upis IME "Ime" "Ime kontejnera (hostname):" "$IME" '^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$' "Samo slova bez kvačica, brojke i crtica."
    upis JEZGRE "Procesor" "Broj jezgri:" "$JEZGRE" '^[1-9][0-9]?$' "Upiši broj."
    upis RAM "Memorija" "Memorija u MB:" "$RAM" '^([3-9][0-9]{2}|[1-9][0-9]{3,5})$' "Najmanje 300 MB."
    upis DISK "Disk" "Veličina diska u GB:" "$DISK" '^([2-9]|[1-9][0-9]{1,3})$' "Najmanje 2 GB."
    upis MOST "Mreža" "Mrežni most (bridge):" "$MOST" '^[a-zA-Z][a-zA-Z0-9_.-]{0,14}$' "Upiši ime mosta, npr. vmbr0."
    upis VLAN "Mreža" "VLAN broj (prazno = bez VLAN-a):" "" '^([1-9][0-9]{0,3})?$' "Upiši broj ili ostavi prazno."
    upis IP "Mreža" "IP adresa s maskom, npr. 192.0.2.50/24, ili dhcp:" "$IP" '^(dhcp|([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2})$' "Upiši dhcp ili adresu s maskom, npr. 192.0.2.50/24."
    [[ $IP == dhcp ]] || upis GW "Mreža" "Gateway (adresa routera u toj mreži):" "" '^([0-9]{1,3}\.){3}[0-9]{1,3}$' "Upiši IP adresu."
fi

# ---------- Pulse
ADR='^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?$'
BROJ='^[0-9]{15,21}$'
upis PROXY "Web stranica" "IP adresa HTTPS proxyja (npr. Nginx Proxy Manager). Stranica s postavkama prima samo njega, da lozinka nikad ne ide bez https-a.

Više adresa odvoji zarezom:" "" '^([0-9]{1,3}\.){3}[0-9]{1,3}(,([0-9]{1,3}\.){3}[0-9]{1,3})*$' "Upiši IP adresu, npr. 192.0.2.10."
while :; do
    tajna LOZINKA "Web stranica" "Lozinka za stranicu s postavkama (najmanje 10 znakova):" '^.{10,200}$' "Lozinka mora imati najmanje 10 znakova."
    tajna POTVRDA "Web stranica" "Ponovi lozinku:" '.' "Upiši lozinku još jednom."
    [[ $LOZINKA == "$POTVRDA" ]] && break
    poruka "Provjeri upis" "Lozinke nisu iste." 8
done
while :; do
    tajna TOKEN "Discord" "Token bota (Developer Portal, Bot, Reset Token):" '^[A-Za-z0-9._-]{50,120}$' "To ne izgleda kao token bota."
    printf 'Authorization: Bot %s\n' "$TOKEN" | curl -fsS -m 8 -H @- -o /dev/null https://discord.com/api/v10/users/@me 2>/dev/null && break
    pitaj "Discord" "Discord nije prihvatio token. Svejedno nastaviti? Token se može zamijeniti i poslije, na stranici s postavkama." --defaultno && break
done
upis KANAL "Discord" "ID kanala za stanje servera.

U Discordu uključi Developer Mode, pa desni klik na kanal i Copy Channel ID:" "" "$BROJ" "ID kanala je broj od 15 do 21 znamenke."
upis KATEGORIJA "Discord" "ID kategorije s glasovnim kanalima za brojke.

Može ostati prazno, dodaje se i poslije na stranici:" "" '^([0-9]{15,21})?$' "ID je broj od 15 do 21 znamenke, ili ostavi prazno."

S_IME=() S_JF=() S_GL=() S_KLJUC=()
while :; do
    r=$((${#S_IME[@]} + 1))
    while :; do
        upis a "Jellyfin server $r" "Ime servera na karticama, npr. Kino:" "Server$r" '^[A-Za-z0-9_]{1,20}$' "Samo slova bez kvačica, brojke i _, do 20 znakova."
        # shellcheck disable=SC2076
        [[ " ${S_IME[*]:-} " == *" $a "* ]] || break
        poruka "Provjeri upis" "To ime već postoji." 8
    done
    upis b "Jellyfin server $r" "Adresa Jellyfina:" "http://" "$ADR" "Adresa treba izgledati ovako: http://192.0.2.11:8096"
    g=${b#*://}; g="http://${g%%:*}:61208"
    upis g "Jellyfin server $r" "Adresa Glancesa na istom serveru:" "$g" "$ADR" "Adresa treba izgledati ovako: http://192.0.2.11:61208"
    tajna k "Jellyfin server $r" "Jellyfin API ključ (Dashboard, API Keys):" '^[A-Za-z0-9]{20,64}$' "To ne izgleda kao API ključ."
    if ! curl -fsS -m 6 -o /dev/null "$b/System/Info/Public" 2>/dev/null; then
        pitaj "Jellyfin se ne javlja" "$b ne odgovara s ovog hosta. Svejedno nastaviti s tom adresom?" --defaultno || continue
    fi
    S_IME+=("$a") S_JF+=("$b") S_GL+=("$g") S_KLJUC+=("$k")
    [[ $r -lt 9 ]] && pitaj "Jellyfin" "Dodati još jedan Jellyfin server?" --defaultno || break
done
upis SONARR "Sonarr" "Adresa Sonarra. Ako ga nemaš, ostavi kako piše:" "http://127.0.0.1:8989" "$ADR" "Adresa treba izgledati ovako: http://192.0.2.30:8989"
upis RADARR "Radarr" "Adresa Radarra. Ako ga nemaš, ostavi kako piše:" "http://127.0.0.1:7878" "$ADR" "Adresa treba izgledati ovako: http://192.0.2.30:7878"

pitaj "Provjera" "Kontejner:  $CTID, $IME
Resursi:    $JEZGRE CPU, $RAM MB, $DISK GB na $SPREM
Mreža:      $IP, $MOST${VLAN:+, VLAN $VLAN}
Proxy:      $PROXY
Jellyfin:   ${S_IME[*]}

Napraviti?" || odustani

# ---------- izrada
naslov
slobodan "$CTID" || { echo "Broj $CTID je u međuvremenu zauzet. Pokreni ponovno."; exit 1; }
korak "Predložak za Debian 13" predlozak
korak "Izrada kontejnera $CTID" napravi
NAPRAVLJEN=1
korak "Pokretanje i mreža" cekaj_mrezu
korak "Preuzimanje Homelab Pulsea" preuzmi
korak "Početne postavke" postavke
korak "Instalacija (minuta-dvije)" instaliraj
korak "Upis ključeva i pokretanje bota" upisi_tajne
korak "Lozinka za web stranicu" upisi_lozinku
korak "Web stranica" stranica_radi
BOT_RADI=; provjeri >> "$ZAPIS" 2>&1 && BOT_RADI=1
u_ct rm -rf /root/pulse
unset TOKEN LOZINKA POTVRDA S_KLJUC

ADRESA=$(u_ct hostname -I | awk '{print $1}')
printf '\n  %s%sGotovo.%s Homelab Pulse je u kontejneru %s.\n\n' "$Z" "$B" "$N" "$CTID"
if [[ -n $BOT_RADI ]]; then rm -f "$ZAPIS"
else printf '  %sBot se nije spojio na Discord.%s Najčešće je kriv token: zamijeni ga na stranici, kartica Postavke.\n  Zapis: %s\n\n' "$C" "$N" "$ZAPIS"; fi
printf '  Još napravi:\n'
printf '   1. U svom HTTPS proxyju dodaj adresu koja vodi na %shttp://%s:8080%s\n' "$P" "$ADRESA" "$N"
printf '   2. Otvori tu https adresu i prijavi se lozinkom iz ove instalacije.\n'
printf '   3. Na kartici Postavke upiši ključeve za Sonarr, Radarr i Seerr i dodaj ostalo.\n'
[[ $IP == dhcp ]] && printf '\n  %sAdresa je dobivena preko DHCP-a. Na routeru je rezerviraj da se ne promijeni.%s\n' "$S" "$N"
echo
