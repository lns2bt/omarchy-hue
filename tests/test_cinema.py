from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import hue


COUCH = "00000000-0000-0000-0000-000000000001"
HALL = "00000000-0000-0000-0000-000000000002"
BAR = "00000000-0000-0000-0000-000000000003"
KITCHEN = "00000000-0000-0000-0000-000000000004"
PLUG = "00000000-0000-0000-0000-000000000005"


class CinemaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(patch("hue.CINEMA", Path(directory.name) / "cinema.json"))
        self.enterContext(patch("hue.FAVORITES", Path(directory.name) / "favorites.json"))
        self.enterContext(patch("hue.time.sleep"))
        self.bridge = {"type": "bridge", "bridge_id": "home"}
        self.lights = {
            COUCH: self.light(COUCH, "Couch", True, 60),
            HALL: self.light(HALL, "Hall", False, 24),
            BAR: self.light(BAR, "Bar", True, 70),
            KITCHEN: self.light(KITCHEN, "Kueche", False, 50),
            PLUG: self.light(PLUG, "Plug", False),
        }
        self.enterContext(patch("hue.resources", side_effect=lambda config: deepcopy([self.bridge, *self.lights.values()])))
        self.request = self.enterContext(patch("hue.request", side_effect=self.write))

    @staticmethod
    def light(target, name, on, brightness=None):
        light = {"type": "light", "id": target, "metadata": {"name": name}, "on": {"on": on}}
        if brightness is not None:
            light["dimming"] = {"brightness": brightness}
        return light

    def write(self, config, method, path, payload):
        target = path.rsplit("/", 1)[-1]
        self.assertEqual(method, "PUT")
        self.assertIn(target, hue.cinema_store()["home"]["restore"])
        self.lights[target].update(payload)

    def cinema(self, action, *args):
        return hue.cinema({}, action, args)

    def test_default_cinema_and_restore_use_durable_snapshot(self):
        initial = deepcopy(self.lights)
        self.assertEqual(self.cinema("start")["state"]["cinema"]["phase"], "active")
        self.assertFalse(self.lights[COUCH]["on"]["on"])
        self.assertFalse(self.lights[BAR]["on"]["on"])
        self.assertEqual(self.lights[KITCHEN], initial[KITCHEN])
        self.assertEqual(self.lights[PLUG], initial[PLUG])
        self.assertEqual(self.lights[HALL]["on"], {"on": True})
        self.assertEqual(self.lights[HALL]["dimming"], {"brightness": 5})
        self.assertEqual(hue.CINEMA.stat().st_mode & 0o777, 0o600)

        calls = self.request.call_count
        self.cinema("start")
        self.assertEqual(self.request.call_count, calls)
        self.assertEqual(self.cinema("restore")["state"]["cinema"]["phase"], "off")
        self.assertEqual(self.lights, initial)

    def test_original_color_or_white_mode_can_be_restored(self):
        xy = {"x": 0.4, "y": 0.3}
        self.lights[COUCH]["color"] = {"xy": xy}
        self.lights[HALL]["color_temperature"] = {"mirek": 300, "mirek_valid": True}
        self.cinema("start")
        self.lights[COUCH]["color"] = {"xy": {"x": 0.3, "y": 0.6}}
        self.lights[HALL]["color_temperature"] = {"mirek": 200, "mirek_valid": True}
        self.request.reset_mock()
        self.cinema("restore")
        writes = {call.args[2].rsplit("/", 1)[-1]: call.args[3] for call in self.request.call_args_list}
        self.assertEqual(writes[COUCH]["color"], {"xy": xy})
        self.assertEqual(writes[HALL]["color_temperature"], {"mirek": 300})

    def test_ambient_color_only_updates_color_capable_lights_that_stay_on(self):
        initial_color = {"xy": hue.rgb_xy("#ffffff")}
        self.lights[COUCH]["color"] = deepcopy(initial_color)
        self.lights[HALL]["color"] = deepcopy(initial_color)
        self.lights[BAR]["metadata"]["name"] = "White only"

        result = self.cinema("start")
        self.assertEqual(result["state"]["cinema"]["color"], "#800000")
        writes = {call.args[2].rsplit("/", 1)[-1]: call.args[3] for call in self.request.call_args_list}
        self.assertEqual(writes[COUCH], {"on": {"on": False}})
        self.assertEqual(writes[HALL]["color"], {"xy": hue.rgb_xy("#800000")})
        self.assertEqual(writes[HALL]["dimming"], {"brightness": 5})
        self.assertNotIn("color", writes[BAR])

        self.cinema("restore")
        self.assertEqual(self.lights[HALL]["color"], initial_color)

    def test_saved_ambient_color_is_independent_of_brightness(self):
        self.lights[HALL]["color"] = {"xy": hue.rgb_xy("#ffffff")}
        self.lights[COUCH]["color"] = {"xy": hue.rgb_xy("#ffffff")}
        saved = self.cinema("save", "12", "--color", "#008040", COUCH)
        self.assertEqual(saved["state"]["cinema"]["color"], "#008040")
        self.request.assert_not_called()
        self.cinema("start")
        self.assertEqual(self.lights[HALL]["color"]["xy"], hue.rgb_xy("#008040"))
        self.assertEqual(self.lights[HALL]["dimming"]["brightness"], 12)

    def test_invalid_ambient_color_does_not_replace_preset(self):
        self.cinema("save", "12", "--color", "#008040", COUCH)
        with self.assertRaises(hue.HueError):
            self.cinema("save", "20", "--color", "#000000", BAR)
        self.assertEqual(hue.cinema_store()["home"]["color"], "#008040")
        self.request.assert_not_called()

    def test_cinema_red_is_clipped_to_lamp_gamut(self):
        gamut = {"red": {"x": 0.6, "y": 0.32}, "green": {"x": 0.2, "y": 0.7}, "blue": {"x": 0.15, "y": 0.1}}
        self.lights[HALL]["color"] = {"xy": hue.rgb_xy("#ffffff"), "gamut": gamut}
        self.cinema("start")
        self.assertEqual(self.lights[HALL]["color"]["xy"], gamut["red"])

    def test_failed_activation_and_restore_keep_recovery_available(self):
        initial = deepcopy(self.lights)

        def partial(config, method, path, payload):
            self.write(config, method, path, payload)
            if path.endswith(COUCH):
                raise TimeoutError("Response lost")

        self.request.side_effect = partial
        result = self.cinema("start")
        self.assertIn("partly applied", result["warning"])
        self.assertEqual(result["state"]["cinema"]["phase"], "partial")
        with self.assertRaisesRegex(hue.HueError, "Restore"):
            self.cinema("start")

        def reject_couch(config, method, path, payload):
            if path.endswith(COUCH):
                raise hue.HueError("Light unavailable")
            self.write(config, method, path, payload)

        self.request.side_effect = reject_couch
        result = self.cinema("restore")
        self.assertIn("incomplete", result["warning"])
        self.assertEqual(result["state"]["cinema"]["phase"], "restoring")
        self.assertEqual(list(hue.cinema_store()["home"]["restore"]), [COUCH])

        self.request.side_effect = self.write
        self.cinema("restore")
        self.assertEqual(self.lights, initial)

    def test_settings_are_bridge_specific_and_protected_during_cinema(self):
        self.assertEqual(self.cinema("save", "12", HALL)["state"]["cinema"]["offLights"], [HALL])
        self.assertEqual(self.cinema("start")["state"]["cinema"]["phase"], "active")
        self.assertEqual(self.lights[COUCH]["dimming"], {"brightness": 12})
        with self.assertRaisesRegex(hue.HueError, "Restore"):
            self.cinema("save", "5")
        self.bridge["bridge_id"] = "other"
        self.request.reset_mock()
        self.assertEqual(self.cinema("restore")["state"]["cinema"]["phase"], "off")
        self.request.assert_not_called()
        self.assertEqual(hue.cinema_store()["home"]["phase"], "active")

    def test_corrupt_cinema_file_does_not_break_lighting_status(self):
        hue.CINEMA.write_text("invalid json")
        view = hue.snapshot(hue.resources({}))
        self.assertTrue(view["paired"])
        self.assertIn("error", view["cinema"])
        with self.assertRaises(hue.HueError):
            self.cinema("start")
        self.request.assert_not_called()

    def test_interruption_after_last_restore_write_can_be_finalized(self):
        hue.save({"home": {"phase": "restoring", "restore": {}}}, hue.CINEMA)
        self.assertEqual(self.cinema("restore")["state"]["cinema"]["phase"], "off")
        self.request.assert_not_called()

    def test_device_rejection_does_not_skip_other_lights(self):
        def reject_bar(config, method, path, payload):
            if path.endswith(BAR):
                raise hue.HueError("Device communication issue")
            self.write(config, method, path, payload)

        self.request.side_effect = reject_bar
        result = self.cinema("start")
        self.assertEqual(result["state"]["cinema"]["phase"], "partial")
        self.assertIn("Bar: Device communication issue", result["warning"])
        self.assertTrue(self.lights[BAR]["on"]["on"])
        self.assertFalse(self.lights[COUCH]["on"]["on"])
        self.assertEqual(self.lights[HALL]["dimming"], {"brightness": 5})
        targets = [call.args[2].rsplit("/", 1)[-1] for call in self.request.call_args_list]
        self.assertEqual(targets, [BAR, COUCH, HALL])

    def test_communication_warning_is_reconciled_with_reported_brightness(self):
        initial = deepcopy(self.lights)

        def warn_after_write(config, method, path, payload):
            self.write(config, method, path, payload)
            if path.endswith(HALL) and "dimming" in payload:
                if payload["dimming"]["brightness"] == 5:
                    self.lights[HALL]["dimming"] = {"brightness": 5.14}
                raise hue.HueError("Brightness command may not have effect")

        self.request.side_effect = warn_after_write
        result = self.cinema("start")
        self.assertEqual(result["state"]["cinema"]["phase"], "active")
        self.assertNotIn("warning", result)
        result = self.cinema("restore")
        self.assertEqual(result["state"]["cinema"]["phase"], "off")
        self.assertNotIn("warning", result)
        self.assertEqual(self.lights, initial)
