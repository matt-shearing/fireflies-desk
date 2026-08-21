# Fireflies (Omarchy bar plugin)

New meeting recordings on the bar. The chip turns accent-coloured and switches
to a REC glyph when Fireflies has something you have not looked at.

- **Click** — open the panel: recent meetings, one click each to save the
  Markdown transcript and summary, plus Check now / Open web app / Mark all seen
- **Right-click** — save the newest unseen recording immediately
- **Middle-click** — check Fireflies now

The plugin never talks to Fireflies itself. It watches
`~/.local/state/fireflies-desk/state.json`, which the `fireflies-desk` daemon
writes, and shells out to the `fireflies-desk` CLI for every action — so the
bar, the notifications, and the web app can never disagree about what has been
downloaded.

## Install

The repository root `install.sh` does this for you, along with the daemon the
applet reads from. Either of these works:

```sh
omarchy plugin add https://github.com/matt-shearing/fireflies-desk.git --enable --yes
~/.config/omarchy/plugins/contra.fireflies/install.sh
```

```sh
git clone https://github.com/matt-shearing/fireflies-desk.git
cd fireflies-desk && ./install.sh
```

The applet on its own shows nothing: it renders what the `fireflies-desk`
service writes, so the service has to be installed too.

Do not symlink the folder — Omarchy rejects plugins containing symlinks.

## Settings

Setup → Plugins → Fireflies:

| Setting | Default | What it does |
|---|---|---|
| Meetings listed in the panel | 8 | How many rows the panel shows |
| Hide the icon when there is nothing new | off | Makes the chip appear only when a recording is waiting |

Everything else — where downloads go, how often to check, notifications — lives
in the web app, because the daemon owns it.

## Remove

```sh
omarchy plugin remove contra.fireflies
```

## Open it from a keybinding

The panel registers an IPC target, so a Hyprland bind can summon it:

```
bindd = SUPER, F, Fireflies, exec, quickshell ipc -p $OMARCHY_PATH/shell call contra.fireflies toggle
```
