# VHM & Vpanel — Independent Linux Hosting Control Panel

A standalone, cPanel/WHM-grade web hosting control panel for Linux VPS servers (**AlmaLinux 9/10, Rocky Linux 9, Ubuntu 22.04/24.04, Debian 12**).

## One-Line Installation (Fresh Linux VPS)

Run as `root` on a clean VPS:

```bash
curl -fsSL https://raw.githubusercontent.com/heshamsaadh05/vpanel/main/install.sh | bash
```

Or step-by-step:

```bash
cd /root && curl -o latest -L https://raw.githubusercontent.com/heshamsaadh05/vpanel/main/install.sh && sh latest
```

## Access After Installation

- **VHM (Server Administration)**: `http://<YOUR_SERVER_IP>:8767`
  - **Username**: `root`
  - **Password**: Your Linux server's `root` password (verified live against `/etc/shadow`)
- **Vpanel (Hosting Accounts)**: `http://<YOUR_SERVER_IP>:8766`
  - **Username / Password**: Created automatically when provisioning an account in VHM, or launch directly with 1-click **SSO Auto-Login** from **VHM → List Accounts**.

## Stack Included

- **Nginx** + automatic per-domain Virtual Hosts & Let's Encrypt SSL (`certbot`)
- **PHP-FPM & PHP-CLI** + **MultiPHP Manager & INI Editor** + **Composer**
- **MariaDB** + **Manage My Databases** + live **phpMyAdmin 5.2.3**
- **Full-Screen File Manager**, **Verified SHA-256 Backups**, **DNS Zone Editor**, **Email Controls**, **2FA (TOTP)**, **Cron Jobs**, **FTP Accounts**, and **Live Server Telemetry**.

## Updating an Existing Installation

Re-run the same installer command — your `/opt/vpanel/state` data, accounts, and databases are preserved automatically:

```bash
curl -fsSL https://raw.githubusercontent.com/heshamsaadh05/vpanel/main/install.sh | bash
```
