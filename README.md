# Homelab Pulse

Discord bot za kućne servere, s vlastitom web stranicom za postavke. Sučelje i poruke su na hrvatskom.

![Web stranica s pregledom servera](slike/stranica.png)

## Što radi

- **Stanje servera:** jedna poruka koja se stalno osvježava, za Jellyfin servere (procesor, memorija, grafička, diskovi, tko gleda) i druge programe.
- **Brojke:** imena glasovnih kanala pokazuju status, broj članova i koliko ih gleda.
- **Novosti i uskoro:** kalendar iz Sonarra i Radarra i članci iz RSS izvora.
- **Obavijesti:** novi filmovi i serije, zapela preuzimanja, qBittorrent i NZBGet, alarmi, prijetnje i iskopčani portovi s UniFi routera.
- **Zahtjevi:** `/film` i `/serija` šalju zahtjev u Seerr, a vlasnik ga odobrava u privatnoj poruci.
- **Naredbe:** svi mogu pokrenuti `/nedavno` (zadnje dodano), `/preporuka` (prijedlog za gledanje), `/statistika` (najgledanije, treba Jellyfinov dodatak Playback Reporting) i `/vrijeme` (prognoza za grad, s [Open-Meteo.com](https://open-meteo.com)), a samo vlasnik `/status`, `/sadagleda`, `/skida` i `/disk`. U statistici samo vlasnik vidi tko je koliko gledao. Rade kad su uključeni zahtjevi.
- **Web stranica:** sve se podešava u pregledniku, uz lozinku i po želji kod iz autentikatora.

![Prikaz poruka na Discordu](slike/discord.png)

Podaci na slikama su izmišljeni.

## Što treba

- Proxmox VE, Docker ili Debian 13
- Discord bot i njegov token
- Jellyfin server na kojem radi [Glances](https://github.com/nicolargo/glances) (`glances-docker.sh` ili `glances-linux.sh`, uz IP adresu tog servera)
- HTTPS proxy, npr. Nginx Proxy Manager, koji vodi na port 8080. Stranica prima samo njegovu adresu.

## Instalacija

### Proxmox

U konzoli Proxmox hosta, kao root:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/moordrak/HomeLabPulse/main/proxmox.sh)"
```

Prozori te vode kroz sve: skripta napravi novi Debian 13 kontejner, pita za adrese i ključeve i pokrene bota.

![Prozor instalacije i završni ispis](slike/instalacija.png)

### Docker

```bash
git clone https://github.com/moordrak/HomeLabPulse.git && cd HomeLabPulse
cp primjer.env .env    # upiši svoje
docker compose up -d --build
```

`.env` vrijedi za prvo pokretanje, a poslije se sve mijenja na stranici. Kad Pulse proradi, iz njega obriši sve osim `PULSE_PROXY`. Nadogradnja: `git pull && docker compose up -d --build`.

### Debian 13, ručno

Kao root, iz mape s ovim datotekama:

1. U `postavke.toml` upiši svoje adrese. Adrese `192.0.2.x` su samo primjeri.
2. `bash instaliraj.sh` pita za adresu stroja i adresu proxyja.
3. `pulse-tajne` pita za ID kanala, Discord token i ključ za svaki Jellyfin server.
4. `pulse-kljucevi` pita za Sonarr i Radarr ključ.
5. `pulse-lozinka` postavlja lozinku za web stranicu.

Ostalo se podešava na stranici. Za nadogradnju ponovno pokreni `bash instaliraj.sh` iz nove verzije; postavke ostaju.

## Gdje su tajne

Token i ključevi stoje samo na serveru, u `/etc/homelab-pulse/tajne.env` (u Dockeru `/data/tajne.env`), koji čita samo root. Stranica ih može zamijeniti, ali ih nikad ne prikazuje.

## Testovi

`python -m unittest`

## Licenca

[MIT](LICENSE)
