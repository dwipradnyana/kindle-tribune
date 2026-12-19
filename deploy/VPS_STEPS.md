# Moving dp's Daily Tribune to the Oracle VPS

You run these yourself. Nothing here needs your password in a file.

## 1. Log in and get the code
Replace `ubuntu` with your VPS user name, `VPS_IP` with its IP, and the key path with your SSH key.
```
ssh -i C:\path\to\your-ssh-key ubuntu@VPS_IP
git clone https://github.com/<you>/kindle-tribune.git ~/tribune
```

## 2. Run the setup
```
cd ~/tribune && bash deploy/vps_setup.sh
nano config.yaml      # your name, location, timezone, feeds
```
At the end it prints your secret download link. `config.yaml` is created from `config.example.yaml`
and is never touched by updates.

## 3. Open the port in Oracle Cloud
Console > Compute > Instances > your instance > Subnet > Security List > Add Ingress Rule:
Source CIDR `0.0.0.0/0`, IP Protocol TCP, Destination port `8090` (the default; change PORT in vps_setup.sh if it is taken).

## 4. Test from your PC
Open the printed link in a browser. You should get today's PDF.

## 5. Optional: Gemini key
On the VPS: `nano ~/tribune/.env`, put the key after `GEMINI_API_KEY=`, save, then
`sudo systemctl start tribune-build.service` and check `tail ~/tribune/build.log`.

## Useful commands later
- Build now: `sudo systemctl start tribune-build.service`
- See log: `tail -n 30 ~/tribune/build.log`
- Next scheduled build: `systemctl list-timers tribune-build.timer`
- Update after changes: just `git push`. Every build first runs `deploy/update.sh`, which does `git pull --ff-only`
  (lines starting `[update]` in the log). To deploy right away, run a build now.
  If `deploy/vps_setup.sh` itself changed, re-run it once to apply the server changes.

## Switching an scp-uploaded folder to git (one time)
Your `config.yaml`, `.env`, `.token`, `out/`, `public/` and `.venv/` are git-ignored, so they stay as they are:
```
cd ~/tribune
git init -q -b main && git remote add origin https://github.com/<you>/kindle-tribune.git
git fetch -q origin && git reset --hard origin/main && git branch -u origin/main
bash deploy/vps_setup.sh      # adds the pull-before-build step to the systemd unit
```
