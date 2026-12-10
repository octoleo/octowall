#!/usr/bin/env python3
"""
octowall - simple GNOME wallpaper slideshow engine.

Behavior:
  - Scans the configured image folder every time it changes wallpaper.
  - Keeps a small JSON cache/index.
  - Uses a secure shuffled queue so every image is shown once before repeats.
  - Prioritizes newly added images so they show next.
  - Recovers automatically when images are added or removed.
  - Lets GNOME handle cropping, fitting, zooming, and display behavior.

This script only changes these GNOME settings:
  org.gnome.desktop.background picture-uri
  org.gnome.desktop.background picture-uri-dark
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Any


APP_NAME = "octowall"
VERSION = "3.0.0"
SCHEMA_VERSION = 2

SUPPORTED_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
}

DEFAULT_CONFIG = {
    "folder": "~/Pictures/Wallpapers",
    "minutes": 15,
    "recursive": False,
}


def xdg_home(variable: str, fallback: str) -> Path:
    directory = Path(os.environ.get(variable, ""))
    return directory if directory.is_absolute() else Path.home() / fallback


DEFAULT_CONFIG_FILE = xdg_home("XDG_CONFIG_HOME", ".config") / APP_NAME / "config.json"
ACTIVE_CONFIG = DEFAULT_CONFIG_FILE.with_name("active-config")
CACHE_DIR = xdg_home("XDG_CACHE_HOME", ".cache") / APP_NAME
RANDOM = secrets.SystemRandom()


@dataclass(frozen=True)
class Profile:
    config: Path
    cache: Path

    @classmethod
    def select(cls, requested: str | None) -> Profile:
        selected = requested or os.environ.get("OCTOWALL_CONFIG_FILE")
        if not selected:
            try:
                selected = ACTIVE_CONFIG.read_text(encoding="utf-8").removesuffix("\n")
            except FileNotFoundError:
                selected = str(DEFAULT_CONFIG_FILE)
            if not Path(selected).is_absolute():
                raise ValueError(f"Invalid configuration path in {ACTIVE_CONFIG}")
        config = Path(selected).expanduser().resolve()
        cache_override = os.environ.get("OCTOWALL_CACHE_FILE")
        if cache_override:
            cache = Path(cache_override).expanduser().resolve()
        elif config == DEFAULT_CONFIG_FILE.resolve():
            cache = CACHE_DIR / "index.json"
        else:
            digest = hashlib.sha256(os.fsencode(config)).hexdigest()
            cache = CACHE_DIR / "profiles" / f"{digest}.json"
        if config == cache.resolve() or ACTIVE_CONFIG.resolve() in (config, cache.resolve()):
            raise ValueError("The configuration, queue cache and active-config file must be distinct")
        return cls(config, cache)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    """A missing or invalid queue can be rebuilt from the folder."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError):
        return default.copy()
    return data if isinstance(data, dict) else default.copy()


def write_text(path: Path, value: str) -> None:
    """Create a private temporary file beside its destination and replace atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, filename = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(filename)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as out:
            out.write(value)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def save_json(path: Path, data: dict[str, Any]) -> None:
    write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


@contextmanager
def queue_lock(cache: Path):
    # Keep the lock inode stable across atomic replacements and queue purges.
    cache.parent.mkdir(parents=True, exist_ok=True)
    with cache.with_name(cache.name + ".lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def load_config(path: Path, create: bool = False) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if not create and path != DEFAULT_CONFIG_FILE.resolve():
            raise ValueError(f"No configuration at {path}. Create it with 'octowall --config FILE configure'.") from None
        value = DEFAULT_CONFIG.copy()
        if not create:
            save_json(path, value)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid configuration in {path}: {error}") from error

    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    options = DEFAULT_CONFIG | value
    if not isinstance(options["folder"], str) or not options["folder"].strip():
        raise ValueError(f"{path}: folder must be a non-empty string")
    if type(options["minutes"]) is not int or options["minutes"] < 1:
        raise ValueError(f"{path}: minutes must be a positive integer")
    if not isinstance(options["recursive"], bool):
        raise ValueError(f"{path}: recursive must be true or false")
    folder = Path(os.path.expandvars(options["folder"])).expanduser()
    options["folder"] = str((path.parent / folder).resolve())
    return options


def configure(profile: Profile, args: argparse.Namespace) -> int:
    config = load_config(profile.config, create=True)
    if args.folder is not None:
        if not args.folder.strip():
            raise ValueError("folder must be a non-empty path")
        config["folder"] = str(Path(args.folder).expanduser().resolve())
    if args.minutes is not None:
        config["minutes"] = args.minutes
    if args.recursive is not None:
        config["recursive"] = args.recursive
    Path(config["folder"]).mkdir(parents=True, exist_ok=True)
    save_json(profile.config, config)
    print(f"Configuration saved to {profile.config}")
    return 0


def find_images(folder: str, recursive: bool) -> list[str]:
    """
    Scan the folder as it is right now.

    The live folder is the source of truth. The cache is never trusted as the
    complete image list because files may have been added or removed.
    """

    root = Path(folder).expanduser()

    if not root.is_dir():
        return []

    paths = root.rglob("*") if recursive else root.iterdir()
    images: set[str] = set()

    for path in paths:
        if not path.is_file():
            continue

        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        images.add(str(path.resolve()))

    return sorted(images, key=str.casefold)


def unique_existing_list(paths: Any, current_images: set[str]) -> list[str]:
    """
    Return a clean list of unique paths that still exist in the current folder.

    This removes deleted images, duplicate cache entries, and invalid cache
    values while preserving queue order.
    """

    if not isinstance(paths, list):
        return []

    clean: list[str] = []
    seen: set[str] = set()

    for path in paths:
        if not isinstance(path, str):
            continue

        if path not in current_images:
            continue

        if path in seen:
            continue

        clean.append(path)
        seen.add(path)

    return clean


def shuffled(paths: list[str]) -> list[str]:
    """Return a securely shuffled copy of the supplied list."""

    shuffled_paths = paths[:]
    RANDOM.shuffle(shuffled_paths)
    return shuffled_paths


def avoid_immediate_repeat(remaining: list[str], last_image: Any) -> list[str]:
    """
    Avoid showing the same image at the boundary between two cycles.

    The full-cycle rule is still respected. This only changes the first item in
    a freshly shuffled cycle when there is more than one image available.
    """

    if not isinstance(last_image, str):
        return remaining

    if len(remaining) < 2:
        return remaining

    if remaining[0] != last_image:
        return remaining

    remaining.append(remaining.pop(0))
    return remaining


def start_new_cycle(cache: dict[str, Any], current_images: list[str]) -> dict[str, Any]:
    """Start a new shuffled cycle from the current folder image list."""

    remaining = shuffled(current_images)
    remaining = avoid_immediate_repeat(remaining, cache.get("last_image"))

    try:
        cycle_number = int(cache.get("cycle_number", 0)) + 1
    except (TypeError, ValueError):
        cycle_number = 1

    cache["remaining"] = remaining
    cache["shown"] = []
    cache["cycle_number"] = cycle_number
    cache["cycle_started_at"] = now()

    return cache


def repair_cache(cache: dict[str, Any], current_images: list[str]) -> dict[str, Any]:
    """
    Repair the queue based on the current folder state.

    Rules:
      1. The folder scan is authoritative.
      2. Deleted images are removed from both remaining and shown.
      3. Newly added images are shuffled and placed at the front of remaining.
      4. Already-shown images stay out of remaining until all images have shown.
      5. A new cycle only starts when remaining is empty.
    """

    current_set = set(current_images)

    if not current_images:
        cache["schema_version"] = SCHEMA_VERSION
        cache["remaining"] = []
        cache["shown"] = []
        cache["image_count"] = 0
        cache["folder_snapshot"] = []
        cache["last_error"] = "No supported images found"
        cache["updated_at"] = now()
        return cache

    remaining = unique_existing_list(cache.get("remaining", []), current_set)
    shown = unique_existing_list(cache.get("shown", []), current_set)

    shown_set = set(shown)
    remaining = [path for path in remaining if path not in shown_set]
    if not remaining and not shown:
        cache = start_new_cycle(cache, current_images)
        remaining = cache["remaining"]

    known = set(remaining) | shown_set
    new_images = [path for path in current_images if path not in known]

    if new_images:
        # Newly added images should not wait days behind the existing queue.
        # They become the next images to show, while still shuffled among
        # themselves when more than one new file appears at once.
        remaining = shuffled(new_images) + remaining
        cache["new_images_added_at"] = now()
        cache["new_images_added_count"] = len(new_images)

    if not remaining:
        cache = start_new_cycle(cache, current_images)
    else:
        cache["remaining"] = remaining
        cache["shown"] = shown

    cache["schema_version"] = SCHEMA_VERSION
    cache["image_count"] = len(current_images)
    cache["folder_snapshot"] = current_images
    cache["updated_at"] = now()

    return cache


def get_next_image(cache: dict[str, Any]) -> str | None:
    """Return the next image from the repaired queue without mutating it."""

    remaining = cache.get("remaining", [])

    if not isinstance(remaining, list) or not remaining:
        return None

    next_image = remaining[0]
    return next_image if isinstance(next_image, str) else None


def mark_image_shown(cache: dict[str, Any], image: str) -> dict[str, Any]:
    """Move an image from remaining to the top of shown after it was applied."""

    remaining = unique_existing_list(cache.get("remaining", []), set(cache.get("folder_snapshot", [])))
    shown = unique_existing_list(cache.get("shown", []), set(cache.get("folder_snapshot", [])))

    remaining = [path for path in remaining if path != image]
    shown = [path for path in shown if path != image]
    shown.insert(0, image)

    cache["remaining"] = remaining
    cache["shown"] = shown
    cache["last_image"] = image
    cache["last_changed_at"] = now()
    cache["last_error"] = ""

    return cache


def bump_image(cache: dict[str, Any], current_images: list[str], image_query: str) -> tuple[dict[str, Any], str]:
    """
    Move a matching image to the front of the queue.

    The image_query may be an absolute path, a relative path, or a filename.
    A ValueError is raised when no unique match can be found.
    """

    cache = repair_cache(cache, current_images)
    query_path = Path(image_query).expanduser()
    query_text = str(query_path)

    matches: list[str] = []

    for image in current_images:
        image_path = Path(image)

        if image == query_text:
            matches.append(image)
            continue

        if image_path.name == image_query:
            matches.append(image)
            continue

        try:
            if image_path.samefile(query_path):
                matches.append(image)
                continue
        except OSError:
            pass

    matches = sorted(set(matches), key=str.casefold)

    if not matches:
        raise ValueError(f"No image matched: {image_query}")

    if len(matches) > 1:
        raise ValueError("Image query matched more than one file: " + ", ".join(matches))

    selected = matches[0]
    remaining = [path for path in cache.get("remaining", []) if path != selected]
    shown = [path for path in cache.get("shown", []) if path != selected]

    remaining.insert(0, selected)

    cache["remaining"] = remaining
    cache["shown"] = shown
    cache["last_queue_change"] = "bump"
    cache["last_queue_change_at"] = now()

    return cache, selected


def reset_queue(cache: dict[str, Any], current_images: list[str]) -> dict[str, Any]:
    """Clear shown history and start a fresh shuffled cycle."""

    cache["last_queue_change"] = "reset"
    cache["last_queue_change_at"] = now()

    if not current_images:
        cache["remaining"] = []
        cache["shown"] = []
        cache["image_count"] = 0
        cache["folder_snapshot"] = []
        return cache

    return start_new_cycle(cache, current_images)


def gsettings_string(value: str) -> str:
    """Format a string value safely for gsettings."""

    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def set_wallpaper(image: str) -> None:
    """
    Set the GNOME wallpaper.

    GNOME remains responsible for how the image is fitted to the screen.
    """

    uri = Path(image).resolve().as_uri()
    value = gsettings_string(uri)

    schema = "org.gnome.desktop.background"
    for key in ("picture-uri", "picture-uri-dark"):
        subprocess.run(["gsettings", "set", schema, key, value], check=True)
        # Some backends warn about failed writes but return success.
        actual = subprocess.check_output(["gsettings", "get", schema, key], text=True)
        if actual.strip() != value:
            raise OSError(f"GNOME did not retain {key}. Run OctoWall in your desktop session.")


def load_runtime_state(profile: Profile) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Load config, cache, and current folder image list."""

    config = load_config(profile.config)
    cache = load_json(profile.cache, {})
    current_images = find_images(config["folder"], config["recursive"])

    cache["folder"] = config["folder"]
    cache["minutes"] = config["minutes"]
    cache["recursive"] = config["recursive"]

    return config, cache, current_images


def rotate_once(profile: Profile) -> int:
    """Scan the folder, repair the cache, and rotate once."""

    config, cache, current_images = load_runtime_state(profile)
    cache = repair_cache(cache, current_images)
    next_image = get_next_image(cache)

    if next_image is None:
        save_json(profile.cache, cache)
        print(f"No supported images found in: {config['folder']}", file=sys.stderr)
        return 1

    try:
        set_wallpaper(next_image)
    except (OSError, subprocess.CalledProcessError) as error:
        cache["last_error"] = str(error)
        cache["last_error_at"] = now()
        save_json(profile.cache, cache)
        raise

    cache = mark_image_shown(cache, next_image)
    save_json(profile.cache, cache)

    print(f"Wallpaper changed to: {next_image}")

    return 0


def run_forever(profile: Profile) -> int:
    """Rotate immediately and stop promptly when the session ends."""
    stop = Event()

    def request_stop(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    while not stop.is_set():
        config = load_config(profile.config)
        try:
            with queue_lock(profile.cache):
                rotate_once(profile)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f"octowall error: {error}", file=sys.stderr)
        stop.wait(config["minutes"] * 60)
    return 0


def print_queue_status(profile: Profile) -> int:
    """Print a compact queue status report."""

    config, cache, current_images = load_runtime_state(profile)
    cache = repair_cache(cache, current_images)
    save_json(profile.cache, cache)

    next_image = get_next_image(cache)

    print(f"Folder:    {config['folder']}")
    print(f"Minutes:   {config['minutes']}")
    print(f"Recursive: {str(config['recursive']).lower()}")
    print(f"Images:    {len(current_images)}")
    print(f"Remaining: {len(cache.get('remaining', []))}")
    print(f"Shown:     {len(cache.get('shown', []))}")
    print(f"Cycle:     {cache.get('cycle_number', 0)}")
    print(f"Next:      {next_image or '-'}")
    print(f"Last:      {cache.get('last_image', '-') or '-'}")

    last_error = cache.get("last_error")
    if last_error:
        print(f"Error:     {last_error}")

    return 0


def print_queue_review(profile: Profile, limit: int | None = None) -> int:
    """Print the upcoming queue order."""

    _, cache, current_images = load_runtime_state(profile)
    cache = repair_cache(cache, current_images)
    save_json(profile.cache, cache)

    remaining = cache.get("remaining", [])

    if not isinstance(remaining, list) or not remaining:
        print("No queued images.")
        return 0

    visible = remaining if limit is None else remaining[:limit]

    for index, image in enumerate(visible, start=1):
        print(f"{index:03d} {image}")

    if limit is not None and len(remaining) > limit:
        print(f"... {len(remaining) - limit} more")

    return 0


def command_queue_reset(profile: Profile) -> int:
    """Reset the current queue."""

    _, cache, current_images = load_runtime_state(profile)
    cache = reset_queue(cache, current_images)
    cache = repair_cache(cache, current_images)
    save_json(profile.cache, cache)
    print("Queue reset.")
    return 0


def command_queue_purge(profile: Profile) -> int:
    """Remove the cache/index file."""

    try:
        profile.cache.unlink()
        print(f"Queue cache removed: {profile.cache}")
    except FileNotFoundError:
        print(f"Queue cache already absent: {profile.cache}")

    return 0


def command_queue_bump(profile: Profile, image_query: str) -> int:
    """Move an image to the front of the queue."""

    _, cache, current_images = load_runtime_state(profile)

    try:
        cache, selected = bump_image(cache, current_images, image_query)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1

    save_json(profile.cache, cache)
    print(f"Bumped to next: {selected}")

    return 0


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def build_parser() -> argparse.ArgumentParser:
    profile_option = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    profile_option.add_argument("--config", metavar="FILE", default=argparse.SUPPRESS,
                                help="use this JSON configuration file")
    parser = argparse.ArgumentParser(
        prog=APP_NAME, parents=[profile_option], allow_abbrev=False,
        description="Rotate wallpapers in your GNOME desktop session.",
        epilog="With --config FILE alone, rotate in the foreground. See man octowall for examples.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    # Keep the two options supported by the original installed executable.
    aliases = parser.add_mutually_exclusive_group()
    for name in ("once", "daemon"):
        aliases.add_argument(f"--{name}", dest="alias", action="store_const", const=name,
                             help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command")

    def add(group, name: str, help_text: str):
        return group.add_parser(name, help=help_text, description=help_text,
                                parents=[profile_option], allow_abbrev=False)

    for name, help_text in (
        ("once", "apply the next wallpaper and exit"),
        ("daemon", "rotate in the foreground until stopped"),
        ("config", "print the resolved configuration"),
        ("start", "enable and start desktop rotation for this profile"),
        ("stop", "stop and disable desktop rotation"),
        ("restart", "restart desktop rotation using this profile"),
        ("logs", "follow the user service journal"),
        ("status", "show the user service and queue status"),
    ):
        add(commands, name, help_text)

    setup = add(commands, "configure", "create or update your configuration")
    setup.add_argument("--folder", metavar="DIR", help="wallpaper directory")
    setup.add_argument("--minutes", type=positive_int, metavar="N", help="minutes between changes")
    setup.add_argument("--recursive", action=argparse.BooleanOptionalAction, default=None,
                       help="include images in subdirectories")
    queue = add(commands, "queue", "inspect and manage the wallpaper queue")
    ops = queue.add_subparsers(dest="queue_command", required=True)
    for name, help_text in (
        ("status", "show queue counts and the next and last wallpaper"),
        ("reset", "begin a new shuffled cycle"),
        ("purge", "remove the queue cache for this profile"),
    ):
        add(ops, name, help_text)
    review = add(ops, "review", "list the upcoming images")
    review.add_argument("--limit", type=positive_int, metavar="N", help="show at most N images")
    bump = add(ops, "bump", "move an image to the front of the queue")
    bump.add_argument("image", metavar="IMAGE", help="path or unique filename")
    return parser


SERVICE = "octowall.service"


def select_service_profile(profile: Profile, enable: bool) -> int:
    load_config(profile.config)
    if enable:
        subprocess.run(["systemctl", "--user", "enable", SERVICE], check=True)
    write_text(ACTIVE_CONFIG, str(profile.config) + "\n")
    # A previously active service must also switch to the newly selected profile.
    subprocess.run(["systemctl", "--user", "restart", SERVICE], check=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    requested = getattr(args, "config", None)
    command = args.command or args.alias or ("daemon" if requested else None)
    if args.command and args.alias:
        parser.error("use a single command")
    if not command:
        parser.print_help()
        return 0
    try:
        if command == "stop":
            return subprocess.run(["systemctl", "--user", "disable", "--now", SERVICE]).returncode
        if command == "logs":
            return subprocess.run(["journalctl", "--user", "-u", SERVICE, "-f"]).returncode
        profile = Profile.select(requested)
        if command == "configure":
            return configure(profile, args)
        if command == "config":
            print(json.dumps(load_config(profile.config), indent=2, sort_keys=True))
            return 0
        if command in ("start", "restart"):
            return select_service_profile(profile, enable=command == "start")
        if command == "daemon":
            return run_forever(profile)
        if command == "status":
            # Queue information remains available outside a systemd user session.
            result = subprocess.run(["systemctl", "--user", "is-active", SERVICE],
                                    capture_output=True, text=True)
            print(f"Service:   {result.stdout.strip() or 'unavailable'}")
        with queue_lock(profile.cache):
            if command == "once":
                return rotate_once(profile)
            if command == "status" or args.queue_command == "status":
                return print_queue_status(profile)
            if args.queue_command == "review":
                return print_queue_review(profile, args.limit)
            if args.queue_command == "reset":
                return command_queue_reset(profile)
            if args.queue_command == "purge":
                return command_queue_purge(profile)
            return command_queue_bump(profile, args.image)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"{APP_NAME}: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
