# Deploying FishLabel

FishLabel is one small web process plus a SQLite database and a folder of videos. The GPU worker (SAM 3.1 / similar
search) runs separately on a GPU machine and is optional for deployment: without it you still get upload, drawing, labels,
export, accounts and locking.

## What you need
- A Linux server (a small VPS is enough: 2 vCPU / 4 GB RAM; disk sized for your videos) with Docker + Docker Compose.
- A domain name whose DNS `A` record points at the server (needed for HTTPS; Caddy gets the certificate for you).
- Ports 80 and 443 open.

## Steps (Docker + automatic HTTPS)
```
git clone <your repo> fishlabel && cd fishlabel
cp deploy/env.example .env        # then edit it: FISHLABEL_DOMAIN, FISHLABEL_ADMIN_PASSWORD, optional SAM/OpenAI settings
docker compose up -d --build
```
Open `https://<your domain>`, sign in with the admin password, then create the other accounts under the avatar menu →
**Team**. Afterwards remove `FISHLABEL_ADMIN_PASSWORD` from `.env` (it only matters on the very first start).

Passwords are checked by the password alone, so each account needs its own and they should be long: **use real passwords,
not short names.** The login locks a client out after 5 wrong tries per 10 minutes, but a guessable password is still the
weakest part of the system.

## Cloudflare (Tunnel)
Cloudflare Workers/Pages can't run this app (ffmpeg, SQLite, huge uploads), but a **Cloudflare Tunnel** works well: no open
ports, Cloudflare provides HTTPS, and you can add Cloudflare Access on top.
1. Cloudflare dashboard → Zero Trust → Networks → Tunnels → *Create a tunnel* (Cloudflared). Copy the token.
2. Add a **Public hostname** (e.g. `labels.yourdomain.com`) with service `http://app:8000`.
3. Put `CLOUDFLARE_TUNNEL_TOKEN=...` and `FISHLABEL_ADMIN_PASSWORD=...` in `.env`, then
   `docker compose -f docker-compose.cloudflare.yml up -d --build`.

**Upload limit:** Cloudflare's proxy rejects request bodies over **100 MB** on Free/Pro (200 MB Pro, 500 MB Business), which
blocks normal video uploads. Options: (a) upload from the server side (`scp` a file and register it — not built yet),
(b) a second hostname that is *not* proxied (DNS-only, via Caddy as above) used just for uploads, (c) a paid plan, or
(d) chunked uploads in the app (not built yet). Everything else (login, labelling, SAM streaming) is fine through the tunnel.

## Non-Docker
`deploy/fishlabel.service` is a systemd unit; put Caddy or nginx in front (HTTPS, and `proxy_buffering off` for the SAM
progress stream) and set `FISHLABEL_COOKIE_SECURE=1` and `FISHLABEL_TRUST_PROXY=1`.

## Connecting the GPU worker
The worker has its own token but speaks plain HTTP, so don't expose it to the internet. Keep the SSH tunnel idea from
`connect_pod.sh`: run the tunnel on the server host and point `FISHLABEL_SAM_URL` at it
(`http://host.docker.internal:9000` from inside the container; bind the tunnel so Docker can reach it, e.g.
`ssh -N -L 172.17.0.1:9000:localhost:<pod-port> ...`, and keep that address firewalled from outside). Set
`FISHLABEL_SAM_TOKEN` to the worker's token.

## Operating it
| | |
|---|---|
| Logs | `docker compose logs -f app` |
| Update | `git pull && docker compose up -d --build` (data lives in the `fishlabel-data` volume and survives) |
| Backup | `deploy/backup.sh` (consistent database copy + videos); see the script header for the Docker-volume form |
| Accounts from the shell | `docker compose exec app python -m app.manage list` (also `create-user`, `set-password`, …) |
| Health | `GET /healthz` (public, no data) |
| Capacity | tuned for ~5 people. Keep **one** app process (running jobs and the login throttle live in memory) |

## What protects it
Everything except the login page is behind a session; passwords are salted scrypt hashes; session cookies are HttpOnly,
SameSite and Secure; cross-site writes are blocked; CSP and other security headers are set; uploads are size-capped; the
container runs as a non-root user. The OpenAI/HF/worker secrets live only in `.env` / environment variables, never in git.
