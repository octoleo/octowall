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
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any


APP_NAME = "octowall"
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

CONFIG_FILE = Path(
    os.environ.get("OCTOWALL_CONFIG_FILE", "~/.config/octowall/config.json")
).expanduser()
CACHE_FILE = Path(
    os.environ.get("OCTOWALL_CACHE_FILE", "~/.cache/octowall/index.json")
).expanduser()

RANDOM = secrets.SystemRandom()
SHUTDOWN_REQUESTED = False


def now() -> str:
    """Return a local timestamp."""

    return datetime.now().isoformat(timespec="seconds")


def load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    """Load JSON from disk, returning default when missing or invalid."""

    if not path.is_file():
        return default.copy()

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if isinstance(data, dict):
            return data

    except Exception:
        pass

    return default.copy()


def save_json(path: Path, data: dict[str, Any]) -> None:
    """Save JSON atomically."""

    path.parent.mkdir(parents=True, exist_ok=True)

    temp_file = path.with_name(f".{path.name}.tmp")

    with temp_file.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, sort_keys=True)
        file.write("\n")

    temp_file.replace(path)


def expand_path(path: str) -> str:
    """Expand environment variables and the user's home path."""

    return str(Path(os.path.expandvars(path)).expanduser())


def load_config(config_file: Path = CONFIG_FILE) -> dict[str, Any]:
    """Load config, creating a default one if it does not exist."""

    if not config_file.is_file():
        save_json(config_file, DEFAULT_CONFIG)

    config = load_json(config_file, DEFAULT_CONFIG)

    folder = str(config.get("folder", DEFAULT_CONFIG["folder"]))
    folder = expand_path(folder)

    try:
        minutes = int(config.get("minutes", DEFAULT_CONFIG["minutes"]))
    except (TypeError, ValueError):
        minutes = int(DEFAULT_CONFIG["minutes"])

    if minutes < 1:
        minutes = int(DEFAULT_CONFIG["minutes"])

    recursive = bool(config.get("recursive", DEFAULT_CONFIG["recursive"]))

    return {
        "folder": folder,
        "minutes": minutes,
        "recursive": recursive,
    }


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
    images: list[str] = []

    for path in paths:
        if not path.is_file():
            continue

        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        images.append(str(path.resolve()))

    images.sort(key=str.casefold)

    return images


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

    known = set(remaining) | set(shown)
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

    subprocess.run(
        [
            "gsettings",
            "set",
            "org.gnome.desktop.background",
            "picture-uri",
            value,
        ],
        check=True,
    )

    subprocess.run(
        [
            "gsettings",
            "set",
            "org.gnome.desktop.background",
            "picture-uri-dark",
            value,
        ],
        check=True,
    )


def load_runtime_state() -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Load config, cache, and current folder image list."""

    config = load_config()
    cache = load_json(CACHE_FILE, {})
    current_images = find_images(config["folder"], config["recursive"])

    cache["folder"] = config["folder"]
    cache["minutes"] = config["minutes"]
    cache["recursive"] = config["recursive"]

    return config, cache, current_images


def rotate_once() -> int:
    """Scan the folder, repair the cache, and rotate once."""

    config, cache, current_images = load_runtime_state()
    cache = repair_cache(cache, current_images)
    next_image = get_next_image(cache)

    if next_image is None:
        save_json(CACHE_FILE, cache)
        print(f"No supported images found in: {config['folder']}", file=sys.stderr)
        return 1

    try:
        set_wallpaper(next_image)
    except Exception as error:
        cache["last_error"] = str(error)
        cache["last_error_at"] = now()
        save_json(CACHE_FILE, cache)
        raise

    cache = mark_image_shown(cache, next_image)
    save_json(CACHE_FILE, cache)

    print(f"Wallpaper changed to: {next_image}")

    return 0


def handle_signal(signum: int, _frame: Any) -> None:
    """Request a clean daemon shutdown."""

    global SHUTDOWN_REQUESTED
    SHUTDOWN_REQUESTED = True
    print(f"octowall received signal {signum}; stopping", file=sys.stderr)


def run_forever() -> int:
    """Run continuously using the configured interval."""

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    while not SHUTDOWN_REQUESTED:
        config = load_config()

        try:
            rotate_once()
        except Exception as error:
            cache = load_json(CACHE_FILE, {})
            cache["last_error"] = str(error)
            cache["last_error_at"] = now()
            save_json(CACHE_FILE, cache)
            print(f"octowall error: {error}", file=sys.stderr)

        interval = int(config["minutes"]) * 60
        slept = 0

        while slept < interval and not SHUTDOWN_REQUESTED:
            step = min(5, interval - slept)
            time.sleep(step)
            slept += step

    return 0


def print_queue_status() -> int:
    """Print a compact queue status report."""

    config, cache, current_images = load_runtime_state()
    cache = repair_cache(cache, current_images)
    save_json(CACHE_FILE, cache)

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


def print_queue_review(limit: int | None = None) -> int:
    """Print the upcoming queue order."""

    _, cache, current_images = load_runtime_state()
    cache = repair_cache(cache, current_images)
    save_json(CACHE_FILE, cache)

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


def command_queue_reset() -> int:
    """Reset the current queue."""

    _, cache, current_images = load_runtime_state()
    cache = reset_queue(cache, current_images)
    cache = repair_cache(cache, current_images)
    save_json(CACHE_FILE, cache)
    print("Queue reset.")
    return 0


def command_queue_purge() -> int:
    """Remove the cache/index file."""

    try:
        CACHE_FILE.unlink()
        print(f"Queue cache removed: {CACHE_FILE}")
    except FileNotFoundError:
        print(f"Queue cache already absent: {CACHE_FILE}")

    return 0


def command_queue_bump(image_query: str) -> int:
    """Move an image to the front of the queue."""

    _, cache, current_images = load_runtime_state()

    try:
        cache, selected = bump_image(cache, current_images, image_query)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1

    save_json(CACHE_FILE, cache)
    print(f"Bumped to next: {selected}")

    return 0


def print_config() -> int:
    """Print the resolved config."""

    config = load_config()
    print(json.dumps(config, indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""

    parser = argparse.ArgumentParser(
        prog=APP_NAME,
        description="Simple GNOME wallpaper slideshow engine.",
    )

    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("once", help="rotate once and exit")
    subparsers.add_parser("daemon", help="run continuously")
    subparsers.add_parser("config", help="print resolved config")
    subparsers.add_parser("status", help="show queue status")

    queue_parser = subparsers.add_parser("queue", help="manage the queue")
    queue_subparsers = queue_parser.add_subparsers(dest="queue_command")
    queue_subparsers.add_parser("status", help="show queue status")

    review_parser = queue_subparsers.add_parser("review", help="show upcoming queue items")
    review_parser.add_argument("--limit", type=int, default=None, help="limit number of queue items shown")

    queue_subparsers.add_parser("reset", help="start a fresh shuffled queue")
    queue_subparsers.add_parser("purge", help="remove the queue cache file")

    bump_parser = queue_subparsers.add_parser("bump", help="move an image to the front of the queue")
    bump_parser.add_argument("image", help="absolute path or filename to bump")

    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command."""

    argv = list(sys.argv[1:] if argv is None else argv)

    # Backward-compatible aliases from the earlier version.
    if argv and argv[0] == "--once":
        argv[0] = "once"
    elif argv and argv[0] == "--daemon":
        argv[0] = "daemon"

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "once":
        return rotate_once()

    if args.command == "daemon":
        return run_forever()

    if args.command == "config":
        return print_config()

    if args.command == "status":
        return print_queue_status()

    if args.command == "queue":
        if args.queue_command == "status":
            return print_queue_status()

        if args.queue_command == "review":
            return print_queue_review(args.limit)

        if args.queue_command == "reset":
            return command_queue_reset()

        if args.queue_command == "purge":
            return command_queue_purge()

        if args.queue_command == "bump":
            return command_queue_bump(args.image)

        queue_parser = build_parser()
        queue_parser.print_help()
        return 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
