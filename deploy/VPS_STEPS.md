# Moving dp's Daily Tribune to the Oracle VPS

You run these yourself. Nothing here needs your password in a file.

## 1. Upload the project (from Windows PowerShell)
Replace `ubuntu` with your VPS user name, `VPS_IP` with its IP, and the key path with your SSH key.
```
scp -i C:\path\to\your-ssh-key -r C:\Users\ASUS\Documents\projects\kindle-tribune\tribune ubuntu@VPS_IP:~/
```

## 2. Log in and run the setup
```
ssh -i C:\path\to\your-ssh-key ubuntu@VPS_IP
cd ~/tribune && bash deploy/vps_setup.sh
```
At the end it prints your secret download link.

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
- Update after changes: upload again with scp (step 1), then `sudo systemctl start tribune-build.service`
