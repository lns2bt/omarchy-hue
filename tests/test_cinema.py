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
        self.enterContext(patch("hue.PREFS", Path(directory.name) / "prefs.json"))
        self.enterContext(patch("hue.SLEEP", Path(directory.name) / "sleep.json"))
        self.enterContext(patch("hue.time.sleep"))
        self.enterContext(patch("hue.open_connection"))
        self.bridge = {"type": "bridge", "bridge_id": "home"}
        self.lights = {
            COUCH: self.light(COUCH, "Couch", True, 60),
            HALL: self.light(HALL, "Hall", False, 24),
            BAR: self.light(BAR, "Bar", True, 70),
            KITCHEN: self.light(KITCHEN, "Kueche", False, 50),
            PLUG: self.light(PLUG, "Plug", False),
        }
        self.connectivity = {"type": "zigbee_connectivity", "owner": {"rid": "bathroom"}, "status": "connected"}
        self.lights[HALL]["owner"] = self.connectivity["owner"]
        self.enterContext(patch("hue.resources", side_effect=lambda config: deepcopy(
            [self.bridge, self.connectivity, *self.lights.values()])))
        self.request = self.enterContext(patch("hue.request", side_effect=self.write))

    @staticmethod
    def light(target, name, on, brightness=None):
        light = {"type": "light", "id": target, "metadata": {"name": name}, "on": {"on": on}}
        if brightness is not None:
            light["dimming"] = {"brightness": brightness}
        return light

    def write(self, config, method, path, payload, conn=None):
        target = path.rsplit("/", 1)[-1]
        self.assertEqual(method, "PUT")
        self.assertIn(target, hue.cinema_store()["home"]["restore"])
        # A transition shapes the change; the bridge does not keep it as state.
        self.lights[target].update({key: value for key, value in payload.items() if key != "dynamics"})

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
        self.assertEqual(writes[COUCH], {"on": {"on": False}, "dynamics": {"duration": hue.CINEMA_FADE_MS}})
        self.assertEqual(writes[HALL]["color"], {"xy": hue.rgb_xy("#800000")})
        self.assertEqual(writes[HALL]["dimming"], {"brightness": 5})
        self.assertNotIn("color", writes[BAR])

        self.cinema("restore")
        self.assertEqual(self.lights[HALL]["color"], initial_color)

    def test_cinema_fades_together_and_honors_a_slower_preference(self):
        hue.set_pref("fadeMs", "3000")
        self.cinema("start")
        durations = {call.args[3]["dynamics"]["duration"] for call in self.request.call_args_list}
        self.assertEqual(durations, {3000})

    def test_unreachable_bridge_leaves_cinema_retryable(self):
        initial = deepcopy(self.lights)
        with patch("hue.open_connection", side_effect=TimeoutError("no route")):
            result = self.cinema("start")
        self.assertEqual(result["state"]["cinema"]["phase"], "partial")
        self.assertEqual(self.lights, initial)
        self.assertEqual(self.cinema("start")["state"]["cinema"]["phase"], "active")
        self.cinema("restore")
        self.assertEqual(self.lights, initial)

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

    def test_start_retries_a_bridge_interruption_without_replacing_the_baseline(self):
        initial = deepcopy(self.lights)

        def partial(config, method, path, payload, conn=None):
            if path.endswith(COUCH):
                raise hue.HueUnavailableError("Bridge busy")
            self.write(config, method, path, payload)

        self.request.side_effect = partial
        result = self.cinema("start")
        self.assertIn("before all lights were updated", result["warning"])
        self.assertEqual(result["state"]["cinema"]["phase"], "partial")
        self.assertFalse(self.lights[BAR]["on"]["on"])
        self.assertTrue(self.lights[COUCH]["on"]["on"])

        self.request.side_effect = self.write
        self.assertEqual(self.cinema("start")["state"]["cinema"]["phase"], "active")
        self.cinema("restore")
        self.assertEqual(self.lights, initial)

    def test_lost_response_does_not_stop_reachable_lights_or_repeat_the_command(self):
        def drop_response(config, method, path, payload, conn=None):
            if path.endswith(BAR):
                raise TimeoutError("Response lost")
            self.write(config, method, path, payload)

        self.request.side_effect = drop_response
        result = self.cinema("start")
        self.assertIn("Could not confirm the update for Bar", result["warning"])
        self.assertEqual(result["state"]["cinema"]["phase"], "active")
        self.assertFalse(self.lights[COUCH]["on"]["on"])
        # Each lamp exactly once, and never repeated.
        targets = [call.args[2].rsplit("/", 1)[-1] for call in self.request.call_args_list]
        self.assertEqual(sorted(targets), sorted([BAR, COUCH, HALL]))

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

    def test_unreachable_lamp_is_skipped_when_starting_cinema(self):
        self.connectivity["status"] = "disconnected"
        result = self.cinema("start")
        self.assertEqual(result["state"]["cinema"]["phase"], "active")
        self.assertEqual(result["lightIssues"], [HALL])
        self.assertNotIn(HALL, hue.cinema_store()["home"]["restore"])
        self.assertFalse(self.lights[COUCH]["on"]["on"])
        self.assertFalse(self.lights[HALL]["on"]["on"])

    def test_restore_skips_unreachable_lamp_and_never_queues_a_retry(self):
        self.cinema("start")
        self.connectivity["status"] = "connectivity_issue"
        result = self.cinema("restore")
        self.assertEqual(result["state"]["cinema"]["phase"], "off")
        self.assertEqual(result["lightIssues"], [HALL])
        self.assertNotIn("warning", result)
        self.assertTrue(self.lights[COUCH]["on"]["on"])
        self.assertNotIn("restore", hue.cinema_store()["home"])

        self.connectivity["status"] = "connected"
        self.request.reset_mock()
        result = self.cinema("restore")
        self.assertEqual(result["state"]["cinema"]["phase"], "off")
        self.request.assert_not_called()
        self.assertTrue(self.lights[HALL]["on"]["on"])

    def test_start_supersedes_an_old_restore_waiting_for_an_unreachable_light(self):
        self.connectivity["status"] = "disconnected"
        hue.save({"home": {"phase": "restoring", "restore": {HALL: {"on": {"on": False}}}}}, hue.CINEMA)
        self.assertEqual(hue.snapshot(hue.resources({}))["cinema"]["phase"], "off")
        result = self.cinema("start")
        self.assertEqual(result["state"]["cinema"]["phase"], "active")
        self.assertFalse(self.lights[COUCH]["on"]["on"])
        self.assertEqual(result["lightIssues"], [HALL])
        self.assertNotIn(HALL, hue.cinema_store()["home"]["restore"])

    def test_restore_finishes_when_lamp_disconnects_during_the_write(self):
        self.cinema("start")

        def disconnected(config, method, path, payload, conn=None):
            if path.endswith(BAR):
                raise hue.HueLightError({BAR})
            self.write(config, method, path, payload)

        self.request.side_effect = disconnected
        result = self.cinema("restore")
        self.assertEqual(result["state"]["cinema"]["phase"], "off")
        self.assertEqual(result["lightIssues"], [BAR])
        self.assertTrue(self.lights[COUCH]["on"]["on"])
        self.assertNotIn("restore", hue.cinema_store()["home"])

    def test_light_communication_warning_during_cinema_does_not_stop_activation(self):
        def disconnected(config, method, path, payload, conn=None):
            if path.endswith(COUCH):
                raise hue.HueLightError({COUCH})
            self.write(config, method, path, payload)

        self.request.side_effect = disconnected
        result = self.cinema("start")
        self.assertEqual(result["state"]["cinema"]["phase"], "active")
        self.assertEqual(result["lightIssues"], [COUCH])
        self.assertNotIn("warning", result)
        self.assertEqual(self.lights[HALL]["dimming"], {"brightness": 5})
        self.assertIn(COUCH, hue.cinema_store()["home"]["restore"])

    def test_device_rejection_does_not_skip_other_lights(self):
        def reject_bar(config, method, path, payload, conn=None):
            if path.endswith(BAR):
                raise hue.HueError("Device communication issue")
            self.write(config, method, path, payload)

        self.request.side_effect = reject_bar
        result = self.cinema("start")
        self.assertEqual(result["state"]["cinema"]["phase"], "active")
        self.assertIn("Could not confirm the update for Bar", result["warning"])
        self.assertTrue(self.lights[BAR]["on"]["on"])
        self.assertFalse(self.lights[COUCH]["on"]["on"])
        self.assertEqual(self.lights[HALL]["dimming"], {"brightness": 5})
        # Each lamp exactly once, and never repeated.
        targets = [call.args[2].rsplit("/", 1)[-1] for call in self.request.call_args_list]
        self.assertEqual(sorted(targets), sorted([BAR, COUCH, HALL]))

    def test_communication_warning_is_reconciled_with_reported_brightness(self):
        initial = deepcopy(self.lights)

        def warn_after_write(config, method, path, payload, conn=None):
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
