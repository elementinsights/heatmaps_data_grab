# Deploying `heatmap_raw_data` on a DigitalOcean Droplet (ELI5)

> **TL;DR**: You’ll create a server (a “Droplet”), log in with an SSH key (no passwords),
> install Python, upload your project, install `requirements.txt`, and run it forever with
> a systemd service that reads from a `.env` file. Everything here uses your Linux user **crypto**
> and project folder **/home/crypto/heatmap_raw_data**.

---

## Prerequisites

- A Mac with Terminal.
- A DigitalOcean account.
- Your project folder on your Mac (this repo) with at least:
  - `main.py` (or your real entry file)
  - `requirements.txt`
  - `.env` (key=value lines, **no** `export`)
- You’ll see `DROPLET_IP` below — replace it with your droplet’s real public IP.

> **ELI5**: This guide treats your server like a simple computer you control remotely.
> `ssh` is your remote keyboard; `systemd` is a babysitter that starts and watches your app.

---

## 1) Make an SSH key on your Mac & create the Droplet

**Make the SSH key (one-time):**
```bash
ssh-keygen -t ed25519 -C "crypto@heatmap_raw_data"
# Press Enter to accept the default path (~/.ssh/id_ed25519)
# Optionally add a passphrase for extra safety
```

**Grab your public key (safe to share):**
```bash
cat ~/.ssh/id_ed25519.pub
```

**Create the Droplet (DigitalOcean web UI):**
1. Log in → **Create** → **Droplets**.
2. **Image**: Ubuntu LTS (22.04 or 24.04).
3. **Plan**: Basic → smallest is fine to start.
4. **Datacenter**: closest to you.
5. **Authentication**: **SSH keys** → **New SSH Key** → paste the public key you copied.
6. **Hostname**: `heatmap-raw-data`.
7. Click **Create Droplet** → note the **public IP** (we’ll call it `DROPLET_IP`).

**First login from your Mac:**
```bash
ssh root@159.65.98.152
# Type 'yes' if asked to trust the fingerprint
```

> **ELI5**: SSH keys are like a lock and key pair.
> Your Mac keeps the lock (private key). The server has the keyhole (public key).
> They match, so you get in without typing a password.

---

## 2) Create the `crypto` user & install basics (on the server)

Still connected as `root` on the droplet, run:
```bash
# Create user and set a password (you’ll be prompted)
adduser crypto

# Give admin rights
usermod -aG sudo crypto

# Copy your SSH key to the new user so you can log in as them
mkdir -p /home/crypto/.ssh
cp /root/.ssh/authorized_keys /home/crypto/.ssh/
chown -R crypto:crypto /home/crypto/.ssh
chmod 700 /home/crypto/.ssh
chmod 600 /home/crypto/.ssh/authorized_keys
```

(Optional but recommended) Basic firewall:
```bash
apt update
apt install -y ufw
ufw allow OpenSSH
ufw enable   # type 'y' when asked
```

Install system packages:
```bash
apt install -y python3 python3-venv python3-pip git
```

Log out and log back in as **crypto**:
```bash
exit
ssh crypto@159.65.98.152
```

> **ELI5**: We don’t run apps as `root` (super admin) because bumping into furniture
> is less dangerous when you’re not driving a tank.

---

## 3) Upload your project from your Mac

**On the server (as `crypto`):**
```bash
mkdir -p /home/crypto/heatmap_raw_data
```

**On your Mac (from Terminal *inside your project folder*):**

**Option A: rsync (recommended, faster updates)**
```bash
rsync -avz --progress   --exclude 'venv' --exclude '.gitignore' --exclude '__pycache__' --exclude '.git'   ./ crypto@159.65.98.152:/home/crypto/heatmap_raw_data/
```

**Option B: scp (simple)**
```bash
scp -r . crypto@159.65.98.152:/home/crypto/heatmap_raw_data/
```

> **ELI5**: `rsync` is a smart copier that only sends changes next time.
> `scp` recopies everything.

---

## 4) Create a virtualenv, install requirements, and prepare `.env`

**On the server (as `crypto`):**
```bash
cd /home/crypto/heatmap_raw_data
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

**`.env` format (for systemd `EnvironmentFile`):**
```
SECRET_KEY=supersecret
API_URL=https://api.example.com
DEBUG=false
```

Rules:
- Use `KEY=value` lines.
- No `export` at the start.
- Avoid comments on the same line as values.
- Quotes only if necessary for the value.

Recommended permissions (keep secrets private):
```bash
chmod 600 /home/crypto/heatmap_raw_data/.env
```

---

## 5) Create a `systemd` service that reads from `.env` and starts on boot

**Create and edit the service file (as `crypto`):**
```bash
sudo nano /etc/systemd/system/heatmap_raw_data.service
```

Paste this (adjust `main.py` if your entry file differs):
```ini
[Unit]
Description=heatmap_raw_data service
After=network.target

[Service]
User=crypto
Group=crypto
WorkingDirectory=/home/crypto/heatmap_raw_data
ExecStart=/home/crypto/heatmap_raw_data/venv/bin/python /home/crypto/heatmap_raw_data/main.py
EnvironmentFile=/home/crypto/heatmap_raw_data/.env
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal
TimeoutStopSec=20

[Install]
WantedBy=multi-user.target
```

**Enable and start the service:**
```bash
sudo systemctl daemon-reload
sudo systemctl enable heatmap_raw_data   # start on boot
sudo systemctl start  heatmap_raw_data   # start now
```

> **ELI5**: `systemd` is a babysitter robot. It starts your app when the server boots,
> restarts it if it crashes, and keeps a diary (logs).

---

## 6) Verify it’s running & read the logs

**Check status (look for “active (running)”):**
```bash
systemctl status heatmap_raw_data
```

**Live logs (press Ctrl-C to exit):**
```bash
journalctl -u heatmap_raw_data -f
```

**Logs since today:**
```bash
journalctl -u heatmap_raw_data --since today
```

**If you edit the service file later:**
```bash
sudo systemctl daemon-reload
sudo systemctl restart heatmap_raw_data
```

**If you only changed `.env`:**
```bash
sudo systemctl restart heatmap_raw_data
```

---

## 7) File permissions (“chmod positions”) ELI5

Think of permissions like doors:
- **Directories**: usually `755` so you (and your app) can enter.
- **Regular code files**: `644` is fine (you can write, others can read).
- **Executable scripts**: `755` if you run them directly.
- **Secrets (`.env`)**: `600` so only you can read.

**Safe defaults on the server:**
```bash
# Ensure correct ownership
sudo chown -R crypto:crypto /home/crypto/heatmap_raw_data

# Set sensible permissions
find /home/crypto/heatmap_raw_data -type d -exec chmod 755 {} \;
find /home/crypto/heatmap_raw_data -type f -exec chmod 644 {} \;

# If you have executable scripts (optional)
chmod +x /home/crypto/heatmap_raw_data/scripts/*.sh 2>/dev/null || true

# Keep .env private
chmod 600 /home/crypto/heatmap_raw_data/.env
```

---

## 8) Open a port (only if your app serves HTTP directly)

If your app listens on, say, port 8000 (FastAPI/Flask/etc.), allow it in the firewall:
```bash
sudo ufw allow 8000/tcp
```

> **Optional**: For public-facing apps, consider a reverse proxy (like Nginx) and TLS.
> Not necessary for private/internal scripts.

---

## 9) Syncing code changes from your Mac

From your project folder on your Mac:
```bash
rsync -avz --exclude 'venv' --exclude '__pycache__' --exclude '.git'   ./ crypto@159.65.98.152:/home/crypto/heatmap_raw_data/
ssh crypto@159.65.98.152 "sudo systemctl restart heatmap_raw_data"
```

---

## Troubleshooting Cheatsheet

- **Service won’t start?**
  ```bash
  systemctl status heatmap_raw_data
  journalctl -u heatmap_raw_data -n 100
  ```

- **Python not found?**
  Ensure `ExecStart` points to:
  `/home/crypto/heatmap_raw_data/venv/bin/python`

- **Environment not loading?**
  - `.env` must be `KEY=value` lines (no `export`).
  - After editing `.env`, run `sudo systemctl restart heatmap_raw_data`.

- **Firewall blocking your port?**
  ```bash
  sudo ufw allow 8000/tcp
  ```

- **Need to stop or remove the service?**
  ```bash
  sudo systemctl stop heatmap_raw_data
  sudo systemctl disable heatmap_raw_data
  sudo rm /etc/systemd/system/heatmap_raw_data.service
  sudo systemctl daemon-reload
  ```

---

## Notes

- This guide assumes your entry file is `main.py`. If it’s different (e.g., `app.py` or `src/main.py`),
  change the `ExecStart` command and any paths accordingly.
- The user and group names are **crypto** by design per your preference.
- The project directory is `/home/crypto/heatmap_raw_data` throughout for consistency.
- `Restart=always` and `enable` → your app starts on boot and restarts on crashes.
