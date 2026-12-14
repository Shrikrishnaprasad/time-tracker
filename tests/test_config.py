"""Unit tests for tracker.config save / validate."""
import json
import pathlib
import tempfile
import unittest

from tracker import config as config_mod


class TestConfigSave(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self._tmpdir.name) / "config.json"

    def tearDown(self):
        self._tmpdir.cleanup()
        config_mod.cfg = {}
        config_mod._config_path = None

    def test_save_updates_notify_every_hours(self):
        config_mod.load(self.path)
        self.assertEqual(config_mod.cfg["notify_every_hours"], 2)

        config_mod.save({"notify_every_hours": 1})
        self.assertEqual(config_mod.cfg["notify_every_hours"], 1)

        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["notify_every_hours"], 1)
        self.assertNotIn("always_active_apps_lower", raw)

    def test_save_clamps_notify_every_hours(self):
        config_mod.load(self.path)
        config_mod.save({"notify_every_hours": 0})
        self.assertEqual(config_mod.cfg["notify_every_hours"], 1)

    def test_reload_picks_up_saved_value(self):
        config_mod.load(self.path)
        config_mod.save({"notify_every_hours": 4})
        config_mod.cfg = {}
        config_mod._config_path = None
        config_mod.load(self.path)
        self.assertEqual(config_mod.cfg["notify_every_hours"], 4)


if __name__ == "__main__":
    unittest.main()
