# OctoWall

OctoWall rotates a GNOME desktop wallpaper through a folder of images. It remembers which images you have seen across restarts. An image added today goes to the front on the next rotation, even if hundreds of older images are still waiting.

## Install on Ubuntu

OctoWall is available for **Ubuntu 24.04 LTS (Noble)** and **26.04 LTS (Resolute)** on AMD64. If this is your first OctoLeo package, follow the [OctoLeo APT setup guide](https://get.vastdevelopmentmethod.com/assets/install.html?owner=octoleo) to add the signed repository for your Ubuntu release. If you already use the feed, install directly.

```bash
sudo apt update
sudo apt install octowall
octowall --version
```

APT supplies the command, dependencies, systemd user service, manual, and Bash completion. Only package management needs elevated privileges. Run the following commands in your GNOME session as your normal user.

## Start rotating

Choose an image folder and a rotation interval in minutes. If the folder is new, `configure` creates it. Add images before starting rotation.

```bash
octowall configure --folder "$HOME/Pictures/Wallpapers" --minutes 5
octowall start
```

`start` enables rotation for future graphical logins and starts it now. To try a single change first, use `octowall once`. The default is `~/Pictures/Wallpapers`, every 15 minutes, without scanning subfolders. Add `--recursive` to `configure` to include subfolders. `configure` saves your settings and leaves starting the service to you.

| Task | Command |
| --- | --- |
| Show the service state and queue summary | `octowall status` |
| Print the resolved configuration | `octowall config` |
| Show the next ten images | `octowall queue review --limit 10` |
| Put a specific image next | `octowall queue bump "Sunset.jpg"` |
| Change wallpaper immediately | `octowall once` |
| Apply changes immediately to a running service | `octowall restart` |
| Follow service messages | `octowall logs` |
| Stop rotation and disable it at login | `octowall stop` |

Use `man octowall` for the full reference or `octowall --help` for a command list. In Bash with `bash-completion` enabled, press Tab to complete commands, options, and paths.

## Use a configuration file

A configuration is a JSON object. These are the defaults.

```json
{
  "folder": "~/Pictures/Wallpapers",
  "minutes": 15,
  "recursive": false
}
```

To use a different file, pass its path before or after the command. The following creates a work profile, previews its queue, and makes it the one used by the service.

```bash
profile="$HOME/.config/octowall/work.json"
octowall --config "$profile" configure --folder "$HOME/Pictures/Work" --minutes 10 --recursive
octowall queue review --limit 5 --config "$profile"
octowall --config "$profile" start
```

To rotate directly in a terminal with one command, use `octowall --config "$profile"`. It runs in the foreground until you press Ctrl+C. For a one-time change, use `octowall --config "$profile" once`.

Each configuration path gets its own queue. `start` remembers the chosen configuration, so subsequent commands and graphical logins use it. To switch back, run `octowall --config "${XDG_CONFIG_HOME:-$HOME/.config}/octowall/config.json" start` after creating that configuration with `configure` if needed. A relative folder in JSON is relative to that file's directory. A relative `--folder` argument is relative to the directory where you run the command.

## Rotation rules

- The first rotation shuffles all supported images. Each following rotation rescans the folder and takes the next image from the saved queue. OctoWall records it as shown after the GNOME settings are applied.
- New images come before everything already waiting. If several arrive between rotations, they are shuffled among themselves. Deleted images drop out of the queue and history.
- After every available image has been shown, OctoWall reshuffles. With two or more images, the last picture of one cycle will not be the first of the next. A manual `queue bump` or `queue reset` can deliberately bring an image back sooner.
- Supported extensions are JPG, JPEG, PNG, WebP, BMP, TIF, and TIFF, regardless of case. OctoWall changes GNOME's light and dark background URIs. GNOME controls cropping, zoom, and fitting. The original images are never modified.

## Migrate from octowall.sh

The older installer put an executable in `~/.local/bin` and a service file in `~/.config/systemd/user`. They take precedence over the packaged versions on many desktops. If you installed that way, **run this once as your desktop user** from your old checkout or a current checkout containing [octowall.sh](octowall.sh).

```bash
./octowall.sh uninstall
hash -r
```

Then install the APT package as above. Check that `command -v octowall` prints `/usr/bin/octowall` and run `octowall start` if you want rotation enabled. The legacy uninstall keeps your settings and saved queue under `~/.config/octowall` and `~/.cache/octowall`. Skip the old installer's `purge` command if you want to keep your place in the rotation.

## Upgrade or remove

```bash
sudo apt update
sudo apt install --only-upgrade octowall
```

If rotation was running during an upgrade, run `octowall restart` to use the updated code immediately.

To remove OctoWall, stop it in your desktop session before removing the package.

```bash
octowall stop
sudo apt remove octowall
```

APT leaves your personal settings, saved rotation history, and image collection intact. Even `sudo apt purge octowall` leaves files in your home directory alone. To forget a single profile's history while the app is installed, use `octowall queue purge` with that profile selected.

## Build from source

The runtime uses Python 3, GNOME's `gsettings` command and desktop schemas. Running at login also requires a systemd user manager. Distribution packagers can stage the executable, user unit, manual, and completion with the same install target.

```bash
make install PREFIX=/usr DESTDIR="$PWD/stage"
python3 -m unittest discover -s tests -v
```

`SYSTEMD_USER_DIR` overrides the default `$(PREFIX)/lib/systemd/user` unit directory when packaging for a different layout. Ubuntu is the initial package target. On a new application version merged to `master`, [GitHub Actions](.github/workflows/tests.yml) builds and tests both Ubuntu packages, publishes them to the signed APT feed, and checks installation from each suite before creating the GitHub release. The [OctoLeo package registry](https://get.vastdevelopmentmethod.com/octoleo/-/packages) lists published builds.
