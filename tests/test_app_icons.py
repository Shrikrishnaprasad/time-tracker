"""Unit tests for summary app icon mapping."""
import unittest

from tracker.notifier import _app_icon_name


class TestAppIconName(unittest.TestCase):
    def test_known_apps(self):
        self.assertEqual(_app_icon_name("Google Chrome"), "globe")
        self.assertEqual(_app_icon_name("Cursor"), "code")
        self.assertEqual(_app_icon_name("Remote Desktop Connection"), "laptop")
        self.assertEqual(_app_icon_name("Lightshot"), "camera")
        self.assertEqual(_app_icon_name("Other"), "box")
        self.assertEqual(_app_icon_name("Microsoft Teams"), "video")
        self.assertEqual(_app_icon_name("Meeting"), "flag")

    def test_unknown_is_stable(self):
        a = _app_icon_name("WeirdAppXYZ")
        b = _app_icon_name("WeirdAppXYZ")
        self.assertEqual(a, b)
        self.assertIn(a, {
            "monitor", "laptop", "folder", "file", "hash",
            "settings", "users", "image", "box", "activity",
        })

    def test_different_unknowns_can_differ(self):
        # Not required always, but pool should allow variety
        icons = {_app_icon_name(n) for n in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon")}
        self.assertGreaterEqual(len(icons), 2)


if __name__ == "__main__":
    unittest.main()
