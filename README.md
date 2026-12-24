# Homelab Pulse

Discord bot za kućne servere, s vlastitom web stranicom za postavke. Sučelje i poruke su na hrvatskom.

## Što radi

- **Stanje servera:** jedna poruka koja se stalno osvježava, za Jellyfin servere (procesor, memorija, grafička, diskovi, tko gleda) i druge programe.
- **Brojke:** imena glasovnih kanala pokazuju status, broj članova i koliko ih gleda.
- **Novosti i uskoro:** kalendar iz Sonarra i Radarra i članci iz RSS izvora.
- **Obavijesti:** novi filmovi i serije, zapela preuzimanja, qBittorrent i NZBGet, alarmi, prijetnje i iskopčani portovi s UniFi routera.
- **Zahtjevi:** `/film` i `/serija` šalju zahtjev u Seerr, a vlasnik ga odobrava u privatnoj poruci.
- **Web stranica:** sve se podešava u pregledniku, uz lozinku i po želji kod iz autentikatora.

## Što treba

- Debian 13, npr. Proxmox kontejner
- Discord bot i njegov token
- Jellyfin server na kojem radi [Glances](https://github.com/nicolargo/glances) (`glances-docker.sh` ili `glances-linux.sh`)
- HTTPS proxy, npr. Nginx Proxy Manager, koji vodi na port 8080. Stranica prima samo njegovu adresu.

## Instalacija

U kontejneru, kao root, iz mape s ovim datotekama:

1. U `postavke.toml` upiši svoje adrese. Adrese `192.0.2.x` su samo primjeri.
2. `bash instaliraj.sh` pita za adresu stroja i adresu proxyja.
3. `pulse-tajne` pita za ID kanala, Discord token i ključ za svaki Jellyfin server.
4. `pulse-kljucevi` pita za Sonarr i Radarr ključ.
5. `pulse-lozinka` postavlja lozinku za web stranicu.

Ostalo se podešava na stranici. Za nadogradnju ponovno pokreni `bash instaliraj.sh`; postavke ostaju.

## Gdje su tajne

Token i ključevi stoje samo na serveru, u `/etc/homelab-pulse/tajne.env`, koji čita samo root. Stranica ih može zamijeniti, ali ih nikad ne prikazuje.

## Testovi

`python -m unittest`

## Licenca

[MIT](LICENSE)
