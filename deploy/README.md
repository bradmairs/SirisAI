# Deploying SirisAI + SirisOS with Docker Compose

This folder runs both apps on one server, already wired together. SirisOS
reaches SirisAI at `http://sirisai:8000`, and SirisAI reaches SirisOS at
`http://sirisos:6464`, both on the stack's own network. The keys they use
for each other are generated once and kept in `.env`.

## First time

On the server, with Docker and the Compose plugin installed:

```bash
git clone https://github.com/bradmairs/SirisAI.git
cd SirisAI/deploy
./setup.sh        # secrets, settings files, data folders, SirisOS checkout
```

`setup.sh` is safe to re-run and never overwrites a file you've edited. It:

- creates `.env` with three random secrets;
- clones SirisOS next to SirisAI (`../../SirisOS`, or wherever `SIRISOS_SRC`
  in `.env` points);
- checks the SirisOS checkout is on `main`. The SirisAI integration
  (SirisOS ADR 110) used to be applied here as a patch on a local branch
  called `sirisai-integration`. It's in SirisOS main now, so a checkout
  still on that branch is told to switch back;
- creates `sirisai.env` and `sirisos.env` from each app's own `.env.example`,
  so every setting is listed there with its explanation.

Then edit three things and start:

1. **`sirisai.env`**: set a model, for example
   `SIRISAI_LLM_PROVIDER=ollama` and
   `SIRISAI_OLLAMA_BASE_URL=http://host.docker.internal:11434` (Ollama
   running on this server) or its LAN address. Then add Home Assistant,
   weather and ntfy as you want them.
2. **`sirisos.env`**: set `SIRISOS_ADMIN_PASSWORD`, then the apps SirisOS
   connects to. The example addresses (192.168.0.100) show as "down" until
   they're right.
3. **`.env`**: set `SIRIS_HOST` to the server's address as you type it in a
   browser, and the ports if 8000 or 8094 are taken.

```bash
make up       # build and start both
make check    # both healthy, each reaching the other, a model configured
```

- SirisAI: `http://<server>:8000`, using the `SIRISAI_API_KEY` from `.env`
  in its web UI.
- SirisOS: `http://<server>:8094`, signing in with `SIRISOS_ADMIN_USERNAME` /
  `SIRISOS_ADMIN_PASSWORD`.

## What to edit, where

| File | What's in it | Apply with |
| --- | --- | --- |
| `.env` | Server address, ports, timezone, the shared secrets, where SirisOS's source is | `make up` |
| `sirisai.env` | Every SirisAI setting (model, Home Assistant, cameras, email, car...) | `make restart` |
| `sirisos.env` | Every SirisOS setting (login, the apps it connects to, the brief) | `make restart` |
| `docker-compose.yml` | The wiring between the apps, volumes, ports | `make up` |

Lines starting `# set by docker-compose.yml:` in the two app files are set by
the compose file, so the two apps can't disagree about addresses or keys.
Change those in `.env`, or in `docker-compose.yml`.

## Everyday commands

```
make up        build and start          make logs       follow logs (make logs s=sirisos)
make restart   apply edited *.env       make ps         what's running
make rebuild   after pulling code       make check      health and wiring
make update    git pull both + rebuild  make backup     tar ./data into ./backups
make https     add HTTPS                make down       stop everything
make dev       live-edit mode (below)   make shell-ai / shell-os   a shell inside
```

## Editing the code on the server

`make dev` runs both apps straight from your checkouts. Saving a Python file
in `SirisAI/app/` or `SirisOS/apps/backend/app/` reloads that app within a
second or two, with no rebuild. SirisOS's web app is built into its image,
so for frontend work either `make rebuild` after changes, or run Vite on
your own machine against the server:

```bash
cd SirisOS/apps/web && SIRISOS_API_URL=http://<server>:8094 npm run dev
```

`make up` goes back to the normal images. Do that before relying on the
server day to day, since live-edit mode watches files constantly.

## HTTPS (for the microphone)

Browsers only allow the microphone on HTTPS. `make https` adds Caddy with
its own certificate authority:

- SirisAI on `https://<SIRIS_HOST>:8443`
- SirisOS on `https://<SIRIS_HOST>:8444`

To get rid of the certificate warning, trust Caddy's root certificate once
per device. Download it from `https://<SIRIS_HOST>:8443/siris-root-ca.crt`
(click through the warning one last time), then:

- **iPhone/iPad:** open it in Safari → Allow → Settings → Profile Downloaded
  → Install. Then go to Settings → General → About → Certificate Trust
  Settings and turn on "Caddy Local Authority".
- **Mac:** open it, then in Keychain Access set "Caddy Local Authority" to
  Always Trust.

Caddy's keys live in `data/caddy`. Keep that folder, or every device will
need to trust a new root.

## Updates that apply themselves

```bash
make auto-update   # once: installs the updater's cron entry and turns this on
```

It asks for your SirisAI PIN if you have one. It works whether the two apps run
together from this folder or each from its own checkout (`docker compose up` in
SirisAI and in SirisOS): Docker says which. So does `make update`.

Every night at 4 (`SIRISAI_UPDATE_CHECK_HOUR_LOCAL`), after both apps' backups,
a new release of SirisAI or SirisOS installs itself. `SIRISAI_UPDATE_MODE=notify`
in `sirisai.env` (or "Update by themselves" in SirisAI's settings) asks first,
with the release notes and an **Update now** button in the attention feed
(SirisOS's inbox); `off` doesn't check.

`updater.sh` (run every minute by cron, doing nothing unless asked):

1. Refuses if either checkout has local edits, so your changes on the
   server are never overwritten. Commit or stash them first.
2. Fast-forwards each app with a new release to its tag, rebuilds and restarts.
3. Checks both apps answer with the version they should be, and SirisAI's tool
   selection eval is no worse than before.
4. If anything fails, puts both checkouts back where they were, rebuilds,
   and tells you why ("Update to 1.3 rolled back: ...", pushed to your
   phone). That version isn't tried again until there's a newer one. Its log is `data/sirisai/update/update.log`.

`./updater.sh uninstall` removes the cron entry. `make update` still
updates by hand, without the checks.

## SSH to your other servers

SirisAI can check on and run commands on other machines on your network
("how's the NAS?", "restart nginx on the web box"). Give it a key once, then
name the servers in `sirisai.env`:

```bash
ssh-keygen -t ed25519 -N "" -C sirisai -f data/sirisai/ssh/id_ed25519
ssh-copy-id -i data/sirisai/ssh/id_ed25519.pub brad@192.168.0.127   # once per server
echo 'SIRISAI_SSH_HOSTS=nas=brad@192.168.0.127,pi=root@192.168.0.83' >> sirisai.env
make restart
```

The key lives in `data/sirisai/ssh`, mounted as the container's `~/.ssh`, so
it survives rebuilds. Commands that only look (uptime, disk, memory, service
status, logs) run straight away; anything that changes something asks you
first, showing the server and the exact command. Use a non-root account on
each server unless you want SirisAI able to do root things with your OK.

### Reboot and shut down

"Reboot the NAS", "shut down all the servers in 10 minutes" and "cancel the
shutdown" always ask first (tap Allow or Approve; a spoken "yes" isn't
enough). With a non-root account, allow just the power commands without a
password, on each server:

```bash
echo "brad ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff, /usr/sbin/shutdown" | sudo tee /etc/sudoers.d/sirisai
sudo chmod 440 /etc/sudoers.d/sirisai && sudo visudo -cf /etc/sudoers.d/sirisai
```

(Check the paths with `which systemctl shutdown`.) If SirisAI itself runs on
one of the servers, set `SIRISAI_SSH_SELF_SERVER` to its name, so "all" does
that one last. Note that shutting down the server SirisAI runs on takes
SirisAI down with it, until someone turns it back on.

### Wake, watch, updates and disks

- **Wake-on-LAN** ("wake the NAS"): turn it on in the server's BIOS and
  network settings. SirisAI learns each server's MAC while it's up. A
  container can't broadcast onto your LAN, so either set
  `SIRISAI_SSH_WAKE_RELAY` to a server that stays on (it sends the packet for
  SirisAI), or enable Home Assistant's `wake_on_lan:` integration.
- **The server watch** checks every 15 minutes and puts disks over 90%,
  failed services and servers that stop answering in the attention feed,
  with Restart and Wake buttons. Each morning it also lists waiting OS
  updates (Install updates, and Reboot when one is needed) and checks the
  disks (SMART, ZFS, RAID).
- **Permissions:** ask "what permissions are you missing on the NAS?". SirisAI
  checks with sudo and gives the exact line to add for what's missing. Rules
  must name exact commands: Ubuntu 25.10's `sudo-rs` doesn't accept wildcards
  in arguments. Restarting a service takes one rule per service, e.g.
  `brad ALL=(root) NOPASSWD: /usr/bin/systemctl restart nginx.service`.
  Allowing apt lets that account install packages as root, so leave it out if
  that's too much. SMART needs `smartmontools` installed.
- **Without a rule, it asks.** When sudo needs a password, SirisOS and
  SirisAI's own page show a password box and carry on with what you typed. It's
  used once and never kept. Reboots set for later, and anything SirisAI does by
  itself, can't ask, so they still need the rule. Use HTTPS or a VPN to reach
  SirisOS: over plain HTTP the password crosses your network unencrypted.

### An approval PIN, and the Settings page

- **PIN:** set `SIRISAI_APPROVAL_PIN` in `.env` (in `.env` only, never on
  the Settings page). Rebooting or shutting down servers, installing
  updates, SSH commands that change things and saving settings then need
  it. Someone with your unlocked phone or the wall tablet can't do them
  with a tap. Five wrong PINs lock these for 10 minutes and send an urgent
  alert. Phone notifications offer only Decline for these actions, and a
  spoken "yes" never approves them. SirisOS's approve button gets
  `403 pin_required` for them until SirisOS asks for the PIN.
- **Expiry:** an action held for approval can't be approved after
  `SIRISAI_APPROVAL_EXPIRY_MINUTES` (15). Its feed item closes as expired.
- **Settings page** (web UI, Settings tab): server, approval and daily-job
  settings. Saved values go to `data/sirisai/settings-overrides.json`, win
  over `.env` and survive restarts and updates. Most apply at once; the
  page says which need a restart (`docker compose restart sirisai`).

### Homelab upkeep

- **Container updates:** with the Docker socket mounted (it is in this
  stack), SirisAI checks every morning for containers whose image has a
  newer version, and offers **Update all** in the feed. Each one is
  recreated with the same settings and rolled back if it doesn't come up
  healthy. SirisAI never updates itself this way (see "Updates that apply
  themselves"). To leave a container alone, add its name to
  `SIRISAI_CONTAINER_UPDATE_EXCLUDE` or give it the label `siris.update=false`.
- **Backups on your servers:** list them in `SIRISAI_SERVER_BACKUPS`, e.g.
  `nas:zfs:tank/data,nas:path:/mnt/backups/restic`. One more than 26 hours
  old shows up in the feed, and on the 1st of each month SirisAI reads a
  random file back out of each. Reading may need the SSH account to be able
  to read the backup folder.
- **New devices on the network:** with UniFi set up, a device that joins and
  hasn't been seen before appears with **Name it** and **Block**.
- **Internet outages:** SirisAI checks the connection every minute and
  posts a weekly summary on Mondays, with a speed test every 6 hours. Ask
  "how many times did the internet drop this month?" for evidence for your
  ISP.
- **Certificates and domains:** add domains to `SIRISAI_SECURITY_DOMAINS` and
  any HTTPS hosts to `SIRISAI_SECURITY_CERT_HOSTS`. HTTPS on each SSH server
  is checked anyway. Anything expiring within 14 days appears in the feed.

All of these are on the Settings page too.

### Home: energy, away mode, cameras

- **Energy report:** every Monday, from Home Assistant's energy and power
  sensors. Set `SIRISAI_ENERGY_METER_ENTITY_ID` to the house meter for the
  total (or in Settings, Home), and `SIRISAI_ENERGY_FLAT_RATE` if there's no price sensor. Leave the
  fridge out of "left on overnight" with `SIRISAI_ENERGY_IGNORE`.
- **Away mode:** when presence says everyone's out, SirisAI offers the
  `away` protocol (or runs it with `SIRISAI_AWAY_MODE=auto`) and undoes it
  when someone's back. Doors stay locked and the garage stays shut.
- **Camera digest:** at 12pm, 6pm and 10pm, one message summarising what
  Frigate saw. Turn off per-event notifications in Frigate or Home Assistant
  to get the benefit.
- **Audit digest and settings history:** a weekly summary on Sundays of what
  SirisAI did, and **Undo** next to each change on the Settings page.

### Health

SirisAI is the one place health data lives; SirisOS 5.8 shows it.

- **Apple Health** arrives through Health Auto Export (set up on SirisOS's
  Training page). If it stops for 36 hours, the feed says so.
- **Years of history:** in the Health app, tap your picture → Export All
  Health Data, then upload `export.zip` on SirisOS's Health page (or
  `POST /siris/health/apple-export`).
- **Privacy:** with a cloud model for chat, health answers come from SirisAI's
  own words or a local Ollama model (`SIRISAI_FAST_LLM_PROVIDER=ollama`),
  never the cloud one (`SIRISAI_HEALTH_PRIVATE`).
- **Export or delete** a date range from SirisOS's Health page; there's also a
  printable summary for a doctor.

## Two AI machines (a Mac mini beside the GPU server)

One 12 GB card can't keep a chat model and a vision model loaded together:
each photo or camera look unloads the chat model, and the next reply waits
~9 s while it loads again. With a second Ollama machine, give each one a job
so neither swaps. Install Ollama on the Mac (`OLLAMA_HOST=0.0.0.0`, and
`OLLAMA_KEEP_ALIVE=-1` so models stay loaded), pull the models, then in
`docker-compose.override.yml`:

```yaml
      # Chat and photos on the Mac (more memory, both stay loaded)
      SIRISAI_OLLAMA_BASE_URL: http://<mac>:11434
      SIRISAI_VISION_BASE_URL: http://<mac>:11434
      # Short requests and embeddings on the GPU server
      SIRISAI_MODEL_ROUTER_POLICY: prompt_length
      SIRISAI_FAST_LLM_PROVIDER: ollama
      SIRISAI_FAST_LLM_OLLAMA_BASE_URL: http://<gpu-server>:11434
      SIRISAI_FAST_LLM_OLLAMA_MODEL: llama3.1:8b
      SIRISAI_EMBEDDING_BASE_URL: http://<gpu-server>:11434
      # If either machine is down, the other answers instead
      SIRISAI_OLLAMA_FALLBACK_BASE_URLS: http://<gpu-server>:11434
```

Plain home commands ("turn off the kitchen lights") don't use a model at all
(`SIRISAI_QUICK_COMMANDS`). Embeddings must come from the same model on
whichever machine serves them, or stored memories stop matching; moving
`SIRISAI_EMBEDDING_BASE_URL` is fine as long as `SIRISAI_EMBEDDING_MODEL`
stays the same. Check the split with `GET /siris/timings` and the
Speed card in SirisOS after a day.

## Data and backups

Everything that matters is in `./data`:

- `data/sirisai`: SirisAI's database and SSH identity
- `data/sirisos`: SirisOS's state, standards library and logs
- `data/caddy`: the HTTPS certificate authority

SirisAI backs up its own database every night at 2am into
`data/sirisai/backups` (a consistent copy while it runs, the newest 14
kept), and on the 1st of each month restores the newest one into a scratch
file to prove it opens. Set `SIRISAI_BACKUP_COPY_TO` to a folder mounted
from another disk or a NAS (add the mount under the sirisai service's
`volumes`) to keep a copy off this disk. `make backup` still writes a dated
archive of all of `./data` to `./backups`; for a guaranteed-consistent copy
of SirisOS's files with it, run `make down` first.

Container logs are capped at 30 MB per app. `.env`, `sirisai.env`, `sirisos.env`, `data/` and `backups/` are
git-ignored.

## Notes

- **Docker socket:** SirisAI mounts `/var/run/docker.sock` so self-healing
  and the `docker_*` tools can see and restart containers. Remove that line
  from `docker-compose.yml` if you'd rather it couldn't.
- **Second Brain:** to use the Second Brain, clone the vault into
  `data/sirisai/second-brain` and set
  `SIRISAI_BRAIN_PATH=/app/data/second-brain` in `sirisai.env`.
- **Existing setup:** if you already run SirisAI or SirisOS with their own
  compose files, stop those first (`docker compose down` in each). This
  stack uses the same ports. To keep your history, copy SirisAI's `data/`
  into `data/sirisai/`, and SirisOS's `data/app/` and `data/standards/` into
  `data/sirisos/app/` and `data/sirisos/standards/`.
