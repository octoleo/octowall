from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

import octowall  # noqa: E402


class OctowallQueueTest(unittest.TestCase):
    def make_images(self, count: int) -> list[str]:
        return [f"/wallpapers/image-{number:02d}.jpg" for number in range(1, count + 1)]

    def show_next(self, cache: dict, images: list[str]) -> tuple[str, dict]:
        cache = octowall.repair_cache(cache, images)
        image = octowall.get_next_image(cache)
        self.assertIsNotNone(image)
        cache = octowall.mark_image_shown(cache, image)  # type: ignore[arg-type]
        return image, cache

    def test_every_image_is_shown_once_before_repeat(self) -> None:
        images = self.make_images(10)
        cache: dict = {}
        selected: list[str] = []

        for _ in images:
            image, cache = self.show_next(cache, images)
            selected.append(image)

        self.assertEqual(len(selected), 10)
        self.assertEqual(set(selected), set(images))
        self.assertEqual(cache["remaining"], [])
        self.assertEqual(set(cache["shown"]), set(images))

    def test_next_cycle_starts_only_after_remaining_is_empty(self) -> None:
        images = self.make_images(4)
        cache: dict = {}

        first_cycle: list[str] = []
        for _ in images:
            image, cache = self.show_next(cache, images)
            first_cycle.append(image)

        self.assertEqual(set(first_cycle), set(images))
        self.assertEqual(cache["remaining"], [])

        cache = octowall.repair_cache(cache, images)

        self.assertEqual(len(cache["remaining"]), 4)
        self.assertEqual(cache["shown"], [])
        self.assertEqual(set(cache["remaining"]), set(images))

    def test_new_single_image_is_placed_next(self) -> None:
        images = self.make_images(3)
        new_image = "/wallpapers/new-image.jpg"
        cache = {
            "remaining": [images[1]],
            "shown": [images[0], images[2]],
        }

        cache = octowall.repair_cache(cache, images + [new_image])

        self.assertEqual(cache["remaining"][0], new_image)
        self.assertEqual(cache["remaining"].count(new_image), 1)
        self.assertNotIn(new_image, cache["shown"])

    def test_new_multiple_images_are_placed_before_old_remaining(self) -> None:
        images = self.make_images(3)
        new_images = ["/wallpapers/new-a.jpg", "/wallpapers/new-b.jpg"]
        cache = {
            "remaining": [images[1]],
            "shown": [images[0], images[2]],
        }

        cache = octowall.repair_cache(cache, images + new_images)

        self.assertEqual(set(cache["remaining"][:2]), set(new_images))
        self.assertEqual(cache["remaining"][2], images[1])

    def test_deleted_images_are_removed_from_remaining_and_shown(self) -> None:
        images = self.make_images(3)
        deleted = "/wallpapers/deleted.jpg"
        cache = {
            "remaining": [images[0], deleted, images[1]],
            "shown": [deleted, images[2]],
        }

        cache = octowall.repair_cache(cache, images)

        self.assertNotIn(deleted, cache["remaining"])
        self.assertNotIn(deleted, cache["shown"])
        self.assertEqual(set(cache["remaining"] + cache["shown"]), set(images))

    def test_bump_moves_matching_image_to_front_without_duplicates(self) -> None:
        images = self.make_images(4)
        cache = {
            "remaining": [images[0], images[1], images[2]],
            "shown": [images[3]],
        }

        cache, selected = octowall.bump_image(cache, images, "image-03.jpg")

        self.assertEqual(selected, images[2])
        self.assertEqual(cache["remaining"][0], images[2])
        self.assertEqual(cache["remaining"].count(images[2]), 1)
        self.assertNotIn(images[2], cache["shown"])

    def test_bump_can_reintroduce_shown_image_as_next(self) -> None:
        images = self.make_images(4)
        cache = {
            "remaining": [images[0], images[1], images[2]],
            "shown": [images[3]],
        }

        cache, selected = octowall.bump_image(cache, images, "image-04.jpg")

        self.assertEqual(selected, images[3])
        self.assertEqual(cache["remaining"][0], images[3])
        self.assertNotIn(images[3], cache["shown"])

    def test_no_images_clears_queue(self) -> None:
        cache = {
            "remaining": ["/wallpapers/a.jpg"],
            "shown": ["/wallpapers/b.jpg"],
        }

        cache = octowall.repair_cache(cache, [])

        self.assertEqual(cache["remaining"], [])
        self.assertEqual(cache["shown"], [])
        self.assertEqual(cache["image_count"], 0)
        self.assertEqual(cache["last_error"], "No supported images found")

    def test_find_images_uses_supported_extensions_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            good = root / "good.JPG"
            ignored = root / "notes.txt"
            nested = root / "nested"
            nested.mkdir()
            nested_good = nested / "nested.png"

            good.write_text("", encoding="utf-8")
            ignored.write_text("", encoding="utf-8")
            nested_good.write_text("", encoding="utf-8")

            non_recursive = octowall.find_images(str(root), recursive=False)
            recursive = octowall.find_images(str(root), recursive=True)

            self.assertEqual(non_recursive, [str(good.resolve())])
            self.assertEqual(set(recursive), {str(good.resolve()), str(nested_good.resolve())})


if __name__ == "__main__":
    unittest.main()
