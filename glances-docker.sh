#!/bin/sh
# Jellyfin server s Dockerom, kao root: ./glances-docker.sh ADRESA_OVOG_SERVERA. Glances gleda domaćina. Bez popisa procesa.
set -e
: "${1:?Upiši IP adresu ovog servera}"
printf '[fs]\nrefresh=60\nallow=cifs,virtiofs\n' > /etc/glances-pulse.conf
docker rm -f glances 2>/dev/null || true
docker run -d --name glances --restart unless-stopped \
  --network host --pid host -v /:/rootfs:ro,rslave \
  -v /etc/glances-pulse.conf:/etc/glances-pulse.conf:ro \
  -e GLANCES_OPT="-C /etc/glances-pulse.conf -w -B $1 --disable-webui --disable-plugin all --enable-plugin cpu,core,mem,fs,uptime,quicklook,network" \
  nicolargo/glances:5.0.0.1
