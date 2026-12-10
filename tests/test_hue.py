import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hue


def sample():
    return [
        {"type": "device", "id": "device-a", "metadata": {"name": "Desk"}},
        {"type": "device", "id": "device-b", "metadata": {"name": "Ceiling"}},
        {"type": "light", "id": "light-a", "owner": {"rid": "device-a"},
         "on": {"on": True}, "dimming": {"brightness": 65}, "color": {"xy": {"x": 0.4, "y": 0.3}}},
        {"type": "light", "id": "light-b", "owner": {"rid": "device-b"},
         "on": {"on": False}, "dimming": {"brightness": 30}},
        {"type": "room", "id": "room-a", "metadata": {"name": "Living room"},
         "children": [{"rid": "device-a", "rtype": "device"}, {"rid": "device-b", "rtype": "device"}],
         "services": [{"rid": "group-room", "rtype": "grouped_light"}]},
        {"type": "zone", "id": "zone-a", "metadata": {"name": "Corner"},
         "children": [{"rid": "light-a", "rtype": "light"}],
         "services": [{"rid": "group-zone", "rtype": "grouped_light"}]},
        {"type": "grouped_light", "id": "group-room", "on": {"on": True}},
        {"type": "grouped_light", "id": "group-zone", "on": {"on": True}},
        {"type": "bridge_home", "id": "home", "services": [{"rid": "group-home", "rtype": "grouped_light"}]},
        {"type": "grouped_light", "id": "group-home", "on": {"on": True}},
    ]


class HueTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.favorites_patch = patch("hue.FAVORITES", Path(self.directory.name) / "favorites.json")
        self.favorites_patch.start()
        self.addCleanup(self.favorites_patch.stop)
        self.enterContext(patch("hue.open_connection"))
        for name in ("PREFS", "SLEEP", "CINEMA"):
            self.enterContext(patch("hue." + name, Path(self.directory.name) / (name.lower() + ".json")))

    def scene_sample(self):
        return sample() + [
            {"type": "bridge", "id": "bridge-resource", "bridge_id": "bridge-one"},
            {"type": "scene", "id": "scene-a", "metadata": {"name": "Evening"},
             "group": {"rid": "zone-a", "rtype": "zone"}, "status": {"active": "static"}},
            {"type": "scene", "id": "scene-orphan", "group": {"rid": "missing", "rtype": "room"}},
        ]

    def test_scenes_are_associated_with_their_groups(self):
        view = hue.snapshot(self.scene_sample())
        self.assertEqual(len(view["scenes"]), 1)
        self.assertEqual(view["scenes"][0]["groupName"], "Corner")
        self.assertEqual(view["scenes"][0]["active"], "static")

    def temperature_sample(self):
        items = sample()
        items[2]["color_temperature"] = {"mirek": 400, "mirek_valid": True,
            "mirek_schema": {"mirek_minimum": 200, "mirek_maximum": 450}}
        return items

    def test_current_color_preview_tracks_brightness(self):
        for color in ("#ff0000", "#41bd83", "#807030", "#ffffff"):
            with self.subTest(color=color):
                preview = hue.xy_hex(hue.rgb_xy(color), hue.color_brightness(color))
                for i in (1, 3, 5):
                    self.assertLessEqual(abs(int(preview[i:i+2], 16) - int(color[i:i+2], 16)), 2)
        self.assertIsNone(hue.xy_hex({"x": 0.3, "y": 0}, 100))

    def test_group_with_different_colors_reports_mixed(self):
        items = sample()
        items[3]["color"] = {"xy": hue.rgb_xy("#ff0000")}
        view = hue.snapshot(items)
        self.assertTrue(view["groups"][0]["mixedColor"])
        self.assertIsNone(view["groups"][0]["colorHex"])

    def test_white_mode_preview_and_capabilities(self):
        view = hue.snapshot(self.temperature_sample())
        light = next(l for l in view["lights"] if l["id"] == "light-a")
        self.assertTrue(light["whiteMode"])
        self.assertEqual(light["mirek"], 400)
        self.assertEqual(light["colorHex"], hue.xy_hex(hue.temperature_xy(400), 65))
        self.assertTrue(view["groups"][0]["temperature"])
        self.assertEqual(view["groups"][0]["mirekMin"], 200)

    def test_white_temperature_is_not_mixed_when_no_lights_use_white_mode(self):
        items = self.temperature_sample()
        items[2]["color_temperature"]["mirek_valid"] = False
        group = hue.snapshot(items)["groups"][0]
        self.assertIsNone(group["mirek"])
        self.assertFalse(group["mixedTemperature"])

    @patch("hue.time.sleep")
    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request", return_value={"data": []})
    @patch("hue.resources")
    def test_temperature_targets_only_capable_lights_and_clamps_limits(self, resources, request, resource_id, sleep):
        resources.return_value = self.temperature_sample()
        hue.control({}, "group", "room-a", "temperature", "6500")
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[2], "/clip/v2/resource/light/light-a")
        self.assertEqual(request.call_args.args[3], {"on": {"on": True}, "color_temperature": {"mirek": 200}})

    @patch("hue.request")
    @patch("hue.resources")
    def test_invalid_temperature_does_not_write(self, resources, request):
        resources.return_value = self.temperature_sample()
        for value in ("nan", "inf", "0", "invalid"):
            with self.subTest(value=value), self.assertRaises(hue.HueError):
                hue.control({}, "group", "room-a", "temperature", value)
        request.assert_not_called()

    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request")
    @patch("hue.resources")
    def test_scene_recall_and_failed_followup(self, resources, request, resource_id):
        resources.side_effect = [self.scene_sample(), TimeoutError("offline")]
        result = hue.recall({}, "scene-a")
        self.assertTrue(result["applied"])
        self.assertIn("accepted", result["warning"])
        self.assertEqual(request.call_args.args[2:], ("/clip/v2/resource/scene/scene-a", {"recall": {"action": "active"}}))

    @patch("hue.resources")
    def test_favorites_are_persistent_idempotent_and_bridge_specific(self, resources):
        resources.return_value = self.scene_sample()
        hue.favorite({}, "scene", "scene-a", "true")
        hue.favorite({}, "scene", "scene-a", "true")
        self.assertEqual(len(hue.favorite_entries("bridge-one")), 1)
        self.assertEqual(hue.favorite_entries("bridge-two"), [])
        self.assertEqual(hue.FAVORITES.stat().st_mode & 0o777, 0o600)
        hue.favorite({}, "scene", "scene-a", "false")
        self.assertEqual(hue.favorite_entries("bridge-one"), [])

    @patch("hue.resources")
    def test_corrupt_favorites_do_not_take_the_bridge_offline(self, resources):
        resources.return_value = self.scene_sample()
        hue.FAVORITES.write_text("{invalid")
        view = hue.snapshot(resources.return_value)
        self.assertTrue(view["paired"])
        self.assertEqual(view["favorites"], [])
        self.assertIn("hue-favorites.json", view["favoritesError"])
        with self.assertRaisesRegex(hue.HueError, "hue-favorites.json"):
            hue.favorite({}, "scene", "scene-a", "true")
        self.assertEqual(hue.FAVORITES.read_text(), "{invalid")

    def test_display_names_are_bounded_and_keep_literal_markup(self):
        items = self.scene_sample()
        name = "<b>Evening</b>" + "x" * 150
        items[5]["metadata"]["name"] = name
        items[-2]["metadata"]["name"] = name
        view = hue.snapshot(items)
        self.assertEqual(view["groups"][1]["name"], name[:128])
        self.assertEqual(view["scenes"][0]["name"], name[:128])
        self.assertEqual(view["scenes"][0]["groupName"], name[:128])

    @patch("hue.request")
    @patch("hue.resources")
    def test_deleted_scene_is_not_recalled(self, resources, request):
        resources.return_value = self.scene_sample()
        with self.assertRaises(hue.HueError):
            hue.recall({}, "missing")
        request.assert_not_called()

    def test_snapshot_rooms_zones_and_lights(self):
        view = hue.snapshot(sample())
        self.assertEqual([g["kind"] for g in view["groups"]], ["Room", "Zone"])
        self.assertEqual([l["name"] for l in view["lights"]], ["Ceiling", "Desk"])
        self.assertTrue(view["groups"][0]["color"])
        self.assertFalse(view["lights"][0]["color"])
        self.assertEqual(view["home"], "group-home")

    def test_quick_light_labels_are_short_and_distinct(self):
        lights = [
            {"type": "light", "id": str(index), "metadata": {"name": name}}
            for index, name in enumerate(("Couch", "Couch", "Eingang Tuer", "Lightstrip 1", "Lightstrip 2", "<b>Bad</b>"))
        ]
        labels = {light["id"]: light["shortName"] for light in hue.snapshot(lights)["lights"]}
        self.assertEqual(labels, {"0": "COU", "1": "CO2", "2": "ET", "3": "L1", "4": "L2", "5": "BBB"})
        self.assertEqual({light["id"]: light["shortName"] for light in hue.snapshot(reversed(lights))["lights"]}, labels)

    def test_disconnected_lamp_does_not_keep_home_power_on(self):
        items = sample() + [
            {"type": "zigbee_connectivity", "owner": {"rid": "device-a"}, "status": "connectivity_issue"},
        ]
        view = hue.snapshot(items)
        self.assertFalse(view["on"])
        self.assertFalse(view["groups"][0]["on"])
        self.assertFalse(next(light for light in view["lights"] if light["name"] == "Desk")["reachable"])
        self.assertTrue(next(light for light in view["lights"] if light["name"] == "Ceiling")["reachable"])

    @patch("hue.time.sleep")
    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request")
    def test_group_color_only_targets_color_capable_members(self, request, resource_id, sleep):
        request.side_effect = lambda config, method, path, body=None, conn=None: (
            {"data": sample()} if method == "GET" else {"data": []})
        hue.control({"ip": "192.168.1.2", "key": "key", "fingerprint": "x"},
                    "group", "room-a", "color", "#ff0000")
        writes = [c for c in request.call_args_list if c.args[1] == "PUT"]
        self.assertEqual(len(writes), 1)
        self.assertTrue(writes[0].args[2].endswith("/light/light-a"))
        self.assertEqual(writes[0].args[3]["dimming"]["brightness"], 100)

    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request")
    def test_color_room_with_only_color_lights_uses_grouped_write(self, request, resource_id):
        items = [item for item in sample() if item.get("id") != "light-b"]
        request.side_effect = lambda config, method, path, body=None, conn=None: (
            {"data": items} if method == "GET" else {"data": []})
        hue.control({"ip": "192.168.1.2", "key": "key", "fingerprint": "x"},
                    "group", "room-a", "color", "#ff0000")
        writes = [c for c in request.call_args_list if c.args[1] == "PUT"]
        self.assertEqual(len(writes), 1)
        self.assertTrue(writes[0].args[2].endswith("/grouped_light/group-room"))
        self.assertEqual(writes[0].args[3]["color"]["xy"], hue.rgb_xy("#ff0000"))
        self.assertEqual(writes[0].args[3]["dimming"]["brightness"], 100)

    def test_color_and_brightness_validation(self):
        with self.assertRaises(hue.HueError):
            hue.rgb_xy("#not-a-color")
        with self.assertRaises(hue.HueError):
            hue.rgb_xy("#000000")
        self.assertGreater(hue.rgb_xy("#ff0000")["x"], 0.6)
        self.assertEqual(hue.color_brightness("#800000"), 50.2)
        self.assertEqual(hue.color_brightness("#010000"), 1)

    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request")
    def test_all_uses_home_service_and_room_uses_group_service(self, request, resource_id):
        request.side_effect = lambda config, method, path, body=None, conn=None: (
            {"data": sample()} if method == "GET" else {"data": []})
        config = {"ip": "192.168.1.2", "key": "key", "fingerprint": "x"}
        hue.control(config, "all", "home", "on", "false")
        hue.control(config, "group", "room-a", "brightness", "42")
        writes = [c for c in request.call_args_list if c.args[1] == "PUT"]
        self.assertTrue(writes[0].args[2].endswith("/grouped_light/group-home"))
        self.assertEqual(writes[0].args[3], {"on": {"on": False}})
        self.assertTrue(writes[1].args[2].endswith("/grouped_light/group-room"))
        self.assertEqual(writes[1].args[3]["dimming"]["brightness"], 42)

    @patch("hue.save")
    @patch("hue.resources", side_effect=hue.HueAuthError("HTTP 403"))
    @patch("hue.load")
    def test_rejected_access_does_not_delete_application_key(self, load, resources, save):
        config = {"ip": "192.168.1.2", "key": "existing-key", "fingerprint": "pin"}
        load.return_value = config
        result = hue.main(["status"])
        self.assertTrue(result["authError"])
        self.assertTrue(result["trusted"])
        self.assertFalse(result["paired"])
        self.assertEqual(config["key"], "existing-key")
        save.assert_not_called()

    @patch("hue.resources")
    @patch("hue.load", return_value={"ip": "192.168.1.2", "key": "key", "fingerprint": "pin"})
    def test_status_marks_network_failure_offline(self, load, resources):
        resources.side_effect = TimeoutError("timed out")
        result = hue.main(["status"])
        self.assertTrue(result["paired"])
        self.assertTrue(result["offline"])
        self.assertNotIn("certificateChanged", result)

    @patch("hue.save")
    @patch("hue.fingerprint")
    @patch("hue.resources", side_effect=hue.HueCertificateError("certificate changed"))
    @patch("hue.load")
    def test_changed_certificate_requires_confirmed_trust_before_pairing(self, load, resources, fingerprint, save):
        ip = "192.168.1.2"
        config = {"ip": ip, "key": "existing-key", "fingerprint": "a" * 64}
        load.return_value = config
        fingerprint.return_value = "b" * 64

        result = hue.main(["status"])
        self.assertTrue(result["certificateChanged"])
        self.assertFalse(result["paired"])
        self.assertFalse(result["trusted"])
        self.assertEqual(result["ip"], ip)
        fingerprint.assert_not_called()
        save.assert_not_called()

        candidate = hue.main(["probe", ip])
        self.assertEqual(candidate, {"ip": ip, "fingerprint": "b" * 64})
        save.assert_not_called()

        fingerprint.return_value = "c" * 64
        with self.assertRaisesRegex(hue.HueError, "changed since it was checked"):
            hue.main(["trust", ip, candidate["fingerprint"]])
        save.assert_not_called()

        fingerprint.return_value = candidate["fingerprint"]
        result = hue.main(["trust", ip, candidate["fingerprint"]])
        self.assertEqual(result, {"trusted": True, "paired": False})
        save.assert_called_once_with({"ip": ip, "fingerprint": candidate["fingerprint"], "key": ""})

    @patch("hue.PinnedConnection")
    def test_pairing_request_does_not_send_old_application_key(self, connection):
        connection.return_value.getresponse.return_value.status = 200
        connection.return_value.getresponse.return_value.read.return_value = b'[{"success":{"username":"new-key"}}]'
        result = hue.request({"ip": "192.168.1.2", "key": "old-key", "fingerprint": "pin"},
                             "POST", "/api", {"devicetype": "omarchy_hue#laptop"})
        self.assertEqual(result[0]["success"]["username"], "new-key")
        self.assertNotIn("hue-application-key", connection.return_value.request.call_args.kwargs["headers"])

    @patch("hue.PinnedConnection")
    def test_http_access_denial_with_non_json_body_still_offers_repair(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 403
        response.read.return_value = b"Forbidden"
        with self.assertRaisesRegex(hue.HueAuthError, "HTTP 403"):
            hue.request({"ip": "192.168.1.2", "key": "key", "fingerprint": "pin"},
                        "GET", "/clip/v2/resource")

    @patch("hue.PinnedConnection")
    def test_bridge_communication_warning_identifies_light_by_id(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = (
            b'{"data":[],"errors":[{"description":"device (light) 00000000-0000-0000-0000-000000000001'
            b' has communication issues, command (.dimming.brightness) may not have effect"}]}'
        )
        with self.assertRaises(hue.HueLightError) as error:
            hue.request({"ip": "192.168.1.2", "key": "key", "fingerprint": "pin"},
                        "PUT", "/clip/v2/resource/grouped_light/group")
        self.assertEqual(error.exception.targets, {"00000000-0000-0000-0000-000000000001"})

    @patch("hue.urllib.request.urlopen")
    @patch("hue.subprocess.run")
    def test_discovery_ignores_invalid_records_and_deduplicates_local_results(self, run, online):
        run.return_value = SimpleNamespace(stdout="\n".join(
            "=;eth0;IPv4;Hue;_hue._tcp;local;hue.local;%s;443" % ip
            for ip in ("invalid", "192.168.1.2", "192.168.1.2", "192.168.1.3")
        ))
        self.assertEqual(hue.discover()["bridges"], [
            {"ip": "192.168.1.2", "id": "Hue"}, {"ip": "192.168.1.3", "id": "Hue"},
        ])
        online.assert_not_called()

    @patch("hue.urllib.request.urlopen")
    @patch("hue.subprocess.run", side_effect=FileNotFoundError)
    def test_online_discovery_skips_invalid_entries_and_bounds_response(self, run, online):
        response = online.return_value.__enter__.return_value
        response.read.return_value = b'[null, {"internalipaddress": "invalid"}, {"internalipaddress": "192.168.1.2"}]'
        self.assertEqual(hue.discover()["bridges"], [{"ip": "192.168.1.2", "id": ""}])
        response.read.assert_called_once_with(hue.MAX_DISCOVERY_BYTES + 1)
        response.read.return_value = b"x" * (hue.MAX_DISCOVERY_BYTES + 1)
        self.assertIn("error", hue.discover())

    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request", return_value={"data": []})
    @patch("hue.resources", side_effect=[sample(), TimeoutError("timed out")])
    def test_successful_put_is_reported_when_followup_get_fails(self, resources, request, resource_id):
        result = hue.control({"ip": "192.168.1.2", "key": "key", "fingerprint": "pin"},
                             "light", "light-a", "on", "true")
        self.assertTrue(result["applied"])
        self.assertNotIn("state", result)
        self.assertIn("accepted the change", result["warning"])
        self.assertEqual(request.call_count, 1)

    @patch("hue.time.sleep")
    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request")
    @patch("hue.resources")
    def test_partial_color_write_reports_accepted_lights(self, resources, request, resource_id, sleep):
        items = sample() + [{"type": "light", "id": "light-c", "owner": {"rid": "device-a"},
                             "on": {"on": True}, "color": {"xy": {"x": 0.4, "y": 0.3}}}]
        resources.return_value = items
        def write(config, method, path, payload, conn=None):
            if path.endswith("light-c"):
                raise TimeoutError("light unreachable")
            return {"data": []}
        request.side_effect = write
        result = hue.control({"ip": "192.168.1.2", "key": "key", "fingerprint": "pin"},
                             "group", "room-a", "color", "#ff0000")
        self.assertTrue(result["applied"])
        self.assertIn("1 of 2 lights", result["warning"])
        self.assertIn("light unreachable", result["warning"])

    @patch("hue.time.sleep")
    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request")
    @patch("hue.resources")
    def test_device_error_does_not_block_other_temperature_targets(self, resources, request, resource_id, sleep):
        items = self.temperature_sample()
        items[3]["color_temperature"] = items[2]["color_temperature"]
        resources.return_value = items

        def reject_ceiling(config, method, path, body=None, conn=None):
            if path.endswith("/light/light-b"):
                raise hue.HueError("Device communication issue")
            return {"data": []}

        request.side_effect = reject_ceiling
        result = hue.control({}, "group", "room-a", "temperature", "3000")
        self.assertIn("1 of 2 lights", result["warning"])
        self.assertIn("Ceiling failed", result["warning"])
        self.assertEqual(sorted(c.args[2] for c in request.call_args_list if c.args[1] == "PUT"),
                         ["/clip/v2/resource/light/light-a", "/clip/v2/resource/light/light-b"])

    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request", side_effect=hue.HueLightError({"light-a"}))
    @patch("hue.resources")
    def test_group_warning_refreshes_state_and_identifies_only_affected_lamp(self, resources, request, resource_id):
        items = sample()
        resources.return_value = items
        result = hue.control({}, "all", "home", "brightness", "35")
        request.assert_called_once()
        self.assertIn("/grouped_light/", request.call_args.args[2])
        self.assertEqual(result["lightIssues"], ["light-a"])
        self.assertNotIn("warning", result)
        self.assertTrue(result["state"]["paired"])

    @patch("hue.request")
    @patch("hue.resources")
    def test_switching_known_unreachable_lamp_sends_no_write(self, resources, request):
        resources.return_value = sample() + [
            {"type": "zigbee_connectivity", "owner": {"rid": "device-a"}, "status": "disconnected"},
        ]
        result = hue.control({}, "light", "light-a", "on", "false")
        self.assertEqual(result["lightIssues"], ["light-a"])
        self.assertTrue(result["state"]["paired"])
        request.assert_not_called()

    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request", return_value={"data": []})
    @patch("hue.resources")
    def test_quick_toggle_only_changes_power(self, resources, request, resource_id):
        resources.return_value = self.temperature_sample()
        hue.control({}, "light", "light-a", "on", "false")
        hue.control({}, "light", "light-a", "on", "true")
        self.assertEqual([call.args[3] for call in request.call_args_list],
                         [{"on": {"on": False}}, {"on": {"on": True}}])

    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request", return_value={"data": []})
    @patch("hue.resources")
    def test_white_presets_cycle_with_supported_limits_and_preserve_brightness(self, resources, request, resource_id):
        items = self.temperature_sample()
        ct = items[2]["color_temperature"]
        ct["mirek_valid"] = False
        resources.return_value = items
        for expected in (450, 345, 233, 200, 450):
            hue.control({}, "light", "light-a", "next_white", "")
            self.assertEqual(request.call_args.args[3], {"on": {"on": True}, "color_temperature": {"mirek": expected}})
            ct.update(mirek=expected, mirek_valid=True)

    @patch("hue.resource_id", side_effect=lambda value: value)
    @patch("hue.request", return_value={"data": []})
    @patch("hue.resources")
    def test_dimming_a_partly_lit_group_keeps_dark_lamps_off(self, resources, request, resource_id):
        items = sample()
        resources.return_value = items
        hue.control({}, "group", "room-a", "brightness", "30")
        self.assertEqual(request.call_args.args[3], {"dimming": {"brightness": 30.0}})
        items[2]["on"]["on"] = False
        hue.control({}, "group", "room-a", "brightness", "30")
        self.assertEqual(request.call_args.args[3], {"dimming": {"brightness": 30.0}, "on": {"on": True}})
        hue.control({}, "light", "light-b", "brightness", "30")
        self.assertEqual(request.call_args.args[3], {"dimming": {"brightness": 30.0}, "on": {"on": True}})

    @patch("hue.save")
    @patch("hue.fingerprint", return_value="a" * 64)
    @patch("hue.load", return_value={"ip": "192.168.1.2", "key": "existing-key", "fingerprint": "a" * 64})
    def test_same_bridge_on_a_new_address_keeps_its_key(self, load, fingerprint, save):
        result = hue.main(["trust", "192.168.1.9", "a" * 64])
        self.assertEqual(result, {"trusted": True, "paired": True})
        save.assert_called_once_with({"ip": "192.168.1.9", "fingerprint": "a" * 64, "key": "existing-key"})

    @patch("hue.save")
    @patch("hue.fingerprint", return_value="a" * 64)
    def test_broken_configuration_can_be_replaced_from_the_panel(self, fingerprint, save):
        config = Path(self.directory.name) / "hue.json"
        config.write_text("[]")
        config.chmod(0o600)
        with patch("hue.CONFIG", config):
            with self.assertRaisesRegex(hue.HueError, "invalid"):
                hue.load()
            self.assertEqual(hue.main(["probe", "192.168.1.2"])["fingerprint"], "a" * 64)
            self.assertEqual(hue.main(["trust", "192.168.1.2", "a" * 64]), {"trusted": True, "paired": False})

    @patch("hue.PinnedConnection")
    def test_http_errors_show_bridge_descriptions(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 403
        response.read.return_value = b'{"errors":[{"description":"unauthorized user"}]}'
        with self.assertRaises(hue.HueAuthError) as caught:
            hue.request({"ip": "192.168.1.2", "key": "k", "fingerprint": "pin"}, "GET", "/clip/v2/resource")
        self.assertEqual(str(caught.exception), "Bridge returned HTTP 403. unauthorized user")

    @patch("hue.request", return_value={"data": {"unexpected": "object"}})
    def test_invalid_resource_list_is_not_treated_as_empty_bridge(self, request):
        with self.assertRaisesRegex(hue.HueError, "invalid resource list"):
            hue.resources({"ip": "192.168.1.2", "key": "key", "fingerprint": "pin"})


if __name__ == "__main__":
    unittest.main()
