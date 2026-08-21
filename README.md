# fireflies-desk

A local meeting inbox for [Fireflies.ai](https://fireflies.ai). It watches your
account for new recordings, tells you the moment one lands, and saves the
transcript and the AI summary as two Markdown files in a folder you choose.

Nothing leaves your machine except the calls to Fireflies itself, and nothing is
downloaded until you ask for it.

![The web app listing recent meetings](docs/web-app.png)

Three surfaces over one small daemon:

| Surface | For |
|---|---|
| **Web app** — `http://127.0.0.1:8787/` | The full list: download, re-download, choose where files go, change how often it checks |
| **Bar applet** — `contra.fireflies` | Glance and grab: a chip that lights up when something is new, one click per meeting |
| **Notification** | Finding you: "New Fireflies recording", with **Download** and **Open** buttons |

<p align="center">
  <img src="docs/bar-applet.png" alt="The Omarchy bar applet panel" width="420">
</p>

## Requirements

- **Python 3.11+** — standard library only: no third-party packages, no node, no build step.
- **libnotify** (`notify-send`) for desktop notifications. Optional; without it
  the web app and applet still work.
- **[Omarchy](https://omarchy.org) 4** for the bar applet. Optional; the daemon
  and web app run on any Linux desktop with systemd user services.

## Install

```sh
git clone https://github.com/matt-shearing/fireflies-desk.git ~/dev/fireflies-desk
cd ~/dev/fireflies-desk
./install.sh
```

`install.sh` symlinks the CLI into `~/.local/bin`, installs and starts the
`fireflies-desk` user service, adds a **Fireflies** launcher entry for the web
app, and installs the bar applet. Pass `--no-plugin` to skip the applet.

On Omarchy you can install it as a plugin instead, then run the installer from
where it lands:

```sh
omarchy plugin add https://github.com/matt-shearing/fireflies-desk.git --enable --yes
~/.config/omarchy/plugins/contra.fireflies/install.sh
```

Then paste your API key once, from
[app.fireflies.ai → Integrations → Fireflies API](https://app.fireflies.ai/integrations):

```sh
fireflies-desk open          # the web app asks for it on first run
# or
fireflies-desk setup --key ff_xxxxxxxx
```

The key is verified against the API *before* it is written, and stored at mode
`600` in `~/.config/fireflies-desk/env`. It is sent to Fireflies and nowhere
else — in particular, never to the browser.

## Remove

```sh
./uninstall.sh
```

That stops and removes the service, the CLI symlink, the launcher entry, the
icon and the bar applet. It deliberately leaves your downloaded Markdown, your
API key, and the ledger in place; delete those by hand if you want them gone:

```sh
rm -rf ~/.local/share/fireflies-desk ~/.local/state/fireflies-desk ~/.config/fireflies-desk
```

The applet alone can be removed with `omarchy plugin remove contra.fireflies`.

## How it decides something is new

Every poll — 10 minutes by default — runs one `transcripts` query over the
lookback window. Any transcript id that is not in the ledger is new: it gets a
notification and a badge. A meeting whose summary is still processing appears in
the list straight away and is announced a second time, once, when Fireflies
finishes the summary.

Silent meetings, where Fireflies recorded but nobody spoke, are written to the
ledger and never announced. Turn that off in Settings if you want to see them.

The transcript body is only fetched when you download something, so idling costs
one small request per poll no matter how many meetings you have.

## Where files go

Default `~/Documents/Meetings`, flat and date-prefixed:

```
2026-08-21-quarterly-roadmap-review-summary.md
2026-08-21-quarterly-roadmap-review-transcript.md
```

Both carry YAML front matter — title, date, attendees, meeting id, Fireflies URL
— and the summary links to its transcript as a `[[wikilink]]`, so a pair drops
straight into an Obsidian vault. Transcripts fold consecutive lines from one
speaker into paragraphs and carry `[mm:ss]` timecodes.

Change the destination in Settings, send transcripts and summaries to different
folders, or override it per download:

```sh
fireflies-desk download latest --dir ~/Documents/board-pack
```

A download never overwrites a file it does not own: if the name is already taken
by something else, the meeting id is appended instead.

## CLI

```
fireflies-desk status            # daemon, key, unseen count, destination
fireflies-desk poll              # check now
fireflies-desk list              # known meetings, newest first
fireflies-desk download latest   # both files; --transcript / --summary / --dir
fireflies-desk seen --all        # clear the badge
fireflies-desk open [id]         # open the web app
fireflies-desk config --set poll_interval_minutes=5
```

Commands prefer the running daemon over doing the work themselves, so the bar,
the browser tab and your terminal never disagree about what has been downloaded.

## Settings

Web app Settings, `fireflies-desk config`, or `~/.config/fireflies-desk/config.json`:

| Key | Default | |
|---|---|---|
| `download_dir` | `~/Documents/Meetings` | where both files land |
| `transcript_dir` / `summary_dir` | blank | split the two; blank means use `download_dir` |
| `filename_template` | `{date}-{slug}-{kind}` | also `{id}`, `{title}` |
| `poll_interval_minutes` | `10` | |
| `lookback_days` | `30` | how far back a poll looks |
| `auto_download` | `false` | save both files the moment a recording appears |
| `notify` / `notify_actions` | `true` | desktop notification, with buttons |
| `skip_silent` | `true` | ignore meetings where nobody spoke |
| `include_timestamps` | `true` | `[mm:ss]` in transcripts |
| `front_matter` | `true` | YAML header for Obsidian |
| `port` | `8787` | restart the service to move it |
| `key_file` | blank | read the key from an env-style file you already keep |
| `dir_presets` | `[]` | your own one-click destinations: `[{"label": …, "path": …}]` |

![Settings](docs/settings.png)

## The bar applet

Click the chip for the panel, right-click to save the newest unseen recording,
middle-click to check now. It never talks to Fireflies itself: it watches
`~/.local/state/fireflies-desk/state.json`, which the daemon writes, and shells
out to the CLI for every action. Details in [omarchy/README.md](omarchy/README.md).

A Hyprland bind can summon the panel:

```
bindd = SUPER, F, Fireflies, exec, quickshell ipc -p $OMARCHY_PATH/shell call contra.fireflies toggle
```

## Layout

```
manifest.json             Omarchy plugin manifest (repository root)
omarchy/                  the bar applet — Panel.qml, Model.js
bin/fireflies-desk        entry point
fireflies_desk/
  config.py               paths, defaults, API key file
  api.py                  Fireflies GraphQL (list is cheap, detail on demand)
  render.py               normalise + Markdown
  store.py                ledger, applet state, locking
  core.py                 poll / download / mark seen
  notify.py               notify-send with actions
  server.py               loopback web app + JSON API
  cli.py                  commands
  web/                    the web app — no framework, no build
tests/                    30 tests against a mock Fireflies endpoint
```

State lives in `~/.local/share/fireflies-desk/ledger.json` (what has been seen
and downloaded) and `~/.local/state/fireflies-desk/state.json` (what the applet
reads). Delete the ledger and everything in the window looks new again.

## Tests

```sh
python3 tests/test_fireflies_desk.py
```

They stand up a mock Fireflies GraphQL endpoint and a real HTTP server, and
redirect every path into a temp tree, so they never touch your key, your ledger
or your files.

## Security

The web app binds `127.0.0.1` only, refuses requests carrying a foreign `Host`
header, serves nothing outside `fireflies_desk/web/`, and never sends the API
key to the browser. It has no authentication, which is the right call for a
loopback service that anything running as you could reach anyway — but it does
mean: do not port-forward it.

The installer touches only your own files: `~/.local/bin`, `~/.local/share`,
`~/.config`, and a systemd **user** unit. No step asks for elevation. Enabling the applet
edits `~/.config/omarchy/shell.json` through `omarchy plugin enable`, after
copying the file to a timestamped backup beside it.

## License

MIT — see [LICENSE](LICENSE).
