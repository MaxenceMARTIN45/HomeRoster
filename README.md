<div align="center">

<img src="docs/assets/banner.svg?v=2" alt="HomeRoster: the people you share your homelab with, managed from one place" width="100%">

<p>
  <a href="https://github.com/MaxenceMARTIN45/HomeRoster/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/MaxenceMARTIN45/HomeRoster/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-7b6dff"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776ab?logo=python&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/docker-ready-2496ed?logo=docker&logoColor=white">
  <img alt="Proxmox LXC" src="https://img.shields.io/badge/proxmox-LXC%20in%20one%20command-e57000?logo=proxmox&logoColor=white">
  <img alt="10 languages" src="https://img.shields.io/badge/i18n-10%20languages-12925f">
</p>

<p><b>Open your homelab to your family and friends in one tap.</b><br>
VPN device with its QR code, reverse-proxy access rules, accounts in every app and a welcome e-mail:<br>
HomeRoster creates them together, keeps them in sync and removes them just as cleanly.</p>

<p>
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-features">Features</a> ·
  <a href="#-how-it-works">How it works</a> ·
  <a href="#-add-any-service">Add a service</a> ·
  <a href="AGENTS.md">Guide for AI agents</a>
</p>

</div>

> [!TIP]
> **Proxmox VE?** Install HomeRoster in a container with one command, in the Proxmox shell:
>
> ```bash
> bash -c "$(curl -fsSL https://raw.githubusercontent.com/MaxenceMARTIN45/HomeRoster/develop/scripts/proxmox/homeroster-lxc.sh)"
> ```
>
> Then type `update` in the container whenever you want the latest version. [Step-by-step guide ↓](#on-proxmox-ve-one-command)

---

## 🏡 Why HomeRoster?

You run Jellyfin, Seerr, Immich, Open WebUI, Vaultwarden, Home Assistant, Nextcloud… behind a VPN (WireGuard, Tailscale…) and a reverse proxy, and
you share them with your family and friends. Every new person means the same chores:

1. create their VPN access, then show them its QR code or invitation;
2. allow their VPN IP in the reverse proxy, app by app;
3. create an account in each app, with the same password;
4. explain how it all works.

And when someone leaves, or loses their phone, you have to undo all of it without forgetting anything.

**HomeRoster turns this into one form.** It is a small, self-hosted, admin-only web app that becomes the
*source of truth* for who can open what, and drives your VPN, reverse proxy and apps through their APIs.

## ✨ Features

<table>
  <tr><td width="230">🎬 <b>Your apps</b></td><td><b>Jellyfin</b>, <b>Seerr</b>, <b>Streamystats</b>, <b>Immich</b>, <b>Open WebUI</b>, <b>Vaultwarden</b>, <b>Home Assistant</b>, <b>Nextcloud</b>, and also <b>Plex</b>, <b>Emby</b>, <b>Audiobookshelf</b>, <b>Navidrome</b>. Any other app with a user API fits in a few lines of YAML (Nextcloud is set up this way).</td></tr>
  <tr><td>⚡ <b>One-tap onboarding</b></td><td>Name, e-mail, password, apps → VPN access (QR code or invitation), proxy rights, app accounts and welcome e-mail, with live progress.</td></tr>
  <tr><td>🔐 <b>Access rights in sync</b></td><td>Proxy allow-lists are rebuilt from HomeRoster's database every 5 minutes. A device added by hand in the VPN gets its owner's rights automatically.</td></tr>
  <tr><td>🧩 <b>Bring your own stack</b></td><td>8 VPNs: <b>WGDashboard</b>, <b>wg-easy</b>, plain <b>WireGuard</b>, <b>PiVPN</b>, <b>Tailscale</b>, <b>Headscale</b>, <b>NetBird</b>, <b>ZeroTier</b>. 7 reverse proxies: <b>Nginx Proxy Manager</b>, <b>Traefik</b>, <b>Caddy</b>, <b>nginx</b>, <b>SWAG</b>, <b>HAProxy</b>, <b>Zoraxy</b>. The installer asks which ones you use, and the <i>Services</i> and <i>Apps</i> pages change them later. Everything is a plugin.</td></tr>
  <tr><td>📱 <b>Mobile first</b></td><td>Built for your phone, next to a relative or a friend: QR code full screen, <code>.conf</code> download, installable as a web app. Light and dark themes.</td></tr>
  <tr><td>🌍 <b>10 languages</b></td><td>English, 中文, हिन्दी, Español, Français, العربية (right to left), Português, Русский, Deutsch, Italiano. Picked at setup, changed anytime from the sidebar; each person gets e-mails in their own language.</td></tr>
  <tr><td>✉️ <b>Beautiful welcome e-mail</b></td><td>Your homelab's logo, the official icon of each app, sign-in ids, install buttons for each platform and the VPN file of each device attached (<code>vpn_phone.conf</code>, <code>vpn_laptop.conf</code>). Never the password: a separate button sends it, only when you choose to.</td></tr>
  <tr><td>🛡️ <b>Secure by default</b></td><td>Admin only, mandatory TOTP, argon2, strict CSP, CSRF tokens, brute-force throttling, hardened container or systemd service, people's passwords encrypted at rest.</td></tr>
  <tr><td>🧯 <b>Safe operations</b></td><td>Each step is independent, errors are readable, a sync never runs without an admin device (you cannot lock yourself out), access (the app's address) and account (signing in) are two separate switches, and neither deletes anything.</td></tr>
</table>

## 📸 Screenshots

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/desktop-people-dark.png">
    <img src="docs/assets/screenshots/desktop-people-light.png" alt="The people of the homelab, their apps and devices" width="100%">
  </picture>
</p>

<table>
  <tr>
    <td width="50%" align="center"><img src="docs/assets/screenshots/desktop-new-person.png" alt="New person form"><br><sub><b>One form for everything</b></sub></td>
    <td width="50%" align="center"><img src="docs/assets/screenshots/desktop-creation.png" alt="Live creation with the QR code"><br><sub><b>Live progress, QR code ready to scan</b></sub></td>
  </tr>
  <tr>
    <td width="50%" align="center"><img src="docs/assets/screenshots/desktop-person.png" alt="Person page"><br><sub><b>Apps, devices, password and profile</b></sub></td>
    <td width="50%" align="center"><img src="docs/assets/screenshots/desktop-status.png" alt="Server status"><br><sub><b>Health of every connected service</b></sub></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/assets/screenshots/desktop-announcement.png" alt="Announcement editor with the live preview of the e-mail"><br><sub><b>Announcements: write on the left, the e-mail takes shape on the right</b></sub></td>
  </tr>
  <tr>
    <td width="50%" align="center"><img src="docs/assets/screenshots/desktop-services.png" alt="Settings, Services"><br><sub><b>VPN, proxy and apps, editable from the interface</b></sub></td>
    <td width="50%" align="center"><img src="docs/assets/screenshots/desktop-settings.png" alt="Settings"><br><sub><b>Settings, with the language picker in the sidebar</b></sub></td>
  </tr>
</table>

<table>
  <tr>
    <td width="25%" align="center"><img src="docs/assets/screenshots/phone-people.png" alt="Phone: people"><br><sub><b>On your phone</b></sub></td>
    <td width="25%" align="center"><img src="docs/assets/screenshots/phone-person.png" alt="Phone: person page, dark theme"><br><sub><b>Dark theme</b></sub></td>
    <td width="25%" align="center"><img src="docs/assets/screenshots/phone-email.png" alt="Welcome e-mail"><br><sub><b>The welcome e-mail</b></sub></td>
    <td width="25%" align="center"><img src="docs/assets/screenshots/phone-email-steps.png" alt="Welcome e-mail, dark mode"><br><sub><b>…in dark mode too</b></sub></td>
  </tr>
</table>

## 🧭 How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/how-it-works-dark.png?v=2">
    <img src="docs/assets/how-it-works-light.png?v=2" alt="You fill one form; HomeRoster drives the VPN, the reverse proxy, the apps and the e-mail. Your family and friends then reach only the apps they were given." width="100%">
  </picture>
</p>

* Every device is named **`<person> - <device>`** (`julia - phone`). That convention links a VPN IP to a person.
* A device named `tv…` (`julia - tv`, `julia - tv salon`) only ever opens **Jellyfin**, and only if its owner may:
  a TV in a living room never reaches the photos or files of its owner, even an admin's.
* HomeRoster's database says which person may open which app. From it, each site of the reverse proxy gets an
  allow-list: the VPN IPs of the people granted that app, plus the admins, then *deny all*. Sites that are not
  managed apps (dashboards, \*arr apps, HomeRoster itself) stay **admin-only**.
* Apps are only reachable through the VPN, so the proxy rules are the real gate; app accounts are the second lock.

The full model, its safety rules and its edge cases are documented in [AGENTS.md](AGENTS.md#access-model).

## 🚀 Quick start

**Requirements:** a Docker host or a Proxmox VE server on your LAN, a VPN, a reverse proxy serving your apps,
and API keys for the apps.

| | Supported |
|---|---|
| **VPN** | [WGDashboard](https://github.com/donaldzou/WGDashboard), [wg-easy](https://github.com/wg-easy/wg-easy), plain [WireGuard](https://www.wireguard.com/) (`wg0.conf`), [PiVPN](https://pivpn.io/), [Tailscale](https://tailscale.com/), [Headscale](https://headscale.net/), [NetBird](https://netbird.io/), [ZeroTier](https://www.zerotier.com/) |
| **Reverse proxy** | [Nginx Proxy Manager](https://nginxproxymanager.com/), [Traefik](https://traefik.io/traefik/), [Caddy](https://caddyserver.com/), [nginx](https://nginx.org/), [SWAG](https://docs.linuxserver.io/general/swag/), [HAProxy](https://www.haproxy.org/), [Zoraxy](https://zoraxy.aroz.org/) |
| **Apps** | [Jellyfin](https://jellyfin.org/), [Seerr](https://github.com/seerr-team/seerr), [Streamystats](https://github.com/fredrikburmester/streamystats), [Immich](https://immich.app/), [Open WebUI](https://openwebui.com/), [Vaultwarden](https://github.com/dani-garcia/vaultwarden), [Home Assistant](https://www.home-assistant.io/) (OS, Container or Core), [Nextcloud](https://nextcloud.com/), [Plex](https://www.plex.tv/), [Emby](https://emby.media/), [Audiobookshelf](https://www.audiobookshelf.org/), [Navidrome](https://www.navidrome.org/) and any app with a user API |

With WGDashboard, wg-easy, WireGuard and PiVPN your family and friends scan a **QR code** holding their WireGuard file.
With Tailscale, Headscale, NetBird and ZeroTier they scan an **invitation** (a link, or a server and a one-time
key) and sign in; HomeRoster recognises their devices once they have joined. Either way the reverse proxy must
see each device's own VPN IP.

#### On Proxmox VE: one command

Open the **Shell of your Proxmox node** (web UI → your node → *Shell*, you are root) and paste:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/MaxenceMARTIN45/HomeRoster/develop/scripts/proxmox/homeroster-lxc.sh)"
```

The script asks a few questions in dialog boxes, with a sensible default for each:

| Question | Default | Tip |
|---|---|---|
| Container ID, hostname | next free ID, `homeroster` | |
| Storage, disk, CPU, memory | first storage, 4 GB, 1 core, 512 MB | plenty: HomeRoster uses about 80 MB of RAM |
| Bridge and IP | `vmbr0`, DHCP | prefer a fixed IP (e.g. `192.168.1.30/24`): your reverse proxy points to it |
| Language | English | the interface and the e-mails; each person can get their own later |
| VPN, reverse proxy, apps | wg-easy, NPM, Jellyfin + Seerr + Immich | anything can be changed later in the *Services* and *Apps* pages |
| Your name, domain, proxy IP | | the proxy IP is the only one allowed to tell HomeRoster a visitor's real IP |

It creates an **unprivileged Debian 12 container** (started on boot), installs HomeRoster natively (Python and
systemd, no Docker), and prints the container's address and a **setup token**. Then:

1. **Expose it**: in your reverse proxy, create a host such as `roster.example.com` → `http://<container IP>:8000`,
   restricted to your own VPN devices.
2. **Create your admin account**: open it, choose the language, enter the setup token, scan the 2FA QR code.
3. **Connect your services**: on *Server status*, click each red service and type its URL and API key (VPN, reverse proxy and each
   app. Every one is tested before it is saved; *Server status* shows them all.
4. **Add your first person**, a relative or a friend: **+**, their name, e-mail, a password and their apps.

**Updating:** open the container's console (`pct enter <ID>` on the node, or *Console* in the web UI) and type:

```bash
update
```

It installs the latest version from GitHub, keeps your configuration, database and services, and goes back to the
previous version automatically if the new one does not start.

<details>
<summary><b>Inside the container</b></summary>

| What | Where |
|---|---|
| Configuration | `/etc/homeroster/homeroster.yaml` (secrets in `/etc/homeroster/.env`) |
| Database and services set in the interface | `/var/lib/homeroster/` |
| Code | `/opt/homeroster` |
| Service | `systemctl status homeroster`, logs: `journalctl -u homeroster -f` |
| Restart after editing a file | `systemctl restart homeroster` |
| Setup token, if you lost it | `grep SETUP_TOKEN /etc/homeroster/.env` |

The same installer works on any Debian 12 or Ubuntu 22.04+ machine or VM, without Proxmox:
`curl -fsSL https://raw.githubusercontent.com/MaxenceMARTIN45/HomeRoster/develop/scripts/proxmox/install.sh | sudo bash`.

Plain WireGuard, PiVPN and the file-based proxies (Caddy, nginx, SWAG, HAProxy) need their files on the same
machine: in a container, prefer the API-driven ones (wg-easy, WGDashboard, Tailscale… and NPM, Traefik, Zoraxy).
To remove HomeRoster: `pct stop <ID> && pct destroy <ID>` on the node.

</details>

#### With Docker

```bash
git clone https://github.com/MaxenceMARTIN45/HomeRoster.git
cd HomeRoster
bash scripts/install.sh
```

The installer asks for the language, **which VPN, reverse proxy and apps you use**, your name, your domain and
your reverse proxy IP. It creates `config/homeroster.yaml` with only the blocks you need, lets you adjust the
service URLs, then asks for every secret the file references and stores them in `.env` (mode 600). It builds
the image, starts it and tests every connection. URLs and keys can also be entered or changed later in
the *Services* and *Apps* pages.

Then create a proxy host such as `roster.example.com → http://<docker host>:8000`, open it from your phone,
pick your language, create the admin account and scan the two-factor QR code. That's it.

<details>
<summary><b>What each service needs</b></summary>

| Service | Where | What |
|---|---|---|
| **WGDashboard** | Settings → *WGDashboard API Keys* | Enable API keys and create one |
| **wg-easy** (v15+) | Admin panel → *Users* | A user without 2FA (the API uses HTTP Basic auth). DNS, allowed IPs and MTU stay set in wg-easy |
| **Nginx Proxy Manager** | *Users* → *Add User* | A dedicated user (not admin) with *Proxy Hosts* and *Access Lists* set to **Manage**, the rest *Hidden* |
| **WireGuard / PiVPN** | The WireGuard host | Run `sudo bash scripts/host-watcher.sh wireguard` there: it applies HomeRoster's changes to `wg0.conf` with `wg syncconf` and lets the container write to `/etc/wireguard` (mounted on `/wireguard`) |
| **Tailscale** | Admin console → *Settings* → *Keys* | An API access token. Each person's HomeRoster e-mail must be the one they sign in to Tailscale with |
| **Headscale** | `headscale apikeys create` | An API key, plus the public server URL the Tailscale apps of your family and friends use |
| **NetBird** | *Users* → your user → *Access tokens* | A personal access token (cloud or self-hosted management server) |
| **ZeroTier** | ZeroTier Central → *Account* → *API Access Tokens* | A token and your network ID. Invite one device at a time: HomeRoster authorizes the first new member within the hour |
| **Caddy / nginx / SWAG / HAProxy** | The proxy host | A directory mounted on `/proxy` (the installer does it), the generated file included in each site (see the YAML example) and `sudo bash scripts/host-watcher.sh proxy --dir <dir> --reload "<reload command>"` |
| **Zoraxy** | *System settings* → users | A dedicated admin account. Leave *Allow local and loopback* off in the access rules |
| **Traefik** (v2/v3) | Static configuration | The API enabled (`api.insecure` or a router to `api@internal`), a file provider directory mounted on `/traefik` (the installer does it), and the `homeroster-<app>@file` middleware on each router (see below) |
| **Jellyfin** | Dashboard → *API Keys* | A key named `HomeRoster`. *Disable account* sets the user's `IsDisabled` policy (Seerr and Streamystats follow it) |
| **Seerr** | Settings → *General* | The API key |
| **Streamystats** | Its PostgreSQL (no API key) | A database role allowed to delete one person's data, see [Streamystats](#streamystats) below. People sign in with their Jellyfin account |
| **Immich** | Account settings → *API Keys* (admin) | Permissions `adminUser.create`, `adminUser.read`, `adminUser.update`, `adminUser.delete`. Immich cannot disable an account without deleting it: use *Remove VPN access*. Deleting one is only reported as done once Immich has erased the photos, see [Removing a person](#-removing-a-person) |
| **Open WebUI** | Admin panel → Settings → *General* | Enable API keys, then create one in your account settings (`sk-…`). *Disable account* sets the role to `pending` |
| **Plex** | Your server's XML, or a browser session | Your `X-Plex-Token`. Family and friends are invited to your server by e-mail and sign in with their own Plex account |
| **Emby** | Settings → *API Keys* | A new key |
| **Audiobookshelf** | Settings → *API Keys* (or Users → your user) | A token with admin rights |
| **Navidrome** | Users | An admin account (user name and password) |
| **Vaultwarden** | `ADMIN_TOKEN` of the container | People are invited by e-mail and choose their own master password (with SMTP set in Vaultwarden they get the e-mail; otherwise they sign up with that address) |
| **Home Assistant** | Profile → *Security* → *Long-lived access tokens* | A token of an administrator. Works the same on Home Assistant OS (VM), Container (Docker) and Core (LXC). Optionally `local_only: true`. *Disable account* turns the user inactive (`is_active`) |
| **SMTP** | Your provider | For Gmail, an [app password](https://myaccount.google.com/apppasswords) |

</details>

<details>
<summary><b>Traefik: attach the middlewares once</b></summary>

Traefik's API is read-only, so HomeRoster writes one `ipAllowList` middleware per site to a file Traefik
watches (`homeroster-jellyfin`, `homeroster-immich`, …), and you reference it on each router once:

```yaml
# docker-compose.yml of the app, for example Jellyfin
labels:
  - traefik.http.routers.jellyfin.rule=Host(`jellyfin.example.com`)
  - traefik.http.routers.jellyfin.middlewares=homeroster-jellyfin@file
```

Until HomeRoster has written that middleware, Traefik keeps the router disabled: it fails closed. The
*Server status* page lists every router that serves a site without its middleware.

</details>

<details>
<summary><b>Day-to-day</b></summary>

| I want to… | In HomeRoster |
|---|---|
| Add a relative or a friend | **+** → name, e-mail, password (they can type it), apps → **Create** → the welcome e-mail holds the VPN files of their phone and laptop (or let them scan the QR code) |
| Give or take an app | Their page → *Apps* → **Give VPN access** / **Remove VPN access**: only the app's address through the VPN, at once; their account is not touched |
| Lock or unlock an account | Their page → *Apps* → **Disable account** / **Enable account**: only signing in to the app; their access and data stay (greyed out when the app cannot disable an account) |
| Add a device (TV, laptop…) | Their page → *VPN devices* → *Add a device* → QR code |
| Send a device its VPN config | Their page → *VPN devices* → ✉️ → its `.conf` file by e-mail (it holds the private key: only send it to a mailbox you trust) |
| Tell everybody something new | *Announcements* → write it, watch the e-mail take shape next to it, choose who gets it → **Send** (one separate e-mail per person: nobody sees the others) |
| Finish a message later | *Announcements* → **Save as draft**; it waits at the top of the page |
| Send a message at a given time | *Announcements* → *Send later* → pick the date and time → **Schedule** |
| Write only to those who speak a language | *Announcements* → *Recipients* → pick the language, and an app too if needed |
| Send the same kind of message often | *Announcements* → *Templates*: new films of the week or month, new series, maintenance… or **Save as template** for your own |
| Send someone their password | Their page → *Password* → ✉️ (in clear text: only send it to a mailbox you trust) |
| Reset a password | Their page → *Password* → pick the apps, type it, confirm with your 2FA code |
| Remove someone | Their page → *Remove* → type their name and your 2FA code |
| Check everything | *Server status*: every service, the last access sync and what needs attention |

</details>

## 🧩 Add any service

**From the interface:** *Services* (VPN, reverse proxy, e-mail) and *Apps*, in the sidebar. Add an app, change a key,
or switch to another VPN or proxy: each change is tested, saved (in the data directory, `services.yaml`, which
then replaces those sections of `homeroster.yaml`) and applied at once, after your 2FA code.

**PhotoPrism** is not built in: its free edition creates users only from the command line
(`photoprism users add`), not through its API.

HomeRoster is a set of small, replaceable parts. Each one is a plugin registered under a name used in
`homeroster.yaml` (or picked in the *Services* page):

| Part | Included | Replace it by implementing |
|---|---|---|
| VPN | `wgdashboard`, `wg-easy`, `wireguard`, `pivpn`, `tailscale`, `headscale`, `netbird`, `zerotier` | [`VpnProvider`](src/homeroster/providers/vpn/base.py): list / create / delete devices, hand out a client config or an invitation |
| Reverse proxy | `npm`, `traefik`, `caddy`, `nginx`, `swag`, `haproxy`, `zoraxy` | [`AccessProxy`](src/homeroster/providers/proxy/base.py): apply an IP allow-list policy to every site |
| Mailer | `smtp` | [`Mailer`](src/homeroster/providers/mail/base.py) |
| Apps | `jellyfin`, `seerr`, `streamystats`, `immich`, `openwebui`, `vaultwarden`, `homeassistant`, `plex`, `emby`, `audiobookshelf`, `navidrome`, **`rest`** (Nextcloud…) | [`AppConnector`](src/homeroster/providers/apps/base.py): create / find / disable / delete an account |

### With YAML only

Most apps expose a user-management REST API. Describe it in `homeroster.yaml` and the generic `rest` connector
does the rest (such apps are edited in the file, not in the *Apps* page). Here is Nextcloud:

```yaml
apps:
  nextcloud:
    connector: rest
    label: Nextcloud
    description: {en: Files and calendar, fr: Fichiers et agenda}
    icon: cloud
    logo: nextcloud                 # its official icon in the welcome e-mail
    data_kind: files                # deleting the account erases their files: shown in red before a deletion
    url: http://nextcloud.lan
    auth: {type: basic, username: "${NEXTCLOUD_ADMIN_USER}", password: "${NEXTCLOUD_ADMIN_PASSWORD}"}
    headers: {OCS-APIRequest: "true"}
    success: {field: ocs.meta.statuscode, equals: [100, 200]}
    endpoints:
      create:       {method: POST, path: "/ocs/v1.php/cloud/users?format=json", id: "{username}",
                     form: {userid: "{username}", password: "{password}", email: "{email}", displayName: "{name}"}}
      set_password: {method: PUT, path: "/ocs/v1.php/cloud/users/{id}?format=json", form: {key: password, value: "{password}"}}
      disable:      {method: PUT, path: "/ocs/v1.php/cloud/users/{id}/disable?format=json"}
      enable:       {method: PUT, path: "/ocs/v1.php/cloud/users/{id}/enable?format=json"}
      delete:       {method: DELETE, path: "/ocs/v1.php/cloud/users/{id}?format=json"}
```

Docker: run `bash scripts/install.sh` again to fill in the new secrets, then `bash scripts/install.sh --update`.
Proxmox LXC: edit `/etc/homeroster/homeroster.yaml` and `/etc/homeroster/.env`, then `systemctl restart homeroster`.

### With a few lines of Python

```python
from homeroster.providers.apps.base import Account, AppConnector, Person
from homeroster.providers.base import HttpService
from homeroster.providers.registry import register_app


@register_app("mealie")
class Mealie(AppConnector):
    default_label = "Mealie"
    default_icon = "book"
    default_logo = "mealie"

    def __init__(self, app_id, options, *, domain):
        super().__init__(app_id, options, domain=domain)
        self.http = HttpService(self.label, options["url"], headers={"Authorization": f"Bearer {options['api_key']}"})

    async def create(self, person: Person, password, parent=None) -> Account:
        user = await self.http.request("POST", "/api/admin/users", expect=(200, 201), json={
            "username": person.slug, "fullName": person.name, "email": person.email, "password": password})
        return Account(user["id"], person.slug)

    async def delete(self, account: Account) -> None:
        await self.http.request("DELETE", f"/api/admin/users/{account.external_id}")
```

Put the module in the package, or anywhere on the Python path and list it under `homeroster.plugins`.
The step-by-step recipe (tests included) is in [AGENTS.md](AGENTS.md#recipes).

## 🌍 Languages

<p align="center"><b>English · 中文 · हिन्दी · Español · Français · العربية · Português · Русский · Deutsch · Italiano</b></p>

Every string lives in [`src/homeroster/locales/<code>.json`](src/homeroster/locales): English keys, translated
values, and a `_meta.direction` for right-to-left scripts. To add a language, copy `en.json` to `<code>.json`,
translate the values, restart. It shows up in the setup screen, the settings and the per-person e-mail language
automatically. A test checks that every file has the same keys and placeholders.

A person's language also reaches their app accounts when the app stores one: **Seerr** (interface language,
and the streaming country: `en` → US, `fr` → FR…, changed with its `regions` option, e.g. `en=GB`),
**Jellyfin** (default audio and subtitles, see below; its interface language is chosen in each Jellyfin app) and
**Nextcloud** (language and regional format, with the `language` endpoints of the YAML example). Changing it on
their page updates them too. **Home Assistant** gets it when the account is created (only the user may change it
afterwards, from their profile). Immich and Open WebUI keep the language in the browser, so there is nothing to
set: their server-wide default (Open WebUI's `DEFAULT_LOCALE`) applies.

In Jellyfin, a film starts like this, when it has these tracks:

| Person's language | Audio | Subtitles |
|---|---|---|
| English or French | Their language | Forced only; full ones in their language when the audio is in another language |
| Any other | English | Full English ones (Jellyfin takes a single language, without a fallback) |

To apply it again to the accounts that already exist in one app (it replaces the audio and subtitle settings people
chose themselves in Jellyfin), with Docker:

```bash
docker exec homeroster python -m homeroster apply-language jellyfin
```

or on the Proxmox VE node (`<ID>`: HomeRoster's container):

```bash
pct exec <ID> -- bash /opt/homeroster/scripts/proxmox/cli.sh apply-language jellyfin
```

## 🎟️ Seerr permissions

Every Seerr account HomeRoster creates gets a member's permissions: **Request** (movies and shows), **Auto-approve**
(the request goes straight to Radarr or Sonarr, which start the download), **View recently added** and **Report
issues**. Nothing that shows other people's requests, issues or watchlists: a member sees their own requests and
whether a media is requested or available, never who asked for it. Change the list with the `permissions` option
of the app (names from [`seerr.py`](src/homeroster/providers/apps/seerr.py), e.g. `request, recent_view`), or set
it to `seerr` to keep Seerr's own default permissions. Radarr and Sonarr must have *Enable automatic search* on
in Seerr's *Services* settings, and Seerr's *Media available* e-mail notification tells the requester only.

## 📊 Streamystats

People sign in to [Streamystats](https://github.com/fredrikburmester/streamystats) with their Jellyfin account, so
giving it only opens it on the reverse proxy. Streamystats copies every Jellyfin user every minute but never
removes one, and has no API to do it: a person deleted from Jellyfin would keep their name and history there.
When HomeRoster deletes someone's Jellyfin account, it therefore deletes their Streamystats user and history
(playback sessions, activity, watchlists, hidden recommendations) directly in its database, in one transaction,
whether they had Streamystats or not. Give it a role that can do only that, on the Streamystats host:

```bash
sudo -u postgres psql -d streamystats <<'SQL'
CREATE ROLE homeroster LOGIN PASSWORD 'a-long-random-password';
GRANT CONNECT ON DATABASE streamystats TO homeroster;
GRANT USAGE ON SCHEMA public TO homeroster;
GRANT SELECT, DELETE ON users, sessions, activities, watchlists, hidden_recommendations, user_merges TO homeroster;
GRANT SELECT, UPDATE (excluded_user_ids) ON servers TO homeroster;
SQL
```

Then let PostgreSQL listen on the network (`listen_addresses = '*'` in `postgresql.conf`), accept that role from
HomeRoster only (`host streamystats homeroster <HomeRoster IP>/32 scram-sha-256` in `pg_hba.conf`), restart it,
and open TCP 5432 from HomeRoster in the firewall. Put the password in `.env` as `STREAMYSTATS_DB_PASSWORD`.

## 🧹 Removing a person

Removing a person with their accounts cuts their access first, then erases each account and what it holds: photos,
files, passwords, history. HomeRoster does not take an app's "OK" for granted: Immich answers before it erases
anything, so HomeRoster waits until the user has disappeared from Immich. An account that is not gone yet is listed on
the *Status* page and retried on its own (after 1, 2, 4… minutes, then every 6 hours), even if HomeRoster restarts; the
admin gets an e-mail after about 15 minutes. If Immich stays stuck, restart it: it is probably keeping a photo open,
which some disks (NTFS and other FUSE mounts, network shares) then refuse to erase.

HomeRoster only sees what the apps' APIs say. Nextcloud erases the person's folder before it answers, but does not
report a file its disk refused to delete.

## ✉️ Logos in the e-mail

Set `homeroster.logo` to put your homelab's logo (PNG or JPEG) at the top of the welcome e-mail:
`/config/logo.png` with Docker (a file next to `homeroster.yaml`), `/etc/homeroster/logo.png` in the Proxmox LXC. Each
built-in app shows its official icon, downloaded once from the [dashboard-icons](https://dashboard-icons.homarr.dev)
collection and cached; set `logo:` on an app to pick another icon name, a URL, a file, or `builtin` for
HomeRoster's own pictogram (nothing is downloaded then). The app names and logos are trademarks of their owners.

The e-mail **links** each logo by its public URL (the icon on the CDN, or HomeRoster's pictogram on jsDelivr)
instead of attaching it, so Gmail and others do not list the images as attachments. Only a local file, which
has no public URL, travels inline with the message: to avoid it too, set `homeroster.logo` to an icon name or a
URL (`https://…/logo.png`).

## 🛡️ Security

* Admin-only interface: argon2 password **and** TOTP, replay-protected codes, 5 attempts per 15 minutes per IP.
* Fingerprint instead of the code on known devices: after the first sign-in with the code, a device can register a
  passkey (Windows Hello, Android screen lock, Touch ID). It needs HTTPS and a host name (not an IP address).
* Sessions: `HttpOnly`, `Secure`, `SameSite=Strict` cookies, idle and absolute timeouts, new token after sign-in.
* Every form carries a CSRF token; destructive actions also require a fresh 2FA code.
* Strict Content-Security-Policy (no inline script or style), `X-Frame-Options: DENY`, no third-party resource.
* Secrets live in `.env` (mode 600), or in `services.yaml` (mode 600, data directory) once entered in
  the *Services* and *Apps* pages; never in the database, the logs or a page. The passwords you give to people are
  kept encrypted, so you can show or copy them on their page (each time is in the activity log). The key is
  `passwords.key`, next to the database: whoever can read the whole data directory, or a backup of it, can read them.
* Docker: an unprivileged user on a read-only filesystem with every capability dropped. Proxmox LXC: an
  unprivileged container and a dedicated system user with a hardened systemd unit.

Found a vulnerability? Please read [SECURITY.md](SECURITY.md).

## 🤖 For AI agents

Using Claude, Copilot, Cursor or another agent to install or adapt HomeRoster? Point it to
[**AGENTS.md**](AGENTS.md): a dense technical guide with the repository map, the invariants, the access
model, the installation procedure and recipes to add a VPN, a proxy, an app or a language.

## 🛠️ Development

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest                                           # end-to-end tests against a simulated homelab
ruff check src tests scripts
python tests/demo_server.py                      # the real UI on http://127.0.0.1:8765, made-up data
python scripts/take_screenshots.py               # refresh the README screenshots
```

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

## 📄 License

[MIT](LICENSE): use it, change it, sell it, ship it. Just keep the notice.

<div align="center"><sub>Made for homelabs shared with the people we love.</sub></div>
