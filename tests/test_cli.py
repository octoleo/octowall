"""CLI tests using isolated user directories and the system GNOME settings schema."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

PROGRAM = Path(__file__).resolve().parents[1] / "src" / "octowall.py"
SCHEMA = "org.gnome.desktop.background"


class OctowallCLITest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(os.environ, HOME=tmp.name, XDG_CONFIG_HOME=str(self.home / "config"),
                        XDG_CACHE_HOME=str(self.home / "cache"), GSETTINGS_BACKEND="keyfile")
        self.env.pop("OCTOWALL_CONFIG_FILE", None)
        self.env.pop("OCTOWALL_CACHE_FILE", None)
        self.config = self.home / "config" / "octowall" / "config.json"
        self.cache = self.home / "cache" / "octowall" / "index.json"

    def cli(self, *args, check=True, env=None):
        return subprocess.run([sys.executable, PROGRAM, *map(str, args)], check=check,
                              capture_output=True, text=True, env=env or self.env, timeout=15)

    def require_gnome(self) -> None:
        if not shutil.which("gsettings"):
            self.skipTest("gsettings unavailable")
        schemas = subprocess.check_output(["gsettings", "list-schemas"], text=True, env=self.env)
        if SCHEMA not in schemas.splitlines():
            self.skipTest("GNOME desktop background schema unavailable")

    def test_version_help_and_default_paths(self):
        self.assertEqual(self.cli("--version").stdout.strip(), "octowall 3.0.0")
        self.assertIn("configure", self.cli().stdout)
        self.assertFalse(self.config.exists())
        settings = json.loads(self.cli("config").stdout)
        self.assertEqual(settings["minutes"], 15)
        self.assertFalse(settings["recursive"])
        self.assertEqual(Path(settings["folder"]), self.home / "Pictures" / "Wallpapers")
        self.assertTrue(self.config.is_file())

    def test_config_option_positions_and_independent_queues(self):
        a = self.home / "A file.json"
        b = self.home / "B.json"
        for path in (a, b):
            self.cli("configure", "--config", path, "--folder", self.home / path.stem, "--minutes", "6",
                     "--recursive")
            image = self.home / path.stem / f"{path.stem}.png"
            image.touch()
            self.assertTrue(json.loads(self.cli("--config", path, "config").stdout)["recursive"])
            for words in (("--config", path, "queue", "review"), ("queue", "--config", path, "review"),
                          ("queue", "review", "--config", path)):
                self.assertIn(str(image), self.cli(*words).stdout)
        self.assertFalse(self.cache.exists())
        profiles = self.cache.parent / "profiles"
        self.assertEqual(len(list(profiles.glob("*.json"))), 2)
        self.cli("queue", "purge", f"--config={a}")
        self.assertEqual(len(list(profiles.glob("*.json"))), 1)
        self.assertIn("B.png", self.cli("queue", "review", "--config", b).stdout)

    def test_selected_profile_precedence_and_relative_json_folder(self):
        self.cli("configure")
        custom = self.home / "profile.json"
        custom.write_text('{"folder":"relative", "minutes":8, "recursive":false}')
        selector = self.config.with_name("active-config")
        selector.write_text(str(custom) + "\n")
        self.assertEqual(json.loads(self.cli("config").stdout)["folder"], str(self.home / "relative"))
        env = dict(self.env, OCTOWALL_CONFIG_FILE=str(self.config))
        self.assertEqual(json.loads(self.cli("config", env=env).stdout)["minutes"], 15)
        self.assertEqual(json.loads(self.cli("config", "--config", custom, env=env).stdout)["minutes"], 8)

    def test_bad_config_is_not_replaced_by_defaults(self):
        custom = self.home / "work.json"
        self.assertNotEqual(0, self.cli("--config", custom, "config", check=False).returncode)
        self.assertFalse(custom.exists())
        for invalid in ('{"minutes":', '{"recursive":"false"}', '{"minutes":0}', '{"folder":null}'):
            custom.write_text(invalid)
            result = self.cli("--config", custom, "configure", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(str(custom), result.stderr)
            self.assertEqual(custom.read_text(), invalid)
        self.assertNotEqual(0, self.cli("configure", "--minutes", "0", check=False).returncode)

    def test_gnome_rotation_across_processes_and_new_images(self):
        self.require_gnome()
        folder = self.home / "Wall papers"
        self.cli("configure", "--folder", folder)
        originals = {folder / f"{name}.jpg" for name in ("1", "2", "3", "Åpostrophe's")}
        for image in originals:
            image.touch()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.cli("once"), originals))
        state = json.loads(self.cache.read_text())
        self.assertEqual(set(map(Path, state["shown"])), originals)
        self.assertEqual(state["remaining"], [])
        previous = state["last_image"]
        self.cli("--once")
        self.assertNotEqual(json.loads(self.cache.read_text())["last_image"], previous)
        newest = folder / "ñew & added.jpg"
        newest.touch()
        self.cli("once")
        for key in ("picture-uri", "picture-uri-dark"):
            actual = subprocess.check_output(["gsettings", "get", SCHEMA, key], text=True, env=self.env)
            self.assertEqual(actual.strip(), f"'{newest.as_uri()}'")
        self.assertEqual(json.loads(self.cache.read_text())["last_image"], str(newest))

    def test_failed_gnome_write_does_not_advance_history(self):
        self.require_gnome()
        folder = self.home / "wallpapers"
        self.cli("configure", "--folder", folder)
        wallpaper = folder / "sunrise.png"
        wallpaper.touch()
        # The real GLib memory backend cannot persist a value between processes.
        result = self.cli("once", env=dict(self.env, GSETTINGS_BACKEND="memory"), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GNOME did not retain picture-uri", result.stderr)
        state = json.loads(self.cache.read_text())
        self.assertEqual(state["remaining"], [str(wallpaper)])
        self.assertEqual(state["shown"], [])

    def test_config_only_runs_foreground_and_honours_sigterm(self):
        self.require_gnome()
        config = self.home / "custom.json"
        folder = self.home / "pictures"
        self.cli("configure", "--config", config, "--folder", folder)
        (folder / "first.png").touch()
        with subprocess.Popen([sys.executable, PROGRAM, "--config", config], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not list((self.cache.parent / "profiles").glob("*.json")):
                    self.assertIsNone(process.poll())
                    time.sleep(0.025)
                self.assertTrue(list((self.cache.parent / "profiles").glob("*.json")))
                process.terminate()
                out, err = process.communicate(timeout=7)
                self.assertEqual(process.returncode, 0, err)
                self.assertIn("first.png", out)
            finally:
                if process.poll() is None:
                    process.kill()


if __name__ == "__main__":
    unittest.main()
