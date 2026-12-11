#!/bin/bash
# EL PARRALITO AI · instalador para un servidor Ubuntu 24.04 (Oracle Cloud Always Free, ARM o x86).
# Se pega en «Script de cloud-init» al crear la instancia. Reemplaza __CODIGO__ por un código de instalación
# de al menos 12 caracteres: sirve una sola vez para crear la contraseña de la oficina.
# Registro de la instalación: /var/log/parralito-instalacion.log
set -euo pipefail
exec > >(tee -a /var/log/parralito-instalacion.log) 2>&1
CODIGO='__CODIGO__'
REPO=https://github.com/JorgeEstrada1/parralito-ai.git
APP=/opt/parralito
USR=parralito
export DEBIAN_FRONTEND=noninteractive

echo "== Paquetes =="
apt-get update -q
apt-get install -y -q git python3-venv python3-pip ffmpeg fonts-dejavu-core sqlite3 curl caddy iptables-persistent

echo "== Código de la oficina =="
id -u "$USR" >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/$USR --shell /usr/sbin/nologin "$USR"
[ -d "$APP/.git" ] || git clone -q "$REPO" "$APP"
chown -R "$USR:$USR" "$APP"
sudo -u "$USR" python3 -m venv "$APP/.venv"
sudo -u "$USR" "$APP/.venv/bin/pip" install -q --upgrade pip
sudo -u "$USR" "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"

echo "== Configuración inicial (las claves se ponen después desde Ajustes) =="
if [ ! -f "$APP/.env" ]; then
  umask 077
  printf 'OFICINA_SERVIDOR=1\nOFICINA_CODIGO_INICIAL=%s\nVOZ_WAKE_WORD=p1p1\n' "$CODIGO" > "$APP/.env"
  chown "$USR:$USR" "$APP/.env"
fi

echo "== Servicio =="
cat > /etc/systemd/system/parralito.service <<UNIT
[Unit]
Description=EL PARRALITO AI (oficina de agentes)
After=network-online.target
Wants=network-online.target

[Service]
User=$USR
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always
RestartSec=3
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now parralito

echo "== Copia diaria de la base de datos =="
cat > /etc/cron.daily/parralito-respaldo <<CRON
#!/bin/sh
cd $APP && sudo -u $USR $APP/.venv/bin/python tools/respaldo_db.py
CRON
chmod +x /etc/cron.daily/parralito-respaldo

echo "== Puertos 80 y 443 (las imágenes de Oracle traen iptables cerrado) =="
for port in 443 80; do
  if ! iptables -C INPUT -p tcp --dport "$port" -m state --state NEW -j ACCEPT 2>/dev/null; then
    line=$(iptables -L INPUT --line-numbers | awk '/REJECT/{print $1; exit}')
    if [ -n "$line" ]; then iptables -I INPUT "$line" -p tcp --dport "$port" -m state --state NEW -j ACCEPT
    else iptables -A INPUT -p tcp --dport "$port" -m state --state NEW -j ACCEPT; fi
  fi
done
netfilter-persistent save

echo "== HTTPS con Caddy (dominio gratuito sslip.io a partir de la IP pública) =="
IP=$(curl -fsS https://api.ipify.org)
HOST="${IP//./-}.sslip.io"
cat > /etc/caddy/Caddyfile <<CADDY
$HOST {
	encode gzip
	reverse_proxy 127.0.0.1:8000
}
CADDY
systemctl restart caddy
echo "$HOST" > "$APP/DIRECCION.txt"
chown "$USR:$USR" "$APP/DIRECCION.txt"
echo "== Lista: https://$HOST =="
