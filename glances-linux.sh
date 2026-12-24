#!/bin/sh
# Jellyfin server bez Dockera, kao root: ./glances-linux.sh ADRESA_OVOG_SERVERA. Glances radi kao servis bez ovlasti.
set -e
: "${1:?Upiši IP adresu ovog servera}"
apt-get update -qq
apt-get -y -qq install --no-install-recommends python3-venv >/dev/null
[ -x /opt/glances/bin/python ] || python3 -m venv /opt/glances
/opt/glances/bin/pip install -q 'glances[web]==5.0.0' nvidia-ml-py
printf '[fs]\nrefresh=60\nallow=nfs4\n' > /etc/glances-pulse.conf
cat > /etc/systemd/system/glances-pulse.service <<U
[Unit]
Description=Glances za Homelab Pulse
After=network-online.target
Wants=network-online.target

[Service]
DynamicUser=yes
ExecStart=/opt/glances/bin/glances -C /etc/glances-pulse.conf -w -B $1 --disable-webui --disable-plugin all --enable-plugin cpu,core,mem,fs,uptime,quicklook,network,gpu,sensors
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
U
systemctl daemon-reload
systemctl enable -q --now glances-pulse
