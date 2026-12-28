# Patyk

Patyk is a self-hosted web app that manages MikroTik wifi access lists (ACLs)
from one place. You keep a single master list of rules. Patyk compares it with
every router, shows the differences, and writes the changes over SSH.

It supports both flavours of RouterOS wireless access lists:

- legacy CAPsMAN (`wireless` package): `/caps-man/access-list`
- the `wifi` package (including its CAPsMAN): `/interface/wifi/access-list`

## The problem

With several MikroTik access points or CAPsMAN controllers, each router has
its own access list. Over time the lists drift apart: a device is allowed on
one router and forgotten on the next, rules are in a different order, old
entries are never removed. Editing each router by hand is slow and error-prone.

## Benefits

- One master list instead of N lists to keep in sync by hand.
- Nothing is written to a router without a preview of the exact changes.
- Every router write is preceded by a snapshot, so you can roll back.
- Devices that tried to connect and were rejected show up as candidates you
  can allow or reject with one click.
- Nothing is installed on the routers. Patyk only needs SSH access.
- The router stays the source of truth: after each change Patyk reads the
  list back and verifies it.

## Features

- **Master ACL.** One ordered list of rules (MAC address, network, accept or
  reject, comment, enabled or disabled). Add, edit, reorder (drag and drop),
  enable, disable and delete rules. Rules can be imported from an existing
  router ACL, with a preview.
- **Sync and drift detection.** Patyk compares the master with each router's
  live ACL and lists the inconsistencies (missing, extra, changed, misordered
  rules). You can fix one finding or all of them. Every fix and every sync
  shows a plan first (an "apply plan" listing the router commands as add, set,
  move and remove operations) and you confirm it.
- **Per-router view.** The ACL page shows every rule on every router. You can
  also edit a single router's rule directly and see the raw ACL.
- **History and rollback.** A snapshot of the ACLs is taken before each router
  write. The History page lists snapshots and can roll a router back, again with a
  plan to confirm. The number of snapshots kept is set by `history_limit`
  (default 200).
- **Candidates and insights.** Patyk reads the routers' rejection and connect
  log lines and DHCP leases. Devices that were rejected (or are connected
  without a rule) are listed with host name, IP, signal, AP and SSID where
  known. A MAC check tells you what each router would do with a given MAC.
  A background poll refreshes this data (`poll_interval`, default 900 seconds,
  0 turns it off, minimum 60).
- **Last used per rule.** Each rule shows when it last let a device on or
  rejected one. For accept rules Patyk uses the router's own
  `last-logged-in` value where the router provides it, and it replays the
  log lines through the router's ACL.
- **Networks.** In an ACL rule, "network" means a RouterOS interface list.
  The same logical network (for example "guests") can be a different
  interface list on different routers. On the Networks page you give a network
  a name and match the routers' interface lists to it. Patyk reads VLANs,
  SSIDs, AP interfaces and datapaths from the routers and uses them to propose
  matches. The master rule refers to the network, and each router gets the
  rule written with its own interface list. Two master rules that end up as
  the same rule on a router are shown as "twin"; Patyk refuses to enable or
  disable one of them alone and refuses network changes that would create
  such a pair, so link their networks on the Networks page first. The
  Refresh button on that page rereads the routers' network configuration;
  the periodic poll does not.
- **Devices.** Add, edit and remove routers on the Configuration page, with a
  connection test. Patyk never writes to a router while doing this.
- **Authentication.** The web UI and API are protected by a password (HTTP
  Basic).
- **Responsive UI.** Works on phones and desktops, with dark and light themes.
  The ACL table turns into cards on narrow screens.

## Requirements on the MikroTik side

- RouterOS 7 with either the `wireless` package (legacy CAPsMAN) or the
  `wifi` package. Set `capsman: true` for the first and `wifi: true` for the
  second per device in the config, or choose the type on the Configuration
  page. If both are true, legacy CAPsMAN wins.
  Patyk uses `:serialize to=json`, so the release must have `:serialize`;
  check with `:put [:serialize to=json {a=1}]` in the router terminal.
- SSH enabled (`/ip/service`, port 22 by default) and reachable from the host
  running Patyk.
- A dedicated user for Patyk. The group Patyk was developed with has
  `ssh,read,write`:
  - `ssh` to log in;
  - `read` for everything Patyk reads: the access list, registration table,
    log, DHCP leases, VLANs, wifi/CAPsMAN configuration;
  - `write` to change the access list. A read-only group works for viewing
    and for candidates, but any apply, fix, rollback or rule edit fails.
  - `sensitive` is not needed. Patyk asks wifi configuration tables only for
    the SSID, datapath and VLAN fields, never the passphrase.
- Logging for candidates and last-used. Patyk reads the router's memory log
  for wireless and CAPsMAN lines (connected, roamed, rejected by access list).
  The default RouterOS logging rules usually send these to memory at info
  level. If
  yours does not, add for example:
  `/system/logging add topics=wireless,info action=memory`
  On the `wifi` package, rejection lines may only appear at debug level
  (`topics=wireless,debug`); Patyk matches them loosely and this has not been
  verified on every release. Without the log lines the candidates and
  last-used features show less, but nothing else is affected.

### SSH key setup

Patyk logs in with an SSH key, not a password. Generate a key pair on the
host that will hold the config:

```sh
ssh-keygen -t ed25519 -N '' -f config/id_ed25519
chmod 600 config/id_ed25519
```

Then on each router (upload `id_ed25519.pub` first, for example with
`scp`; the user name `patyk` and group name are examples):

```
/user group add name=patyk-group policy=ssh,read,write
/user add name=patyk group=patyk-group password="<long random password>"
/user ssh-keys import public-key-file=id_ed25519.pub user=patyk
```

For a read-only trial use `policy=ssh,read`. Optionally restrict the user to
the Patyk host with `/user set patyk address=192.0.2.10/32`.

Set `username: patyk` and `private_key_file: config/id_ed25519` in the config.

### Optional: host key checking

If `config/known_hosts` exists, Patyk loads it and refuses routers whose host
key is not listed. If the file is missing, any host key is accepted and a
warning is logged. To create it:

```sh
ssh-keyscan -t ed25519 192.0.2.1 192.0.2.2 > config/known_hosts
```

Check the fingerprints against the routers before trusting the file.

With `known_hosts` present, add a new router's key before adding the router
(`ssh-keyscan -p <port>` for a port other than 22); no restart is needed.

## Installation (Docker)

Build the image from the repository root (it builds the frontend and the
backend into one image):

```sh
docker build -t patyk-app .
```

or run `./build.sh`, which does the same.

Prepare a config directory with the config file, the key and optionally
`known_hosts`:

```sh
mkdir -p patyk/config patyk/logs
cp backend/sample.yaml patyk/config/config.yaml
cp config/id_ed25519 patyk/config/        # the key from the section above
$EDITOR patyk/config/config.yaml
```

In `config.yaml`, set the router login (`username`, `private_key_file`,
`port`) under `global` and list your routers under `devices` with `name`,
`address`, and `capsman` or `wifi`. Each device can override `username` and
`port`. The first start needs at least one device; later ones are added on the
Configuration page. See `backend/sample.yaml` for all options (`history_limit`,
`poll_interval`, `password`).

Run it:

```sh
docker run -d \
  --name patyk \
  -p 8180:5000 \
  --restart=unless-stopped \
  -e PATYK_PASSWORD='choose-a-password' \
  -v /etc/localtime:/etc/localtime:ro \
  -v "$PWD/patyk/config:/backend/config" \
  -v "$PWD/patyk/logs:/backend/logs" \
  patyk-app
```

`run.sh` runs the same command with the data directory taken from
`PATYK_DATA` (default `./patyk`) and the password from your `PATYK_PASSWORD`
variable.

Open `http://<host>:8180/`. The user name is ignored; the password is the
one you set.

- The container listens on port 5000. The password comes from
  `PATYK_PASSWORD`, or from `global.password` in the config; the environment
  variable wins. Patyk refuses to start without a password.
- `config/` must be a persistent volume: it holds `config.yaml`, the SSH key,
  `known_hosts` and the database `patyk.db` (master list, history, networks,
  sightings).
- `config.yaml` is imported into `patyk.db` on the first start only. After
  that the database is authoritative: devices are edited in the web UI
  (Configuration page), global settings only in `config.yaml` followed by a
  re-import. If `config.yaml` later differs from the database, it is ignored
  and a warning is logged. Set `PATYK_REIMPORT_CONFIG=1` for one start to
  import it again: a changed file replaces the whole device list and discards
  changes made in the UI; other data of dropped devices stays.
- A health check is available at `/healthcheck` (no password).
- Logs are written to `/backend/logs`.

## Local development

Backend (Python 3.15; the Docker image uses `python:3.15-slim`):

```sh
cd backend
python3 -m venv venv
venv/bin/pip install -r requirements.txt -r requirements-dev.txt
venv/bin/python -m pytest        # enforces 100% line and branch coverage
```

Run the backend with `config/config.yaml` and a password in place:

```sh
PATYK_PASSWORD=dev venv/bin/python backend.py     # listens on port 5000
```

The backend serves the built frontend from `frontend/dist`.

Frontend (Vue 3, Vite), in `frontend/`:

```sh
npm install
npm run dev            # dev server with hot reload
npm run build          # production build
npm test               # unit tests (vitest)
npm run test:visual    # headless-browser layout, contrast and a11y gate
```

`npm run test:visual` needs a few tools outside the repository; see
`frontend/README.md`.

The repository has a `pre-commit` configuration (`.pre-commit-config.yaml`).

## Security notes

- The web UI uses HTTP Basic authentication. Over plain HTTP the password is
  sent in cleartext. Run Patyk only on a trusted LAN, or put it behind a
  reverse proxy that terminates TLS. Do not expose it to the internet.
- Anyone who can log in can change the access lists of all configured
  routers, and can add devices, which makes Patyk open SSH connections to any
  host it can reach. Use a long password.
- Protect the SSH private key (`chmod 600`, readable only by the user that
  owns the config directory) and give the router user only the policies it
  needs. Use `known_hosts` so a rogue host cannot impersonate a router.
- Values read from routers are validated before they are used in router
  commands.

## Limitations

- Rules cover a MAC address (or any MAC), an interface list (or any) and an
  accept or reject action. Other access list fields (SSID, signal range,
  time, passphrase) are not managed.
- Only the router access lists are managed; Patyk does not change wifi
  configuration, VLANs or interface lists.
- Rejected-device candidates and last-used depend on the routers' memory log
  (which rotates) and on the log wording of the RouterOS release.
- Writes are serialised by one global lock, and the router is read over a new
  SSH session for each operation. This suits a handful of routers.
- One shared password; no per-user accounts or roles.

## License

Patyk is released under the MIT License. See [LICENSE](LICENSE).

`backend/data/oui.tsv` is derived from the public IEEE registry (see its
header and `backend/scripts/update_oui.py`).
