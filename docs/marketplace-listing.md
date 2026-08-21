# Marketplace listing

**Submitted 21 August 2026 —
[marketplace issue #1201](https://github.com/HANCORE-linux/omarchy-plugin-marketplace/issues/1201).**
Filed before the Monday 24 August 09:00 CEST cutoff, so it is also entered in
the marketplace's first plugin competition.

Status: `validated` — structure and Quattro compatibility passed. Awaiting a
maintainer's `approved-and-verified`, which is what publishes the listing.

## What the marketplace requires, and where it is

| Requirement | Status |
|---|---|
| Public GitHub repository, root URL | `https://github.com/matt-shearing/fireflies-desk` |
| `manifest.json` in the repository root | ✅ `manifest.json` |
| Root README with installation **and removal** instructions | ✅ `README.md` — *Install* and *Remove* |
| Root license file | ✅ `LICENSE` (MIT) |
| External dependencies documented | ✅ `README.md` — *Requirements* |
| Globally unique id outside `omarchy.*` | `contra.fireflies` |
| Optional root preview image | ✅ `preview.png` (1560×770) |

Plugin ids are **permanent** marketplace identifiers and cannot be reused once
retired. The marketplace suggests reverse-DNS ids such as
`io.github.yourname.plugin-name`; `contra.fireflies` matches the other plugins
on this machine instead. Changing it later means changing the manifest, the
installed folder name, the IPC target and the docs — so decide before you
submit, not after.

## What the security baseline reported

`review-required` with **no findings** — nothing to fix. It lists capabilities a
maintainer accepts by hand:

| Capability | Why |
|---|---|
| `remote-build` | the `git clone` in the install instructions |
| `installer` | `install.sh` / `uninstall.sh` |
| `service-management` | `systemctl --user` against this project's own unit |

Two more, `package-manager` and `privilege`, were reported on the first commit
and are now gone. Neither came from code: the baseline reads prose, and the
README said "No pip install" and "It never uses sudo" — sentences promising the
opposite of the capability they registered. Reworded in `312c236`. Worth
remembering when writing a README for this marketplace.

## Listing metadata

- **Category:** `Productivity`
- **Tags:** `ai`, `bar`, `quickshell`

## Submit it

```sh
cat > /tmp/omarchy-plugin-submission.md <<'EOF'
### Repository URL

https://github.com/matt-shearing/fireflies-desk

### Category

Productivity

### Tags

ai, bar, quickshell

### Suggest a missing tag

_No response_

### Maintainer notes

The bar widget is the front end for a local user service in the same
repository. The applet renders state the service writes and shells out to its
CLI; it makes no network calls of its own. Installation is a single
`install.sh` that touches only the user's own files and asks for no elevation.

### Submission checklist

- [x] The repository is public and contains installation and removal instructions.
- [x] I have documented the plugin license and any external dependencies.
- [x] I confirm that I own or have permission to submit this plugin and its preview assets.
- [x] The plugin does not overwrite user configuration without explicit consent.
- [x] I understand that approval is for listing and is not a security review.
EOF

gh issue create \
  --repo HANCORE-linux/omarchy-plugin-marketplace \
  --title "[Plugin]: Fireflies" \
  --body-file /tmp/omarchy-plugin-submission.md
```

Read every checklist line before sending: they are your statements, not mine.
The fourth one is worth a thought — `install.sh` enables the widget by editing
`~/.config/omarchy/shell.json` through `omarchy plugin enable`, after copying
that file to a timestamped backup beside it, and only when you run the
installer.

After the issue opens, a bot posts validation and Automated Security Baseline
results on it, and a maintainer applies `approved-and-verified` to publish. If
validation complains, fix the repository or the issue and edit the issue to
re-run it — do not open a second one.

## Updating the listing later

Use the [Plugin verification form](https://github.com/HANCORE-linux/omarchy-plugin-marketplace/issues/new?template=verify-plugin.yml),
choose *Verify and publish a newer upstream commit*, and give the plugin id, the
repository URL, and the full 40-character SHA of the new `HEAD`.
