import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hue
from test_hue import sample

ROOM = "11111111-1111-1111-1111-111111111111"
CONFIG = {"ip": "192.168.1.2", "key": "key", "fingerprint": "a" * 64}


def bridge():
    items = sample()
    items[2]["color_temperature"] = {"mirek": 370, "mirek_valid": True}
    items[3]["color_temperature"] = {"mirek": 300, "mirek_valid": True}
    items[3]["on"]["on"] = True
    items[4]["id"] = ROOM
    return items + [{"type": "bridge", "id": "bridge-resource", "bridge_id": "bridge-one"}]


class FeatureTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        for name in ("PREFS", "SLEEP", "CINEMA", "FAVORITES"):
            self.enterContext(patch("hue." + name, self.path / (name.lower() + ".json")))
        self.enterContext(patch("hue.time.sleep"))
        self.enterContext(patch("hue.open_connection"))
        self.enterContext(patch("hue.resource_id", side_effect=lambda value: value))
        self.items = bridge()
        self.enterContext(patch("hue.resources", side_effect=lambda config: self.items))
        self.request = self.enterContext(patch("hue.request", return_value={"data": []}))

    def writes(self):
        return [(c.args[2], c.args[3]) for c in self.request.call_args_list if c.args[1] == "PUT"]

    def test_preferences_are_validated_and_damage_falls_back_to_defaults(self):
        self.assertEqual(hue.prefs(), {"fadeMs": 0, "followNightlight": False, "themeSync": "", "themeAccent": ""})
        hue.main(["prefs", "set", "fadeMs", "1000"])
        hue.main(["prefs", "set", "followNightlight", "true"])
        hue.main(["prefs", "set", "themeSync", "group:" + ROOM])
        hue.main(["prefs", "set", "themeAccent", "#7AA2F7"])
        self.assertEqual(hue.prefs(), {"fadeMs": 1000, "followNightlight": True,
                                       "themeSync": "group:" + ROOM, "themeAccent": "#7aa2f7"})
        for key, value in (("fadeMs", "250"), ("themeSync", "group:../x"), ("unknown", "1")):
            with self.subTest(key=key), self.assertRaises(hue.HueError):
                hue.main(["prefs", "set", key, value])
        hue.PREFS.write_text("{broken")
        self.assertEqual(hue.prefs()["fadeMs"], 0)

    def test_fade_is_added_to_light_and_scene_writes(self):
        hue.set_pref("fadeMs", "3000")
        hue.control(CONFIG, "group", ROOM, "on", "false")
        self.assertEqual(self.writes()[-1][1], {"on": {"on": False}, "dynamics": {"duration": 3000}})
        self.items.append({"type": "scene", "id": "scene-a", "group": {"rid": ROOM}})
        hue.recall(CONFIG, "scene-a")
        self.assertEqual(self.writes()[-1][1], {"recall": {"action": "active", "duration": 3000}})

    def test_theme_tint_keeps_brightness(self):
        hue.control(CONFIG, "light", "light-a", "tint", "#1a1b26")
        payload = self.writes()[-1][1]
        self.assertNotIn("dimming", payload)
        self.assertEqual(payload["color"]["xy"], hue.rgb_xy("#1a1b26"))

    def test_theme_follow_tints_lit_lamps_and_remembers_the_accent(self):
        self.items[3]["on"]["on"] = False
        hue.control(CONFIG, "group", ROOM, "theme", "#7AA2F7")
        self.assertEqual([path.rsplit("/", 1)[1] for path, _ in self.writes()], ["light-a"])
        self.assertEqual(hue.prefs()["themeAccent"], "#7aa2f7")
        self.items[2]["on"]["on"] = False
        self.request.reset_mock()
        result = hue.control(CONFIG, "group", ROOM, "theme", "#9ece6a")
        self.assertEqual(self.writes(), [])
        self.assertEqual(result["state"]["prefs"]["themeAccent"], "#9ece6a")

    def test_nightlight_retunes_only_lit_white_lamps_and_never_during_cinema(self):
        self.items[3]["on"]["on"] = False
        hue.control(CONFIG, "all", "home", "white_lit", "2700")
        self.assertEqual([path.rsplit("/", 1)[1] for path, _ in self.writes()], ["light-a"])
        self.assertEqual(self.writes()[0][1], {"color_temperature": {"mirek": 370},
                                               "dynamics": {"duration": hue.NIGHTLIGHT_FADE_MS}})
        hue.save({"bridge-one": {"phase": "active", "restore": {"light-a": {}}}}, hue.CINEMA)
        self.request.reset_mock()
        hue.control(CONFIG, "all", "home", "white_lit", "4000")
        self.assertEqual(self.writes(), [])

    def test_sleep_timer_fades_on_the_bridge_and_cancel_restores(self):
        with patch("hue.load", return_value=CONFIG):
            hue.main(["sleep", "start", "group", ROOM, "30"])
        path, payload = self.writes()[-1]
        self.assertTrue(path.endswith("/grouped_light/group-room"))
        self.assertEqual(payload, {"on": {"on": False}, "dynamics": {"duration": 1_800_000}})
        status = hue.snapshot(self.items)["sleep"]
        self.assertEqual(status["name"], "Living room")
        self.assertEqual(sorted(status["lights"]), ["light-a", "light-b"])
        with self.assertRaisesRegex(hue.HueError, "10, 30, 60"):
            hue.sleep(CONFIG, "start", ["group", ROOM, "45"])

        self.request.reset_mock()
        hue.sleep(CONFIG, "cancel", [])
        restored = {path.rsplit("/", 1)[1]: payload for path, payload in self.writes()}
        self.assertEqual(restored["light-a"]["on"], {"on": True})
        self.assertEqual(restored["light-b"]["dimming"], {"brightness": 30})
        self.assertIsNone(hue.snapshot(self.items)["sleep"])

    def test_manual_change_to_a_fading_lamp_ends_the_sleep_timer(self):
        hue.sleep(CONFIG, "start", ["all", "home", "10"])
        hue.control(CONFIG, "group", "zone-a", "brightness", "50")
        self.assertIsNone(hue.snapshot(self.items)["sleep"])

    def test_sleep_needs_a_lit_lamp(self):
        for light in self.items[2:4]:
            light["on"]["on"] = False
        with self.assertRaisesRegex(hue.HueError, "Nothing is on"):
            hue.sleep(CONFIG, "start", ["all", "home", "10"])
        self.assertFalse(hue.SLEEP.exists())

    def test_mixed_groups_report_their_lit_colors(self):
        self.items[2].pop("color_temperature")
        view = hue.snapshot(self.items)
        self.assertEqual(len(view["groups"][0]["swatches"]), 2)

    def test_event_filter_ignores_sensors_and_bad_payloads(self):
        line = json.dumps([{"type": "update", "data": [{"type": "motion"}, {"type": "light"}]},
                           {"type": "update", "data": [{"type": "temperature"}]}])
        self.assertEqual(hue.changed_types(line.encode()), {"light"})
        self.assertEqual(hue.changed_types(b"not json"), set())
        self.assertEqual(hue.changed_types(b'[{"data": [{"type": "button"}]}]'), set())


class LightWriteTests(unittest.TestCase):
    def setUp(self):
        self.sleep = self.enterContext(patch("hue.time.sleep"))
        self.opened = self.enterContext(patch("hue.open_connection"))

    def writes(self, count):
        return [("light-%d" % i, "/clip/v2/resource/light/light-%d" % i, {"on": {"on": False}})
                for i in range(count)]

    def test_lamps_are_written_back_to_back_over_one_connection(self):
        with patch("hue.request", return_value={"data": []}) as request:
            results = hue.write_lights(CONFIG, self.writes(10))
        self.assertTrue(all(error is None for error in results.values()))
        self.opened.assert_called_once()
        self.assertEqual({id(c.args[4]) for c in request.call_args_list}, {id(self.opened.return_value)})
        self.assertEqual([c.args[2] for c in request.call_args_list], [path for _, path, _ in self.writes(10)])
        self.sleep.assert_not_called()
        self.opened.return_value.close.assert_called_once()

    def test_a_rate_limited_command_is_retried_until_the_bridge_accepts_it(self):
        limited = hue.HueRateLimitError("HTTP 429")
        with patch("hue.request", side_effect=[limited, limited, limited, {"data": []}]) as request:
            self.assertEqual(hue.write_lights(CONFIG, self.writes(1)), {"light-0": None})
        self.assertEqual(request.call_count, 4)
        with patch("hue.request", side_effect=limited) as request:
            self.assertIs(hue.write_lights(CONFIG, self.writes(1))["light-0"], limited)
        self.assertEqual(request.call_count, len(hue.RATE_LIMIT_RETRIES) + 1)

    def test_one_failing_lamp_does_not_stop_the_others(self):
        def reject(config, method, path, body=None, conn=None):
            if path.endswith("light-1"):
                raise hue.HueError("Device communication issue")
            return {"data": []}

        with patch("hue.request", side_effect=reject):
            results = hue.write_lights(CONFIG, self.writes(3))
        self.assertEqual([results["light-%d" % i] is None for i in range(3)], [True, False, True])

    def test_nothing_is_sent_when_the_bridge_cannot_be_reached(self):
        self.opened.side_effect = TimeoutError("no route")
        with patch("hue.request") as request:
            results = hue.write_lights(CONFIG, self.writes(3))
        request.assert_not_called()
        self.assertTrue(all(isinstance(error, hue.HueUnavailableError) for error in results.values()))


class RelocateTests(unittest.TestCase):
    @patch("hue.save")
    @patch("hue.fingerprint", side_effect=lambda ip: "a" * 64 if ip == "192.168.1.40" else "b" * 64)
    @patch("hue.discover", return_value={"bridges": [{"ip": "192.168.1.2"}, {"ip": "192.168.1.39"},
                                                     {"ip": "192.168.1.40"}]})
    def test_relocate_follows_the_pinned_certificate_over_mdns_only(self, discover, fingerprint, save):
        self.assertEqual(hue.relocate(dict(CONFIG)), {"relocated": True, "ip": "192.168.1.40"})
        discover.assert_called_once_with(online=False)
        save.assert_called_once_with(dict(CONFIG, ip="192.168.1.40"))

    @patch("hue.PinnedConnection")
    def test_watch_ends_when_the_bridge_does_not_answer(self, connection):
        connection.return_value.request.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            hue.watch(CONFIG)


if __name__ == "__main__":
    unittest.main()
