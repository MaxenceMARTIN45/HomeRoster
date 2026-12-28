# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Announcements: write a message once and e-mail it to everybody, or to the people and extra addresses you choose. The
  text is on the left and the finished e-mail on the right, updated as you type; pictures are added from the computer,
  pasted or dropped. Each person gets their own e-mail, so nobody sees the other addresses. A test can be sent to
  yourself first, and the page of each message shows who got it and sends it again to those left.
- Announcement drafts: *Save as draft* keeps the message, its pictures and its recipients on the server, to finish or send
  it later from any device. Sending it removes the draft.
- Announcements can be sent later: choose a date and time, and HomeRoster sends the message by itself. A scheduled message can
  be changed or cancelled until then. If HomeRoster was off for more than an hour at that time, it is not sent: it goes back
  to the drafts and you get an e-mail.
- Announcement recipients can be chosen by language, alone or combined with an app.
- Announcement templates: new films of the week or of the month, new series, new features, maintenance and back to normal are
  ready to fill in, and *Save as template* keeps your own. Films and series get their own look, and a button opening your media server.
- `python -m homeroster apply-language <app>` applies each person's language again to their existing accounts in one app.
- New people get two VPN devices, `phone` and `laptop` (`homeroster.default_devices`): the form has a box
  for `phone`, `laptop` and `tv`, and a field for any other name. A configuration with `default_device: phone` gets both too.
- Welcome e-mail: the WireGuard file of each device is attached (`vpn_phone.conf`, `vpn_laptop.conf`), with buttons to
  install WireGuard on Android, iPhone, Mac and Windows, how to import the files, and a step telling the person to ask
  you for their password. These files are private keys: only use mailboxes you trust.
- E-mail button next to a person's password: sends it to them in clear text, after a confirmation, and is in the
  activity log.
- Person page: the current password, hidden, with an eye button to show it (for 30 seconds) and a copy button. Only the
  passwords set in HomeRoster from now on: they are kept encrypted, and each display is in the activity log.
- E-mail button next to each VPN device: sends its owner the `.conf` file (or the invitation and its QR code), in
  their language, after a confirmation. It is greyed out without an e-mail address or SMTP settings.
- Fingerprint sign-in: on a device where the 2FA code was typed once, HomeRoster offers to register a passkey
  (Windows Hello, Android screen lock, Touch ID). That device then asks for the password and the fingerprint instead
  of the 6-digit code. Other devices still ask for the code. Devices are listed and removed in *Settings*.
- Last name: logins are `first_last` (`julia_martin`, then `julia_martin_2`), VPN devices `julia_martin - phone`;
  the apps show the first name only (Immich, Open WebUI, Seerr, Navidrome, Home Assistant, Nextcloud). Jellyfin
  and Emby, which show their login, get "Julia Martin". Existing people keep their logins.
- Giving an app sends the person an e-mail announcing it, the new app first, then their other apps.
- TV devices: a VPN device named `<person> - tv…` only opens Jellyfin (`homeroster.tv_apps`), and only if
  its owner may, whatever the owner's other rights, an admin's included. The person page shows a TV badge.
- Accounts to link: the accounts found in the apps that HomeRoster did not create, each linked in one click to an
  existing person or to a new one (who is granted the app). Jellyfin, Emby, Plex, Immich, Open WebUI,
  Audiobookshelf, Navidrome, Vaultwarden and Home Assistant can list their accounts.
- Server status: click a service to open its settings; one that is not configured says what to fill in.
- The e-mail (SMTP) settings can be changed from the Services page.
- Proxmox LXC installer: finds the VPN, the reverse proxy and the apps running in the node's containers and fills in
  their URLs; anything not found is left empty for the interface.
- Deleting a person with their accounts opens a red warning that lists every app and what it erases (photos,
  files, passwords first); the delete button stays disabled for 10 seconds. A `rest` app sets what it erases
  with `data_kind` (`files` for Nextcloud).
- Status page: the accounts of removed people that an app has not finished erasing, with a *Try again now* button.

### Changed

- Jellyfin accounts of English and French speakers start films with the audio in their language and forced subtitles only,
  or full subtitles in their language when the audio is in another one. Other languages get English audio and subtitles.
  Existing accounts: `python -m homeroster apply-language jellyfin`.
- E-mails are sent by "Alex's server" when `mail.from_name` is empty or only the owner's name, and their subjects no
  longer repeat it: "VPN access for laptop", "Your password", "New app: Immich".
- Welcome e-mail: the install buttons and the VPN files are tiles of the same size, two per row, and people who may use
  Jellyfin are told to ask for their TV's file.
- The e-mail holding a password names only the apps the person has access to and an account in.
- Suggested device names are `phone`, `laptop` and `tv` in every language.
- Jellyfin is described as a streaming platform for movies and TV shows.
- Generated passwords are far stronger: four words among 12,000 (37 before) and two three-digit numbers
  at random places, `Tiger-482-Lamp-Orchard-307-Cloud`. 2^77 possibilities instead of 2^22, even for someone who knows
  the code and the word lists. The words are in the language of the person, not of the interface.
- Apps are listed in the same order on every page and in the e-mails: films (Seerr right after Jellyfin), photos,
  files, passwords, AI chats, home.
- New-app e-mail reworded in French and English ("Julia, une nouvelle appli t'attend"). The emoji of the e-mail
  titles is added by the template, slightly smaller and raised to sit on the text instead of below it.
- Deleting a person checks the two-factor code before the red warning, so the countdown cannot let it expire.
- E-mail footer: "Sent by HomeRoster".
- "Homelab" becomes "server" in every language ("Maxence's server", "Serveur de Maxence").
- Welcome e-mail: one colour identity, violet to cyan; the banner frames the server's logo, and every app's
  "Open" button has the same colour.
- Navigation: Services, Apps and Accounts to link are in the sidebar (no more Settings > Services).
- Server status opens at once: the services are tested right after, each for 6 seconds at most, and a test from
  the last minute is reused. The people pages reuse the VPN's device list for 10 seconds.
- The generated configuration no longer contains example LAN addresses: an address is either found or empty.
- Dependencies updated to their latest releases: FastAPI 0.165, uvicorn 0.55, httpx 0.29, PyOTP 2.12, segno 1.6.6,
  ruff 0.17. The Docker image runs Python 3.15; CI tests Python 3.11 to 3.15.
- HTTP client switched from `httpx` to its maintained fork `httpx2` 2.18 (same API; Starlette's test client now
  prefers it). TLS certificates are checked against the operating system's trust store instead of `certifi`'s
  bundle, so an internal CA installed on the host is now trusted.

### Fixed

- E-mails now carry their date: it was missing, and some mail servers refuse an e-mail without it.
- When a mail server refuses an e-mail, HomeRoster shows the server's answer (a quota, a spam filter...) instead of only
  `SMTPDataError`.
- Gmail no longer folds parts of an e-mail behind "..." when the same one is sent again: each e-mail stays out of the
  previous ones' conversation.
- New icons show at once after an update (the copy button of the password was blank): `icons.svg` is now loaded with a
  hash of its content too.
- Deleting a person really erases their data. Immich answers "OK" before erasing the photos and may fail afterwards
  (a file still open): HomeRoster now waits until the user is gone, and starts the deletion again when it stalls.
  Nextcloud, which erases the files before answering, is no longer cut off after 20 seconds. Whatever an app has not
  finished is remembered, retried until it is done, even after a restart, and e-mailed to the admin when it lasts.
- Wide logos (Nextcloud's) keep their proportions in the welcome e-mail instead of being squashed into a square.
- The deletion warning's scrollbar sits exactly halfway between the app cards and the red border.
- Nextcloud (and ownCloud) is shown in red in the deletion warning without `data_kind`: an app saved from the
  Apps page has none. Only the list of apps scrolls in that warning, with a thin red scrollbar.
- The red deletion warning also opens when the accounts are kept, and an update now reaches the browser at
  once: `app.js` and `app.css` are loaded with a hash of their content instead of the version number.
- Immich accounts are deleted for good instead of going to Immich's trash, which kept the e-mail taken: the
  same person could not be created again (HTTP 500).
- Proxmox LXC: the `update` command is installed in `/usr/bin` (it was not found under `pct enter`), and the setup
  token is printed again at the end of the install.

## [1.0.0] - 2026-11-26

### Added

- One-tap onboarding: VPN device with QR code, reverse-proxy access, app accounts and welcome e-mail, with live progress.
- Access rights rebuilt from HomeRoster's database every 5 minutes, with self lock-out protection.
- VPNs: WGDashboard, wg-easy, plain WireGuard (`wg0.conf`), PiVPN, and the invitation VPNs Tailscale, Headscale,
  NetBird and ZeroTier. Reverse proxies: Nginx Proxy Manager, Traefik, Caddy, nginx, SWAG, HAProxy, Zoraxy.
  The installer asks which ones you use; `scripts/host-watcher.sh` reloads file-based services.
- Apps: Plex (server sharing by e-mail), Emby, Audiobookshelf, Navidrome, Vaultwarden (invitations) and
  Home Assistant (WebSocket API: OS, Container and Core).
- Settings > Services: add, change or remove apps, switch VPN or reverse proxy from the interface; each change is
  tested, saved to `services.yaml` and applied without a restart.
- The installer asks which apps you run. Proxmox VE: a one-command LXC installer and an `update` command that
  keeps every setting and rolls back on failure.
- A language picker in the sidebar.
- The person's language is applied to their Seerr, Jellyfin (audio and subtitles) and Nextcloud accounts.
- App connectors: Jellyfin, Seerr, Immich, Open WebUI, and a declarative `rest` connector configured in YAML.
- 10 languages (English, Chinese, Hindi, Spanish, French, Arabic with right-to-left layout, Portuguese, Russian,
  German, Italian), chosen at setup; per-person e-mail language; one JSON file per language.
- Welcome e-mail with your homelab's logo, the official app icons (dashboard-icons, cached) and an in-app preview.
- Admin-only access with argon2 and TOTP, CSRF protection, strict CSP and brute-force throttling.
- Interactive installer, `homeroster check` command, hardened Docker image.
