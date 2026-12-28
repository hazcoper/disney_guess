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
"""
```
The image is built on the server. Downloaded frames are kept in the `frames`
volume. Redeploying ends running games.

The game is only reachable from the server itself, so put HTTPS in front of it:
- **Tailscale on the server:** run `tailscale funnel --bg 5050` there (see step 2
  below).
- **A reverse proxy:** point it at port 5050 with WebSockets enabled. If the proxy
  runs on another machine, set `BIND = 0.0.0.0`.

Use either Komodo or the Mac install below, not both: they share port 5050.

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
| Take it offline | `tailscale funnel reset` (clears all Funnel settings) |
| Stop the server | `launchctl bootout gui/$UID/disney-guess` |

If `tailscale` isn't found, use
`/Applications/Tailscale.app/Contents/MacOS/Tailscale` instead.

Keep it to one gunicorn worker: rooms live in that process's memory.
