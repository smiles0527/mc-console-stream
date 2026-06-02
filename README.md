# mc-console-stream

A live, public, read-only web view of your Minecraft server console.

```
PebbleHost ──SFTP tail──> relay (this) ──> Cloudflare Tunnel ──> public HTTPS ──> browsers (SSE)
            logs/latest.log   strips IPs        no port-forward
```

The relay tails `logs/latest.log` over SFTP, strips IP addresses from every
line, and streams the rest to browsers over Server-Sent Events. It binds to
`localhost` only — the internet reaches it through a Cloudflare Tunnel, so you
never open a port on your home router and your home IP stays hidden.

## 1. Install

```sh
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Pi / Linux / macOS
pip install -r requirements.txt
```

## 2. Configure

```sh
copy .env.example .env        # cp on Linux/Pi
```

Fill in your PebbleHost SFTP host / port / user / password (in the panel,
under **SFTP** / **FTP File Access**).

## 3. Run locally and test

```sh
python relay.py
```

Open <http://localhost:8080>. You should see recent console history, then live
lines as the server runs. Trigger a player join and confirm the IP shows as
`[redacted]` — **verify this before exposing it publicly.**

## 4. Make it public (Cloudflare Tunnel)

Install `cloudflared` (<https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/>),
then, with `relay.py` running:

```sh
cloudflared tunnel --url http://localhost:8080
```

It prints a `https://<random>.trycloudflare.com` URL — share that. Zero
account, zero config, good for a public feed. (Want a stable custom domain?
Set up a *named* tunnel with a free Cloudflare account + a domain instead.)

## 5. Keep it running

- **Raspberry Pi / Linux:** wrap `relay.py` and `cloudflared` in `systemd`
  services (or a `tmux` session for a quick start).
- **Windows PC:** run both via Task Scheduler at logon, or NSSM as services.

## Responsibility notes

- **IPs are stripped at the relay**, never in the browser — that's the one
  hard rule. The filter lives in `redact_ips()` in `relay.py`.
- **The console is fully public and live.** Anything typed into the server
  console appears instantly. Never paste tokens, passwords, or RCON into it
  once this is running.
- The feed is **one-way**: browsers can only watch, never send commands back.
