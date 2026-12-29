# One Frame

Guess the Disney movie from a single frame, against your friends. Rules, design
and file overview are in [PLAN.md](PLAN.md).

## Run it locally
Needs Python 3.10 or newer.
```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py        # http://localhost:5050
```

## Save frames to a folder
```
.venv/bin/python downloader.py        # http://localhost:5070
```
Click a movie and choose how many frames to save: 1 in every 10, for example. To
download several with the same settings, tick the circle on each one. A yellow
card has 1 to 30 frames saved, a green one more than 30.

The list holds the Disney movies. For any other movie on animationscreencaps.com
(DreamWorks, Ghibli, Illumination…), type its name and press Enter or **Search
website**. Once you download one, it stays in the downloader's list and the game
offers it too, from its `movie.json`.

Use `--folder` to save somewhere other than `movies/`. Other devices on your
network can open the page too, at this computer's address; `--host 127.0.0.1`
prevents that.
```
movies/hercules-1997/movie.json       # settings and saved frame numbers
movies/hercules-1997/thumbnail.jpg
movies/hercules-1997/frames/000001.jpg
```
- **Resume:** the Downloads page lists unfinished movies, even after a restart.
- **Get more:** choose a smaller number. Frames you already have are kept and not
  downloaded again.
- **If the site refuses** or shows a robot check, all downloads stop.

The game looks here first (or in `MOVIES_DIR`), then among frames kept from
earlier games, then on the website. New movies are picked up without a restart.

## Host it with Komodo
Create a Stack with these settings, then deploy it:

| Setting | Value |
|---|---|
| Server | the machine to run it on |
| Repo | `hazcoper/disney_guess` |
| Branch | `main` |
| File paths | `compose.yaml` |

Or as a Komodo resource file:
```toml
[[stack]]
name = "disney-guess"
[stack.config]
server = "my-server"
repo = "hazcoper/disney_guess"
branch = "main"
file_paths = ["compose.yaml"]
environment = """
BIND = 127.0.0.1
PORT = 5050
MOVIES_DIR = /path/on/the/server/movies
"""
```
The image is built on the server. Downloaded frames are kept in the `frames`
volume. Redeploying ends running games. Set `MOVIES_DIR` to a folder on the server
holding what `downloader.py` saved.

The game is only reachable from the server itself, so put HTTPS in front of it:
- **Its own Tailscale address:** see below.
- **Tailscale on the server:** run `tailscale funnel --bg 5050` there (see step 2
  below). This uses the server's own address.
- **A reverse proxy:** point it at port 5050 with WebSockets enabled. If the proxy
  runs on another machine, set `BIND = 0.0.0.0`.

Use either Komodo or the Mac install below, not both: they share port 5050.

### Its own address
The stack can join your Tailscale network as a separate device, which gives the
game an address like `https://disney-guess.your-network.ts.net`. Friends don't
need Tailscale.
1. Sign in once, on the server. This waits until you open the link it prints and
   approve the device:
   ```
   docker run -d --name ts-login -v disney-guess_tailscale:/var/lib/tailscale \
     --entrypoint tailscaled tailscale/tailscale:stable \
     --tun=userspace-networking --statedir=/var/lib/tailscale
   docker exec -it ts-login tailscale up --hostname=disney-guess
   docker rm -f ts-login
   ```
   Do this before step 2: the stack's own container only waits a minute, then
   starts over with a new link.
2. Add `COMPOSE_PROFILES = tailscale` to the stack's environment and deploy it.
   To use another name, set `TS_HOSTNAME` too, and use it in step 1.
3. In the Tailscale admin page, turn off key expiry for the device. Otherwise the
   address stops working when its login runs out.

The login is kept in the `tailscale` volume, so redeploying doesn't ask again.

## Host it on a Mac without Docker
1. Get the code and start it in the background. It restarts by itself after a
   crash and at login:
   ```
   git clone https://github.com/hazcoper/disney_guess.git
   cd disney_guess
   ./deploy/install_mac.sh
   ```
   If your Python is too old: `brew install python`, then run it again.
2. Install [Tailscale](https://tailscale.com/download/mac) and sign in. Then
   give the game a public HTTPS address:
   ```
   tailscale funnel --bg 5050
   ```
   The first time, it asks you to approve Funnel in the browser. It then prints
   an address like `https://your-mac.your-network.ts.net` to send to friends,
   who don't need Tailscale.
3. In System Settings, stop the Mac from sleeping and turn on automatic login,
   so the game comes back after a restart.

| To | Run |
|---|---|
| Update | `git pull && ./deploy/install_mac.sh` (ends running games) |
| See the log | `tail -f ~/Library/Logs/disney-guess.log` |
| Take it offline | `tailscale funnel --https=443 off` |
| Stop the server | `launchctl bootout gui/$UID/disney-guess` |

If `tailscale` isn't found, use
`/Applications/Tailscale.app/Contents/MacOS/Tailscale` instead.

Keep it to one gunicorn worker: rooms live in that process's memory.
