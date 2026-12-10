# Octowall

Octowall is a small GNOME wallpaper rotation engine for Ubuntu/GNOME desktops.

It intentionally does **not** crop, resize, edit, render, or manage images. GNOME remains responsible for how the selected image is fitted to the screen. Octowall only changes the GNOME wallpaper URI.

## What Octowall does

- Scans a local image folder every time it changes the wallpaper.
- Keeps a JSON queue/cache at `~/.cache/octowall/index.json`.
- Shows every available image once before repeating any image.
- Prioritizes newly added images so they are shown next.
- Removes deleted images from the queue automatically.
- Runs as a user-level `systemd` service.
- Provides commands to inspect, reset, purge, and manually bump the queue.

## What Octowall does not do

- It does not modify GNOME Shell.
- It does not install or manage GNOME extensions.
- It does not resize or crop images.
- It does not change GNOME's picture fitting style.
- It does not run as root.

The only GNOME settings changed are:

```text
org.gnome.desktop.background picture-uri
org.gnome.desktop.background picture-uri-dark
```

## Project structure

```text
octowall/
├── octowall.sh
├── README.md
├── src/
│   └── octowall.py
├── tests/
│   └── test_octowall_queue.py
└── .github/
    └── workflows/
        └── tests.yml
```

## Queue behavior

Octowall uses a shuffled queue, not simple random selection.

If the folder has 10 images, Octowall shuffles those 10 images into a queue:

```text
remaining = 10 shuffled images
shown     = empty
```

Each wallpaper change takes the first image from `remaining` and moves it to the top of `shown`:

```text
remaining = images not yet shown in this cycle
shown     = images already shown in this cycle
```

A new cycle only starts when `remaining` is empty.

That means Octowall will not repeat old images while other current folder images have not yet been shown.

## New images

When new images are added to the folder, Octowall detects them on the next run and places them at the front of the queue.

Example:

```text
remaining = old images still waiting
shown     = old images already shown
new file  = new-wallpaper.jpg
```

After repair:

```text
remaining = new-wallpaper.jpg + old images still waiting
shown     = old images already shown
```

So a newly added image is shown quickly instead of disappearing somewhere deep inside the shuffled queue.

When multiple new images are added at the same time, those new images are shuffled among themselves and then placed at the front of the queue.

## Deleted images

The image folder is always the source of truth.

Every time Octowall runs, it scans the real folder again. If images were removed, they are removed from both `remaining` and `shown` in the cache.

This lets the service recover cleanly when files are added or removed while it is running.

## Randomness

Octowall uses Python's `secrets.SystemRandom`, which uses operating-system randomness. This avoids predictable seeded pseudo-random behavior.

Even with stronger randomness, the design still enforces the important rule: every image must be shown once before repeats begin.

## Requirements

- Ubuntu or another GNOME-based desktop.
- Python 3.
- `gsettings`.
- User-level `systemd`.

Check requirements:

```bash
command -v python3
command -v gsettings
systemctl --user --version
```

## Install

From the project root:

```bash
chmod +x octowall.sh
./octowall.sh install --folder "$HOME/Pictures/Wallpapers" --minutes 5
```

This installs:

```text
~/.local/bin/octowall
~/.config/systemd/user/octowall.service
~/.config/octowall/config.json
~/.cache/octowall/index.json
```

The install command always copies the latest `src/octowall.py` into `~/.local/bin/octowall`, so running install again updates the runtime script.

## Install without starting immediately

```bash
./octowall.sh install --folder "$HOME/Pictures/Wallpapers" --minutes 5 --no-start
```

## Install with recursive folder scanning

```bash
./octowall.sh install --folder "$HOME/Pictures/Wallpapers" --minutes 5 --recursive
```

## Reconfigure later

```bash
./octowall.sh install --configure --folder "$HOME/Pictures/Wallpapers" --minutes 10 --no-recursive
```

Or edit the config directly:

```bash
nano ~/.config/octowall/config.json
```

Example config:

```json
{
  "folder": "/home/llewellyn/Pictures/Wallpapers",
  "minutes": 5,
  "recursive": false
}
```

Restart after editing:

```bash
./octowall.sh restart
```

## Management commands

Show service and queue status:

```bash
./octowall.sh status
```

Follow logs:

```bash
./octowall.sh logs
```

Restart service:

```bash
./octowall.sh restart
```

Stop service:

```bash
./octowall.sh stop
```

Start service:

```bash
./octowall.sh start
```

Run one wallpaper change manually:

```bash
./octowall.sh once
```

## Queue commands

Show queue status:

```bash
./octowall.sh queue-status
```

Review the full upcoming queue:

```bash
./octowall.sh queue-review
```

Review only the next 20 images:

```bash
./octowall.sh queue-review 20
```

Reset the queue and start a fresh shuffled cycle:

```bash
./octowall.sh queue-reset
```

Remove only the queue/cache file:

```bash
./octowall.sh queue-purge
```

Bump a specific image to show next:

```bash
./octowall.sh queue-bump my-wallpaper.jpg
```

You can also use an absolute path:

```bash
./octowall.sh queue-bump "$HOME/Pictures/Wallpapers/my-wallpaper.jpg"
```

## Uninstall

Uninstall removes the service and runtime script, but keeps your config and queue/cache files:

```bash
./octowall.sh uninstall
```

Removed:

```text
~/.local/bin/octowall
~/.config/systemd/user/octowall.service
```

Kept:

```text
~/.config/octowall/
~/.cache/octowall/
```

## Purge

Purge removes everything Octowall installed or created:

```bash
./octowall.sh purge
```

Removed:

```text
~/.local/bin/octowall
~/.config/systemd/user/octowall.service
~/.config/octowall/
~/.cache/octowall/
```

Your wallpaper image folder is not deleted.

## Direct Python command

After install, the runtime command is:

```bash
octowall once
octowall daemon
octowall status
octowall queue status
octowall queue review --limit 20
octowall queue reset
octowall queue purge
octowall queue bump my-wallpaper.jpg
```

Backward-compatible aliases are also supported:

```bash
octowall --once
octowall --daemon
```

## Cache format

The cache file is stored at:

```text
~/.cache/octowall/index.json
```

Important fields:

```json
{
  "remaining": [
    "/path/to/images/not-yet-shown.jpg"
  ],
  "shown": [
    "/path/to/images/already-shown.jpg"
  ],
  "last_image": "/path/to/last-wallpaper.jpg",
  "image_count": 100,
  "cycle_number": 3
}
```

Do not edit this file while the service is running. Use the queue commands instead.

## Running tests

The test suite uses only Python's standard library.

```bash
python3 -m unittest discover -s tests -v
```

## GitHub Actions

The workflow in `.github/workflows/tests.yml` runs on pushes and pull requests to `master` and verifies:

- Python syntax.
- Bash syntax for `octowall.sh`.
- Unit tests for queue repair and rotation behavior.

## Notes for GNOME

Octowall does not control the picture fitting mode. GNOME handles that.

To inspect the current GNOME background settings:

```bash
gsettings get org.gnome.desktop.background picture-uri
gsettings get org.gnome.desktop.background picture-uri-dark
gsettings get org.gnome.desktop.background picture-options
```

If your desktop already crops the center and fills the screen when you set a wallpaper manually, Octowall will keep using that GNOME behavior.
