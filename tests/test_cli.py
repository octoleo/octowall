"""CLI tests using isolated user directories and the system GNOME settings schema."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "src" / "octowall.py"
ORIGINAL_SHA256 = "e762f683ca3a48dcba0412c3fbce184bf3b662684b886a9edcba3c0a085f21ca"
SCHEMA = "org.gnome.desktop.background"


class OctowallCLITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.prefix = Path(tmp.name) / "installed"
        subprocess.run(["make", "-s", "install", f"PREFIX={cls.prefix}"], cwd=ROOT, check=True)
        cls.program = cls.prefix / "bin" / "octowall"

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
        return subprocess.run([self.program, *map(str, args)], check=check,
                              capture_output=True, text=True, env=env or self.env, timeout=15)

    def require_gnome(self) -> None:
        if not shutil.which("gsettings"):
            self.skipTest("gsettings unavailable")
        schemas = subprocess.check_output(["gsettings", "list-schemas"], text=True, env=self.env)
        if SCHEMA not in schemas.splitlines():
            self.skipTest("GNOME desktop background schema unavailable")

    def test_packaged_engine_is_the_original_script(self):
        original = ENGINE.read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(), ORIGINAL_SHA256)
        installed = self.prefix / "libexec" / "octowall" / "octowall.py"
        self.assertEqual(installed.read_bytes(), original)

    def test_version_help_and_default_paths(self):
        self.assertEqual(self.cli("--version").stdout.strip(), f"octowall {(ROOT / 'VERSION').read_text().strip()}")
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
        self.assertEqual(json.loads(self.cli("config").stdout)["folder"], "relative")
        env = dict(self.env, OCTOWALL_CONFIG_FILE=str(self.config))
        self.assertEqual(json.loads(self.cli("config", env=env).stdout)["minutes"], 15)
        self.assertEqual(json.loads(self.cli("config", "--config", custom, env=env).stdout)["minutes"], 8)

    def test_config_uses_original_defaults_and_conversions(self):
        custom = self.home / "work.json"
        self.cli("--config", custom, "config")
        self.assertTrue(custom.is_file())
        for content in ('{"minutes":"5"}', '{"minutes":', '{"minutes":0}', '{"recursive":true}'):
            with self.subTest(content=content):
                custom.write_text(content)
                actual = self.cli("--config", custom, "config")
                expected = subprocess.run(
                    [sys.executable, ENGINE, "config"], env=dict(self.env, OCTOWALL_CONFIG_FILE=str(custom)),
                    check=True, capture_output=True, text=True
                )
                self.assertEqual(actual.stdout, expected.stdout)
                self.assertEqual(custom.read_text(), content)
        self.assertNotEqual(0, self.cli("configure", "--minutes", "0", check=False).returncode)

    def test_gnome_rotation_resumes_and_prioritizes_new_images(self):
        self.require_gnome()
        folder = self.home / "Wall papers"
        self.cli("configure", "--folder", folder)
        originals = {folder / f"{name}.jpg" for name in ("1", "2", "3", "Åpostrophe's")}
        for image in originals:
            image.touch()
        self.cli("once")
        first = Path(json.loads(self.cache.read_text())["last_image"])
        self.assertIn(first, originals)
        waiting = json.loads(self.cache.read_text())["remaining"]
        newest = folder / "ñew & added.jpg"
        newest.touch()
        self.cli("once")
        for key in ("picture-uri", "picture-uri-dark"):
            actual = subprocess.check_output(["gsettings", "get", SCHEMA, key], text=True, env=self.env)
            self.assertEqual(actual.strip(), f"'{newest.as_uri()}'")
        self.assertEqual(json.loads(self.cache.read_text())["last_image"], str(newest))

        # Every call restarts the CLI. New arrivals must leave the saved order intact.
        expected = list(json.loads(self.cache.read_text())["remaining"])
        self.assertEqual(expected, waiting)
        self.assertEqual(set(map(Path, expected)), originals - {first})
        for image in expected:
            self.cli("once")
            self.assertEqual(json.loads(self.cache.read_text())["last_image"], image)
        completed = json.loads(self.cache.read_text())
        self.assertEqual(completed["remaining"], [])
        self.assertCountEqual(completed["shown"], [str(p) for p in originals | {newest}])
        self.cli("once")
        self.assertNotEqual(json.loads(self.cache.read_text())["last_image"], completed["last_image"])

    def test_failed_gnome_write_does_not_advance_history(self):
        self.require_gnome()
        folder = self.home / "wallpapers"
        self.cli("configure", "--folder", folder)
        wallpaper = folder / "sunrise.png"
        wallpaper.touch()
        # Hide the desktop schemas from GLib. The real gsettings command fails its write.
        schemas = self.home / "empty-share"
        schemas.mkdir()
        env = dict(self.env, XDG_DATA_DIRS=str(schemas))
        env.pop("GSETTINGS_SCHEMA_DIR", None)
        result = self.cli("once", env=env, check=False)
        self.assertNotEqual(result.returncode, 0)
        state = json.loads(self.cache.read_text())
        self.assertTrue(state["last_error"])
        self.assertEqual(state["remaining"], [str(wallpaper)])
        self.assertEqual(state["shown"], [])

    def test_foreground_daemon_rotates_at_configured_interval_and_stops(self):
        self.require_gnome()
        config = self.home / "custom.json"
        folder = self.home / "pictures"
        self.cli("configure", "--config", config, "--folder", folder, "--minutes", "1")
        (folder / "first.png").touch()
        start = time.monotonic()
        with subprocess.Popen([self.program, "--config", config], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                deadline = start + 10
                while time.monotonic() < deadline and not list((self.cache.parent / "profiles").glob("*.json")):
                    self.assertIsNone(process.poll())
                    time.sleep(0.025)
                queues = list((self.cache.parent / "profiles").glob("*.json"))
                self.assertEqual(len(queues), 1)
                cache = queues[0]
                self.assertEqual(json.loads(cache.read_text())["last_image"], str(folder / "first.png"))
                added = folder / "second.png"
                added.touch()
                # Observe an actual one-minute interval and next-run rescan.
                while time.monotonic() < start + 90:
                    if json.loads(cache.read_text())["last_image"] == str(added):
                        break
                    self.assertIsNone(process.poll())
                    time.sleep(0.25)
                self.assertEqual(json.loads(cache.read_text())["last_image"], str(added))
                self.assertGreaterEqual(time.monotonic() - start, 60)
                process.terminate()
                out, err = process.communicate(timeout=7)
                self.assertEqual(process.returncode, 0, err)
                self.assertIn("first.png", out)
            finally:
                if process.poll() is None:
                    process.kill()


if __name__ == "__main__":
    unittest.main()
