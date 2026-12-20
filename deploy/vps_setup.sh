#!/bin/bash
# One-time VPS setup for the Daily Tribune. Run from inside a git clone of the repo:
#     git clone https://github.com/<you>/kindle-tribune.git ~/tribune
#     cd ~/tribune && bash deploy/vps_setup.sh
# Safe to run again (it updates, never wipes out/ or your key).
# After this, every build first runs deploy/update.sh (git pull), so `git push` deploys.
set -euo pipefail
APP="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="$(whoami)"
PORT=8090
TZ_NAME="Asia/Makassar"
cd "$APP"

echo "==> 1/6 System packages"
if command -v apt-get >/dev/null; then
  sudo apt-get update -y && sudo apt-get install -y python3 python3-venv python3-pip git
elif command -v dnf >/dev/null; then
  sudo dnf install -y python3 python3-pip git
else
  echo "Unknown package manager; install python3 + venv manually"; exit 1
fi

echo "==> 2/6 Python environment + headless Chromium (takes a few minutes)"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r deploy/requirements.txt -q
sudo .venv/bin/python -m playwright install-deps chromium
.venv/bin/python -m playwright install chromium

[ -f config.yaml ] || cp config.example.yaml config.yaml   # first install from a git clone
echo "==> 3/6 Secret download link + key file"
[ -f .token ] || head -c 18 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9' | head -c 20 > .token
TOKEN="$(cat .token)"
mkdir -p out public
echo "nothing here" > public/index.html          # stops the server from listing folders
ln -sfn "$APP/out" "public/$TOKEN"
if [ ! -f .env ]; then
  printf 'GEMINI_API_KEY=\nKUMA_PUSH_URL=\nNTFY_TOPIC=\n' > .env     # the last two: where the 08:30 check reports (optional): an Uptime Kuma push URL, ntfy topic
fi
chmod 600 .env .token

echo "==> 4/6 File server (systemd: tribune-web)"
sudo tee /etc/systemd/system/tribune-web.service >/dev/null <<UNIT
[Unit]
Description=Daily Tribune file server
After=network-online.target
[Service]
User=$USER_NAME
WorkingDirectory=$APP/public
ExecStart=/usr/bin/python3 -m http.server $PORT
Restart=always
[Install]
WantedBy=multi-user.target
UNIT

echo "==> 5/6 Daily build at 07:45 $TZ_NAME (systemd timer: tribune-build)"
sudo tee /etc/systemd/system/tribune-build.service >/dev/null <<UNIT
[Unit]
Description=Build the Daily Tribune
After=network-online.target
[Service]
Type=oneshot
User=$USER_NAME
WorkingDirectory=$APP
EnvironmentFile=$APP/.env
ExecStartPre=-/bin/bash $APP/deploy/update.sh
ExecStart=$APP/.venv/bin/python $APP/build_pdf.py
StandardOutput=append:$APP/build.log
StandardError=append:$APP/build.log
UNIT
sudo tee /etc/systemd/system/tribune-build.timer >/dev/null <<UNIT
[Unit]
Description=Build the Daily Tribune every morning
[Timer]
OnCalendar=*-*-* 07:45:00 $TZ_NAME
Persistent=true
[Install]
WantedBy=timers.target
UNIT
echo "==> 5b/6 Morning check at 08:30 (alerts you if the Kindle did not download the paper)"
sudo tee /etc/systemd/system/tribune-watch.service >/dev/null <<UNIT
[Unit]
Description=Check that today's Tribune was built and downloaded by the Kindle
After=network-online.target
[Service]
Type=oneshot
User=$USER_NAME
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/python $APP/deploy/check_kindle.py
UNIT
sudo tee /etc/systemd/system/tribune-watch.timer >/dev/null <<UNIT
[Unit]
Description=Morning check of the Daily Tribune
[Timer]
OnCalendar=*-*-* 08:30:00 $TZ_NAME
[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now tribune-web.service tribune-build.timer tribune-watch.timer

echo "==> 6/6 Open port $PORT in the VPS firewall"
if command -v firewall-cmd >/dev/null && sudo firewall-cmd --state >/dev/null 2>&1; then
  sudo firewall-cmd --permanent --add-port=$PORT/tcp && sudo firewall-cmd --reload
else
  sudo iptables -C INPUT -p tcp --dport $PORT -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 5 -p tcp --dport $PORT -j ACCEPT
  command -v netfilter-persistent >/dev/null && sudo netfilter-persistent save || true
fi

echo "==> First build now (about a minute)"
sudo systemctl start tribune-build.service || true
tail -n 5 build.log || true
IP="$(curl -s -4 ifconfig.me || echo YOUR_VPS_IP)"
echo
echo "Done. Your paper:      http://$IP:$PORT/$TOKEN/latest.pdf"
echo "Sleep-screen image:    http://$IP:$PORT/$TOKEN/frontpage.png"
echo "OPDS backup catalog:   http://$IP:$PORT/$TOKEN/opds.xml"
echo "Kindle settings.txt:   url=http://$IP:$PORT/$TOKEN/"
echo "Next build:            $(systemctl list-timers tribune-build.timer --no-legend | awk '{print $1, $2, $3}')"
echo
echo "STILL TO DO: in Oracle Cloud console > your instance > Subnet > Security List,"
echo "             add an Ingress Rule: Source 0.0.0.0/0, TCP, destination port $PORT."
echo "Optional AI: nano $APP/.env   (put your Gemini key after GEMINI_API_KEY=)"
echo "Optional alert if the Kindle misses its download: create a Push monitor in Uptime Kuma and put its URL after KUMA_PUSH_URL= in .env"
echo "             (Kuma then alerts you through its own channels, e.g. Discord). Or a private topic after NTFY_TOPIC= for the ntfy app."
echo "             Test: .venv/bin/python deploy/check_kindle.py --test"
