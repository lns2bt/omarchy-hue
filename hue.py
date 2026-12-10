#!/usr/bin/env python3
"""Local Hue CLIP v2 adapter for the Omarchy Hue bar widget (JSON on stdout)."""

import fcntl
import hashlib
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request


CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "omarchy" / "hue.json"
FAVORITES = CONFIG.with_name("hue-favorites.json")
CINEMA = CONFIG.with_name("hue-cinema.json")
PREFS = CONFIG.with_name("hue-prefs.json")
SLEEP = CONFIG.with_name("hue-sleep.json")
FADE_CHOICES = (0, 1000, 3000)
SLEEP_CHOICES = (10, 30, 60)
NIGHTLIGHT_FADE_MS = 2000
# Cinema fades at least this long, so lamps reached a few ms apart change as one.
CINEMA_FADE_MS = 1000
# Waits before resending a light command the bridge refused with HTTP 429.
RATE_LIMIT_RETRIES = (0.1, 0.2, 0.4, 0.8)
WATCH_IDLE_SECONDS = 300
MAX_EVENT_LINE = 1024 * 1024
# Bridge events that change what the panel shows; sensors and buttons do not.
WATCHED_TYPES = {"light", "grouped_light", "scene", "room", "zone", "device",
                 "zigbee_connectivity", "bridge_home"}
CINEMA_OFF_NAMES = {"couch", "bar", "kueche"}
CINEMA_COLOR = "#800000"
WHITE_PRESETS = (2200, 2900, 4300, 6500)
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_DISCOVERY_BYTES = 64 * 1024
MAX_DISCOVERED_BRIDGES = 16
UUID_CHARS = set("0123456789abcdef-")
THEME_TARGET = re.compile(r"all:home|group:[0-9a-f-]{36}")
HEX_COLOR = re.compile(r"#[0-9a-f]{6}")
LIGHT_COMMUNICATION_ISSUE = re.compile(
    r"device \(light\) ([0-9a-f-]{36}) has communication issues\b", re.IGNORECASE
)


class HueError(Exception):
    pass


class HueAuthError(HueError):
    pass


class HueCertificateError(HueError):
    pass


class HueUnavailableError(HueError):
    pass


class HueRateLimitError(HueUnavailableError):
    pass


class HueLightError(HueError):
    def __init__(self, targets):
        super().__init__("Some lights could not be reached.")
        self.targets = targets


REQUEST_ERRORS = (HueError, OSError, http.client.HTTPException, json.JSONDecodeError)
BRIDGE_ERRORS = (HueAuthError, HueCertificateError, HueUnavailableError)


def address(value):
    try:
        ip = ipaddress.ip_address(value)
        if ip.version != 4 or not (ip.is_private or ip.is_link_local):
            raise ValueError()
        return str(ip)
    except ValueError as exc:
        raise HueError("Enter the bridge's local IPv4 address.") from exc


def load():
    try:
        if CONFIG.is_symlink() or CONFIG.stat().st_mode & 0o077:
            raise HueError("Hue configuration has insecure permissions (expected: 0600).")
        data = json.loads(CONFIG.read_text())
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        raise HueError("The Hue configuration could not be read. Connect the bridge again.") from exc
    if not isinstance(data, dict):
        raise HueError("The Hue configuration is invalid. Connect the bridge again.")
    return data


def save(data, destination=CONFIG):
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".hue-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w") as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump(data, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(path, destination)
    finally:
        if os.path.exists(path):
            os.unlink(path)


def fingerprint(ip):
    # Hue's local bridge certificate is self-signed. Trust on explicit first use,
    # then pin its SHA-256 fingerprint for all API calls.
    context = ssl._create_unverified_context()
    with socket.create_connection((address(ip), 443), timeout=4) as raw:
        with context.wrap_socket(raw, server_hostname=ip) as tls:
            return hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()


class PinnedConnection(http.client.HTTPSConnection):
    def __init__(self, ip, expected):
        super().__init__(ip, timeout=5, context=ssl._create_unverified_context())
        self.expected = expected

    def connect(self):
        super().connect()
        actual = hashlib.sha256(self.sock.getpeercert(binary_form=True)).hexdigest()
        if actual != self.expected:
            self.close()
            raise HueCertificateError("The bridge certificate has changed. Please trust the bridge again.")


def open_connection(config):
    conn = PinnedConnection(address(config["ip"]), config["fingerprint"])
    conn.connect()
    return conn


def request(config, method, path, body=None, conn=None):
    """One HTTPS call. A caller's open connection is reused and kept open."""
    shared = conn is not None
    if not shared:
        conn = PinnedConnection(address(config["ip"]), config["fingerprint"])
    finished = False
    headers = {"Accept": "application/json"}
    if config.get("key") and path != "/api":
        headers["hue-application-key"] = config["key"]
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = conn.getresponse()
        raw = response.read(MAX_RESPONSE_BYTES + 1)
        finished = response.isclosed()
        if len(raw) > MAX_RESPONSE_BYTES:
            raise HueError("The bridge response is too large.")
        try:
            result = json.loads(raw) if raw else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            if response.status < 400:
                raise HueError("The bridge returned invalid JSON.")
            result = {}
        if response.status >= 400:
            errors = result.get("errors", "") if isinstance(result, dict) else result
            errors = "; ".join(str(error.get("description", error) if isinstance(error, dict) else error)
                               for error in (errors if isinstance(errors, list) else [errors]) if error)
            if response.status in (401, 403):
                error_type = HueAuthError
            elif response.status == 429:
                error_type = HueRateLimitError
            elif response.status >= 500:
                error_type = HueUnavailableError
            else:
                error_type = HueError
            raise error_type(("Bridge returned HTTP %d. %s" % (response.status, errors)).strip())
        if isinstance(result, dict) and result.get("errors"):
            errors = result["errors"]
            descriptions = [str(error.get("description", error) if isinstance(error, dict) else error)
                            for error in (errors if isinstance(errors, list) else [errors])]
            issues = [LIGHT_COMMUNICATION_ISSUE.search(description) for description in descriptions]
            if all(issues):
                raise HueLightError({issue[1].lower() for issue in issues})
            raise HueError(next(description for description, issue in zip(descriptions, issues) if not issue))
        return result
    finally:
        # A shared connection stays open for the next call once its response was
        # read in full; otherwise http.client reconnects (and re-pins) by itself.
        if not shared or not finished:
            conn.close()


def paired(config):
    if not config.get("ip") or not config.get("fingerprint"):
        raise HueError("Connect a bridge first.")
    if not config.get("key"):
        raise HueError("Press the bridge button and pair first.")


def resources(config):
    paired(config)
    result = request(config, "GET", "/clip/v2/resource")
    if (not isinstance(result, dict) or not isinstance(result.get("data"), list)
            or any(not isinstance(item, dict) for item in result["data"])):
        raise HueError("The bridge returned an invalid resource list.")
    return result["data"]


def ref(services, kind):
    return next((item["rid"] for item in services if item.get("rtype") == kind), None)


def members(group, lights, owners):
    children = group.get("children", [])
    devices = {item["rid"] for item in children if item.get("rtype") == "device"}
    services = {item["rid"] for item in children if item.get("rtype") == "light"}
    return [light for light in lights if light["id"] in services or owners.get(light["id"]) in devices]


def xy_hex(xy, brightness):
    """Approximate display RGB from Hue xy; HSV value follows Hue brightness."""
    if not xy or not isinstance(xy.get("x"), (int, float)) or not isinstance(xy.get("y"), (int, float)):
        return None
    x, y = xy["x"], xy["y"]
    if not (math.isfinite(x) and math.isfinite(y) and 0 < y <= 1 and 0 <= x <= 1):
        return None
    X, Y, Z = x / y, 1, (1 - x - y) / y
    rgb = [max(0, X * 1.656492 - Y * 0.354851 - Z * 0.255038),
           max(0, -X * 0.707196 + Y * 1.655397 + Z * 0.036152),
           max(0, X * 0.051713 - Y * 0.121364 + Z * 1.011530)]
    peak = max(rgb)
    if peak <= 0:
        return None
    value = max(0.01, min(1, (brightness if brightness is not None else 100) / 100))
    linear_value = value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
    rgb = [c / peak * linear_value for c in rgb]
    rgb = [12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in rgb]
    return "#" + "".join("%02x" % round(c * 255) for c in rgb)


def temperature_xy(mirek):
    """Planckian approximation, sufficient for a white-mode picker preview."""
    kelvin = max(1667, min(25000, 1_000_000 / mirek))
    if kelvin <= 4000:
        x = -0.2661239e9 / kelvin ** 3 - 0.2343589e6 / kelvin ** 2 + 0.8776956e3 / kelvin + 0.179910
    else:
        x = -3.0258469e9 / kelvin ** 3 + 2.1070379e6 / kelvin ** 2 + 0.2226347e3 / kelvin + 0.240390
    if kelvin <= 2222:
        y = -1.1063814 * x ** 3 - 1.34811020 * x ** 2 + 2.18555832 * x - 0.20219683
    elif kelvin <= 4000:
        y = -0.9549476 * x ** 3 - 1.37418593 * x ** 2 + 2.09137015 * x - 0.16748867
    else:
        y = 3.0817580 * x ** 3 - 5.87338670 * x ** 2 + 3.75112997 * x - 0.37001483
    return {"x": x, "y": y}


def appearance(lights):
    colored = [l for l in lights if l["color"]]
    reference = colored[0] if colored else None
    mixed = any(l["colorHex"] is None or reference["colorHex"] is None
                or l["whiteMode"] != reference["whiteMode"]
                or any(abs(int(l["colorHex"][i:i+2], 16) - int(reference["colorHex"][i:i+2], 16)) > 4
                       for i in (1, 3, 5)) for l in colored) if reference else False
    warm = [l for l in lights if l["temperature"]]
    current = [l["mirek"] for l in warm]
    temperatures = [v for v in current if v is not None]
    mixed_temperature = bool(temperatures) and (len(temperatures) != len(current)
                                               or max(temperatures) - min(temperatures) > 2)
    return {"colorHex": reference["colorHex"] if reference and not mixed else None,
            "mixedColor": mixed, "whiteMode": bool(reference and reference["whiteMode"] and not mixed),
            "temperature": bool(warm), "mirek": temperatures[0] if temperatures and not mixed_temperature else None,
            "mixedTemperature": mixed_temperature,
            "mirekMin": min((l["mirekMin"] for l in warm), default=153),
            "mirekMax": max((l["mirekMax"] for l in warm), default=500),
            # Distinct colors of the lit lamps, for a mixed-color preview.
            "swatches": list(dict.fromkeys(l["swatchHex"] for l in lights
                                           if l["on"] and l["reachable"] and l["swatchHex"]))[:6]}


def grouped_power(group, lights):
    # A disconnected lamp can keep its last 'on' value in grouped_light.
    if any(not light["reachable"] for light in lights):
        return any(light["reachable"] and light["on"] for light in lights)
    return group.get("on", {}).get("on", any(light["on"] for light in lights))


def label_lights(lights):
    used = set()
    for light in lights:
        words = re.findall(r"[^\W_]+", light["name"].upper()) or ["L"]
        if len(words) == 1:
            stem = words[0][:3]
        elif words[-1].isdecimal():
            stem = words[0][0] + words[-1][-2:]
        else:
            stem = "".join(word[0] for word in words[:3])
        label = stem
        suffix = 2
        while label in used:
            digits = str(suffix)
            label = stem[:max(0, 3 - len(digits))] + digits
            suffix += 1
        light["shortName"] = label
        used.add(label)


def snapshot(items):
    by_type = {}
    for item in items:
        by_type.setdefault(item.get("type"), []).append(item)
    devices = {item["id"]: item for item in by_type.get("device", [])}
    grouped = {item["id"]: item for item in by_type.get("grouped_light", [])}
    connectivity = {item.get("owner", {}).get("rid"): item.get("status")
                    for item in by_type.get("zigbee_connectivity", [])}
    lights = []
    owners = {}
    for light in by_type.get("light", []):
        owners[light["id"]] = light.get("owner", {}).get("rid")
        owner = devices.get(owners[light["id"]], {})
        ct = light.get("color_temperature", {})
        schema = ct.get("mirek_schema", {})
        mirek = ct.get("mirek") if ct.get("mirek_valid") and ct.get("mirek") else None
        xy = temperature_xy(mirek) if mirek else light.get("color", {}).get("xy")
        name = owner.get("metadata", {}).get("name") or light.get("metadata", {}).get("name") or "Light"
        brightness = light.get("dimming", {}).get("brightness")
        status = connectivity.get(owners[light["id"]])
        lights.append({"id": light["id"], "name": str(name)[:128],
                       "on": light.get("on", {}).get("on", False),
                       "reachable": status not in ("disconnected", "connectivity_issue", "unidirectional_incoming"),
                       "brightness": brightness,
                       "color": "color" in light, "xy": light.get("color", {}).get("xy"),
                       "gamut": light.get("color", {}).get("gamut"),
                       "colorHex": xy_hex(xy, brightness),
                       "swatchHex": xy_hex(xy, max(35, brightness if brightness is not None else 100)),
                       "whiteMode": mirek is not None, "temperature": "color_temperature" in light,
                       "mirek": mirek, "mirekMin": schema.get("mirek_minimum", 153),
                       "mirekMax": schema.get("mirek_maximum", 500)})
    lights.sort(key=lambda x: (x["name"].casefold(), x["id"]))
    label_lights(lights)
    groups = []
    for kind, label in (("room", "Room"), ("zone", "Zone")):
        for group in by_type.get(kind, []):
            service = ref(group.get("services", []), "grouped_light")
            if service:
                relevant = members(group, lights, owners)
                state = grouped.get(service, {})
                name = group.get("metadata", {}).get("name") or label
                groups.append({"id": group["id"], "name": str(name)[:128],
                               "kind": label, "service": service, "color": any(l["color"] for l in relevant),
                               "on": grouped_power(state, relevant),
                               "brightness": state.get("dimming", {}).get("brightness"), **appearance(relevant)})
    groups.sort(key=lambda x: (x["kind"], x["name"].casefold()))
    homes = by_type.get("bridge_home", [])
    home_service = ref(homes[0].get("services", []), "grouped_light") if homes else None
    home_state = grouped.get(home_service, {})
    bridge_id = next((b.get("bridge_id") for b in by_type.get("bridge", []) if b.get("bridge_id")), None)
    group_map = {g["id"]: g for g in groups}
    scenes = []
    for scene in by_type.get("scene", []):
        group_id = scene.get("group", {}).get("rid")
        if group_id not in group_map:
            continue
        name = scene.get("metadata", {}).get("name") or "Scene"
        scenes.append({"id": scene["id"], "name": str(name)[:128],
                       "group": group_id, "groupName": group_map[group_id]["name"],
                       "active": scene.get("status", {}).get("active", "inactive")})
    scenes.sort(key=lambda s: (s["groupName"].casefold(), s["name"].casefold()))
    favorites_error = ""
    try:
        favorites = favorite_entries(bridge_id)
    except HueError as exc:
        favorites = []
        favorites_error = str(exc)
    return {"lights": lights, "groups": groups, "scenes": scenes, "bridgeId": bridge_id,
            "favorites": favorites, "favoritesError": favorites_error, "home": home_service,
            "cinema": cinema_status(bridge_id, lights), "prefs": prefs(),
            "sleep": sleep_status(bridge_id, lights),
            "on": grouped_power(home_state, lights),
            "brightness": home_state.get("dimming", {}).get("brightness"),
            "color": any(light["color"] for light in lights), "paired": True, **appearance(lights)}


def cinema_store():
    try:
        with CINEMA.open("rb") as source:
            raw = source.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        raise HueError("The Cinema settings could not be read. Check hue-cinema.json.") from exc


def cinema_settings(entry, lights):
    off_lights = entry.get("offLights", [l["id"] for l in lights if l["name"].casefold() in CINEMA_OFF_NAMES])
    brightness = entry.get("brightness", 5)
    color = entry.get("color", CINEMA_COLOR)
    phase = entry.get("phase", "off")
    restore = entry.get("restore", {})
    if (not isinstance(off_lights, list) or not all(isinstance(value, str) for value in off_lights)
            or type(brightness) is not int or not 1 <= brightness <= 100 or not isinstance(color, str)
            or phase not in ("off", "applying", "active", "partial", "restoring")
            or not isinstance(restore, dict) or (phase == "off" and restore)
            or not all(isinstance(value, dict) for value in restore.values())):
        raise HueError("The Cinema settings are invalid. Check hue-cinema.json.")
    rgb_xy(color)
    return {"offLights": off_lights, "brightness": brightness, "color": color, "phase": phase}


def cinema_status(bridge_id, lights):
    if not bridge_id:
        return {"error": "The bridge did not provide its identity."}
    try:
        settings = cinema_settings(cinema_store().get(bridge_id, {}), lights)
        if settings["phase"] == "restoring":
            settings["phase"] = "off"
        return settings
    except (HueError, AttributeError, TypeError) as exc:
        return {"error": str(exc) if isinstance(exc, HueError) else "The Cinema settings are invalid."}


def light_settings(light):
    settings = {"on": {"on": light["on"]}}
    if light["brightness"] is not None:
        settings["dimming"] = {"brightness": light["brightness"] or 1}
    if light["mirek"] is not None:
        settings["color_temperature"] = {"mirek": light["mirek"]}
    elif light["xy"] is not None:
        settings["color"] = {"xy": light["xy"]}
    return settings


def light_changes(light, desired):
    current = light_settings(light)
    changes = {field: value for field, value in desired.items() if current.get(field) != value}
    if "dimming" in changes and "dimming" in current:
        # Hue rounds brightness to hardware steps (e.g. 5% becomes 5.14%).
        if abs(changes["dimming"]["brightness"] - current["dimming"]["brightness"]) <= 0.25:
            del changes["dimming"]
    if "color" in changes and "color" in current:
        # Bridge xy reports may have fewer decimal places than the command.
        if all(abs(changes["color"]["xy"][axis] - current["color"]["xy"][axis]) <= 0.0002 for axis in ("x", "y")):
            del changes["color"]
    return changes


def clip_xy(xy, gamut):
    """Map xy outside the bulb's gamut to the nearest point on its boundary."""
    if not isinstance(gamut, dict):
        return xy
    corners = [gamut.get(key, {}) for key in ("red", "green", "blue")]
    if not all(isinstance(point, dict) and all(isinstance(point.get(axis), (int, float))
               and 0 <= point[axis] <= 1 for axis in ("x", "y")) for point in corners):
        return xy
    edges = list(zip(corners, corners[1:] + corners[:1]))
    signs = []
    closest = []
    for start, end in edges:
        dx, dy = end["x"] - start["x"], end["y"] - start["y"]
        length = dx * dx + dy * dy
        if not length:
            return xy
        x, y = xy["x"] - start["x"], xy["y"] - start["y"]
        signs.append(dx * y - dy * x)
        fraction = max(0, min(1, (x * dx + y * dy) / length))
        closest.append({"x": start["x"] + fraction * dx, "y": start["y"] + fraction * dy})
    if min(signs) >= 0 or max(signs) <= 0:
        return xy
    point = min(closest, key=lambda p: (p["x"] - xy["x"]) ** 2 + (p["y"] - xy["y"]) ** 2)
    return {axis: round(value, 5) for axis, value in point.items()}


def cinema(config, action, args):
    # Each helper invocation is a separate process. Serialize Cinema operations
    # across widget instances, including the snapshot and every recovery write.
    CINEMA.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = os.open(CINEMA.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise HueError("Another Cinema operation is in progress.") from exc
        return update_cinema(config, action, args)
    finally:
        os.close(lock)


def update_cinema(config, action, args):
    view = snapshot(resources(config))
    bridge_id = view["bridgeId"]
    if not bridge_id or view["cinema"].get("error"):
        raise HueError(view["cinema"]["error"])
    store = cinema_store()
    entry = store.setdefault(bridge_id, {})
    lights = {light["id"]: light for light in view["lights"]}
    settings = cinema_settings(entry, view["lights"])
    phase = settings["phase"]
    if action == "save":
        if phase == "active":
            raise HueError("Restore the lighting before editing Cinema settings.")
        brightness, *off_lights = args
        if not brightness.isdecimal() or len(brightness) > 3 or not 1 <= int(brightness) <= 100:
            raise HueError("Cinema brightness must be between 1 and 100.")
        color = settings["color"]
        if off_lights and off_lights[0] == "--color":
            if len(off_lights) < 2:
                raise HueError("Enter a Cinema color in #RRGGBB format.")
            _, color, *off_lights = off_lights
            rgb_xy(color)
        if any(target not in lights for target in off_lights):
            raise HueError("A selected light is no longer on the bridge.")
        if phase == "restoring":
            entry.pop("restore", None)
            entry.pop("phase")
        entry.update(brightness=int(brightness), color=color.lower(), offLights=list(dict.fromkeys(off_lights)))
        save(store, CINEMA)
        view["cinema"] = cinema_settings(entry, view["lights"])
        return {"state": view}

    restoring = action == "restore"
    light_issues = set()
    if restoring:
        if phase == "off":
            return {"state": view}
        changes = entry.get("restore", {}).copy()
        entry["phase"] = "restoring"
    else:
        if phase == "active":
            return {"state": view}
        off_lights = set(settings["offLights"])
        xy = rgb_xy(settings["color"])
        changes = {}
        # Prioritize the lights that would otherwise shine toward the screen.
        for target, light in sorted(lights.items(), key=lambda item: item[0] not in off_lights):
            if target in off_lights:
                changes[target] = {"on": {"on": False}}
            elif light["brightness"] is not None:
                changes[target] = {"on": {"on": True}, "dimming": {"brightness": settings["brightness"]}}
                if light["color"] and (light["xy"] is not None or light["mirek"] is not None):
                    changes[target]["color"] = {"xy": clip_xy(xy, light["gamut"])}
        if not changes:
            raise HueError("There are no lights configured for Cinema.")
        light_issues = {target for target in changes if not lights[target]["reachable"]}
        changes = {target: desired for target, desired in changes.items() if target not in light_issues}
        if not changes:
            return {"state": view, "lightIssues": sorted(light_issues)}
        # A retry keeps the original baseline. A start after a restore uses
        # today's lighting and supersedes any leftover restore from older versions.
        original = entry.get("restore", {}) if phase in ("applying", "partial") else {}
        entry["restore"] = {target: light_settings(lights[target]) for target in changes} | original
        entry["phase"] = "applying"
    save(store, CINEMA)

    uncertain = {}
    confirmed = set()
    bridge_interrupted = False
    fade = max(prefs()["fadeMs"], CINEMA_FADE_MS)
    writes = []
    for target, desired in changes.items():
        light = lights.get(target)
        if not light or not light["reachable"]:
            light_issues.add(target)
            continue
        payload = light_changes(light, desired)
        if payload:
            writes.append((target, "/clip/v2/resource/light/" + resource_id(target), with_fade(payload, fade)))
        else:
            confirmed.add(target)
    # Every lamp gets its command at the same moment, so the room changes as one.
    for target, error in write_lights(config, writes).items():
        if error is None:
            confirmed.add(target)
        elif isinstance(error, HueLightError):
            light_issues.add(target)
        else:
            uncertain[target] = lights[target]["name"]
            if isinstance(error, BRIDGE_ERRORS):
                bridge_interrupted = True
    if restoring:
        entry["restore"] = {}
        save(store, CINEMA)

    if uncertain:
        # A bridge can report a per-light communication warning even when the
        # command took effect. Reconcile those writes before declaring failure.
        try:
            reported = snapshot(resources(config))["lights"]
        except REQUEST_ERRORS:
            reported = []
            bridge_interrupted = True
        for light in reported:
            target = light["id"]
            if target in uncertain and light["reachable"] and not light_changes(light, changes[target]):
                uncertain.pop(target)
                confirmed.add(target)
    if restoring:
        # A best-effort restore ends here. A later reconnect must not replay it.
        entry.pop("restore", None)
        entry.pop("phase", None)
    else:
        entry["phase"] = "active" if confirmed and not bridge_interrupted else "partial"
        forget_sleep(changes)
    save(store, CINEMA)
    warning = ""
    if bridge_interrupted:
        warning = "The bridge stopped responding before all lights were updated."
    elif uncertain:
        warning = "Could not confirm the update for %s." % ", ".join(uncertain.values())
    result = after_write(config, warning, light_issues)
    # The local journal remains authoritative if the bridge stopped responding.
    if "state" not in result:
        result["cinema"] = cinema_settings(entry, view["lights"])
    return result


def favorite_store():
    try:
        with FAVORITES.open("rb") as source:
            raw = source.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError()
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("bridges", {}), dict):
            raise ValueError()
        return data
    except FileNotFoundError:
        return {"bridges": {}}
    except (ValueError, OSError) as exc:
        raise HueError("Could not read favorites. Check hue-favorites.json.") from exc


def favorite_entries(bridge_id):
    if not bridge_id:
        return []
    entries = favorite_store().get("bridges", {}).get(bridge_id, [])
    if not isinstance(entries, list) or any(not isinstance(e, dict) or e.get("kind") not in ("group", "scene")
                                           or not isinstance(e.get("id"), str) for e in entries):
        raise HueError("Invalid favorites for this bridge.")
    return entries


def favorite(config, kind, target, enabled):
    view = snapshot(resources(config))
    if view["favoritesError"]:
        raise HueError(view["favoritesError"])
    bridge_id = view["bridgeId"]
    if not bridge_id:
        raise HueError("The bridge did not provide its identity.")
    if kind not in ("group", "scene") or enabled not in ("true", "false"):
        raise HueError("Invalid favorite action.")
    collection = view["groups"] if kind == "group" else view["scenes"]
    if enabled == "true" and not any(x["id"] == target for x in collection):
        raise HueError("Favorite resource no longer exists.")
    store = favorite_store()
    entries = [e for e in favorite_entries(bridge_id) if not (e["kind"] == kind and e["id"] == target)]
    if enabled == "true":
        entries.append({"kind": kind, "id": target})
    store.setdefault("bridges", {})[bridge_id] = entries
    save(store, FAVORITES)
    view["favorites"] = entries
    return {"state": view}


def recall(config, target):
    view = snapshot(resources(config))
    if not any(s["id"] == target for s in view["scenes"]):
        raise HueError("Scene no longer exists on this bridge.")
    light_issues = set()
    recall_payload = {"action": "active"}
    fade = prefs()["fadeMs"]
    if fade:
        recall_payload["duration"] = fade
    try:
        request(config, "PUT", "/clip/v2/resource/scene/" + resource_id(target), {"recall": recall_payload})
    except HueLightError as exc:
        light_issues.update(exc.targets)
    forget_sleep(None)
    return after_write(config, light_issues=light_issues)


def after_write(config, warning="", light_issues=()):
    result = {"applied": True}
    if light_issues:
        result["lightIssues"] = sorted(light_issues)
    try:
        result["state"] = snapshot(resources(config))
    except (HueError, OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
        if light_issues:
            suffix = "Could not refresh the lighting state: %s" % exc
        else:
            suffix = "Bridge accepted the change, but its current state could not be read: %s" % exc
        warning = (warning + " " + suffix).strip()
    if warning:
        result["warning"] = warning
    return result


def rgb_xy(hex_color):
    if len(hex_color) != 7 or hex_color[0] != "#" or any(c not in "0123456789abcdefABCDEF" for c in hex_color[1:]):
        raise HueError("Invalid color. Use #RRGGBB.")
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    rgb = [((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92 for c in rgb]
    r, g, b = rgb
    x = r * 0.664511 + g * 0.154324 + b * 0.162028
    y = r * 0.283881 + g * 0.668433 + b * 0.047685
    z = r * 0.000088 + g * 0.072310 + b * 0.986039
    total = x + y + z
    if total <= 0:
        raise HueError("Black is not a light color; use the switch to turn lights off.")
    return {"x": round(x / total, 5), "y": round(y / total, 5)}


def color_brightness(hex_color):
    # RGB value in an HSV-style picker represents the light's brightness.
    # The CIE xy coordinate alone does not carry luminance information.
    return max(1, round(max(int(hex_color[i:i + 2], 16) for i in (1, 3, 5)) / 255 * 100, 1))


def resource_id(value):
    if len(value) != 36 or any(c not in UUID_CHARS for c in value.lower()):
        raise HueError("Invalid resource ID.")
    return value


def write_lights(config, writes):
    """Send one PUT per light back to back, so the lamps change together.

    writes: [(target, path, payload)]. A single kept-alive connection is opened
    (and its certificate checked) before the first command; the bridge handles
    requests one at a time anyway, so this reaches ten lamps in about 0.1 s,
    where a new connection per lamp took seconds. Returns {target: None or error}.
    """
    if not writes:
        return {}
    try:
        conn = open_connection(config)
    except REQUEST_ERRORS as exc:
        # Nothing was sent; report every write as failed, never half-sent.
        error = HueUnavailableError("The bridge could not be reached: %s" % exc)
        return {target: error for target, _, _ in writes}
    results = {}
    try:
        for target, path, payload in writes:
            for delay in RATE_LIMIT_RETRIES + (None,):
                try:
                    request(config, "PUT", path, payload, conn)
                    results[target] = None
                    break
                except HueRateLimitError as exc:
                    # The bridge refused the command outright, so a retry cannot repeat it.
                    results[target] = exc
                    if delay is None:
                        break
                    time.sleep(delay)
                except REQUEST_ERRORS as exc:
                    results[target] = exc
                    break
    finally:
        conn.close()
    return results


def write_each_light(config, lights, operation, payload_for, light_issues):
    results = write_lights(config, [(light["id"], "/clip/v2/resource/light/" + resource_id(light["id"]),
                                       payload_for(light)) for light in lights])
    accepted = 0
    failures = []
    for light in lights:
        error = results.get(light["id"])
        if error is None:
            accepted += 1
        elif isinstance(error, HueLightError):
            light_issues.add(light["id"])
        else:
            failures.append("%s failed: %s" % (light["name"], error))
    if not failures:
        return ""
    if not accepted:
        raise HueError("Could not set %s. %s" % (operation, failures[0]))
    return "%d of %d lights accepted the %s. %s" % (accepted, len(lights), operation, failures[0])


def clamp_mirek(light, kelvin):
    return max(light["mirekMin"], min(light["mirekMax"], round(1_000_000 / kelvin)))


def next_white_mirek(light):
    presets = list(dict.fromkeys(clamp_mirek(light, kelvin) for kelvin in WHITE_PRESETS))
    current = light["mirek"]
    if current is None:
        return presets[0]
    closest = min(range(len(presets)), key=lambda index: abs(presets[index] - current))
    return presets[(closest + 1) % len(presets)]


def control(config, kind, target, operation, value):
    items = resources(config)
    view = snapshot(items)
    if kind == "all":
        service = view["home"]
        affected = view["lights"]
    elif kind == "group":
        group = next((g for g in view["groups"] if g["id"] == target), None)
        if not group:
            raise HueError("Group not found.")
        service = group["service"]
        raw_group = next(x for x in items if x.get("id") == target)
        owners = {x["id"]: x.get("owner", {}).get("rid") for x in items if x.get("type") == "light"}
        affected = members(raw_group, view["lights"], owners)
    elif kind == "light":
        affected = [l for l in view["lights"] if l["id"] == target]
        if not affected:
            raise HueError("Light not found.")
        service = target
    else:
        raise HueError("Unknown control scope.")

    individual = False
    if operation == "temperature":
        try:
            kelvin = float(value)
            if not math.isfinite(kelvin) or not 1000 <= kelvin <= 10000:
                raise ValueError()
        except ValueError as exc:
            raise HueError("White temperature must be between 1000 and 10000 K.") from exc
        affected = [light for light in affected if light["temperature"]]
        if not affected:
            raise HueError("No temperature-capable lights in this selection.")
        individual = True

        def temperature_payload(light):
            return {"on": {"on": True}, "color_temperature": {"mirek": clamp_mirek(light, kelvin)}}

        payload_for = temperature_payload
    elif operation == "next_white" and kind == "light":
        if not affected[0]["temperature"]:
            raise HueError("This light does not support white temperature.")
        payload = {"on": {"on": True}, "color_temperature": {"mirek": next_white_mirek(affected[0])}}
    elif operation == "white_lit":
        # Night light: retune lamps already lit in white; never switch any on,
        # and leave colored lamps, Cinema and a running sleep fade alone.
        try:
            kelvin = float(value)
            if not math.isfinite(kelvin) or not 1000 <= kelvin <= 10000:
                raise ValueError()
        except ValueError as exc:
            raise HueError("White temperature must be between 1000 and 10000 K.") from exc
        if view["cinema"].get("phase") in ("applying", "active", "partial"):
            return {"state": view}
        fading = set(sleep_lights(view["bridgeId"]))
        affected = [light for light in affected if light["temperature"] and light["whiteMode"]
                    and light["on"] and light["reachable"] and light["id"] not in fading]
        if not affected:
            return {"state": view}
        individual = True
        payload_for = lambda light: {"color_temperature": {"mirek": clamp_mirek(light, kelvin)},
                                     "dynamics": {"duration": NIGHTLIGHT_FADE_MS}}
    elif operation in ("color", "tint", "theme"):
        colored = [l for l in affected if l["color"]]
        xy = rgb_xy(value)
        if operation == "theme":
            # Following the theme: remember the accent, and tint only lamps that
            # are lit, so a dark room does not light up when the theme changes.
            set_pref("themeAccent", value.lower())
            view["prefs"] = prefs()
            fading = set(sleep_lights(view["bridgeId"]))
            colored = [l for l in colored if l["on"] and l["reachable"] and l["id"] not in fading]
            if not colored or view["cinema"].get("phase") in ("applying", "active", "partial"):
                return {"state": view}
        elif not colored:
            raise HueError("No color-capable lights in this selection.")
        payload = {"on": {"on": True}, "color": {"xy": xy}}
        # A tint (the theme accent) keeps each lamp's brightness.
        if operation == "color":
            payload["dimming"] = {"brightness": color_brightness(value)}
        # Keep the bridge's fast grouped write when all members support color.
        individual = kind == "light" or not service or len(colored) != len(affected)
        affected = colored
        payload_for = lambda light: with_fade(payload)
    else:
        if not service:
            raise HueError("No group service is available on the bridge.")
        if operation == "on":
            payload = {"on": {"on": value == "true"}}
        elif operation == "brightness":
            try:
                brightness = float(value)
                if not math.isfinite(brightness) or not 1 <= brightness <= 100:
                    raise ValueError()
            except ValueError as exc:
                raise HueError("Brightness must be between 1 and 100.") from exc
            payload = {"dimming": {"brightness": brightness}, "on": {"on": True}}
            if kind != "light":
                affected = [light for light in affected if light["brightness"] is not None]
                # Dim what is lit; only a fully dark group is switched on.
                if any(light["on"] and light["reachable"] for light in affected):
                    del payload["on"]
        else:
            raise HueError("Unknown action.")

    light_issues = {light["id"] for light in affected if not light["reachable"]}
    reachable = [light for light in affected if light["reachable"]]
    if light_issues and not reachable:
        return {"state": view, "lightIssues": sorted(light_issues)}

    warning = ""
    if individual:
        if operation == "temperature":
            payload_for = (lambda write: lambda light: with_fade(write(light)))(payload_for)
        warning = write_each_light(config, reachable, operation, payload_for, light_issues)
    else:
        endpoint = "light" if kind == "light" else "grouped_light"
        try:
            request(config, "PUT", "/clip/v2/resource/%s/%s" % (endpoint, resource_id(service)), with_fade(payload))
        except HueLightError as exc:
            light_issues.update(exc.targets)
    if operation != "white_lit":
        forget_sleep(light["id"] for light in reachable)
    # The PUT was accepted by the bridge. A subsequent GET may fail even though
    # the lights changed; never report that as a failed write or blindly retry.
    return after_write(config, warning, light_issues)


def json_store(path, label):
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        raise HueError("Could not read %s. Check %s." % (label, path.name)) from exc


def prefs():
    """Panel preferences. A damaged file falls back to defaults, never blocks lighting."""
    try:
        data = json_store(PREFS, "preferences")
    except HueError:
        data = {}
    fade = data.get("fadeMs")
    theme = data.get("themeSync")
    accent = data.get("themeAccent")
    return {"fadeMs": fade if type(fade) is int and fade in FADE_CHOICES else 0,
            "followNightlight": data.get("followNightlight") is True,
            "themeSync": theme if isinstance(theme, str) and THEME_TARGET.fullmatch(theme) else "",
            "themeAccent": accent if isinstance(accent, str) and HEX_COLOR.fullmatch(accent) else ""}


def set_pref(key, value):
    data = json_store(PREFS, "preferences")
    if key == "fadeMs" and value.isdecimal() and int(value) in FADE_CHOICES:
        data[key] = int(value)
    elif key == "followNightlight" and value in ("true", "false"):
        data[key] = value == "true"
    elif key == "themeSync" and (value == "" or THEME_TARGET.fullmatch(value)):
        data[key] = value
    elif key == "themeAccent" and HEX_COLOR.fullmatch(value.lower()):
        data[key] = value.lower()
    else:
        raise HueError("Invalid preference.")
    save(data, PREFS)
    return {"prefs": prefs()}


def with_fade(payload, duration=None):
    duration = prefs()["fadeMs"] if duration is None else duration
    return dict(payload, dynamics={"duration": duration}) if duration else payload


def sleep_entry(bridge_id):
    try:
        entry = json_store(SLEEP, "the sleep timer")
    except HueError:
        return None
    if (entry.get("bridgeId") != bridge_id or not bridge_id or not isinstance(entry.get("restore"), dict)
            or not isinstance(entry.get("endsAt"), (int, float)) or entry["endsAt"] <= time.time()):
        return None
    return entry


def sleep_lights(bridge_id):
    entry = sleep_entry(bridge_id)
    return list(entry["restore"]) if entry else []


def sleep_status(bridge_id, lights):
    entry = sleep_entry(bridge_id)
    if not entry:
        return None
    return {"name": str(entry.get("name", ""))[:128], "endsAt": entry["endsAt"],
            "lights": [light["id"] for light in lights if light["id"] in entry["restore"]]}


def forget_sleep(targets):
    """A manual change to a fading lamp ends the sleep timer (None: always)."""
    try:
        entry = json_store(SLEEP, "the sleep timer")
    except HueError:
        entry = {"damaged": True}
    if not entry:
        return
    if targets is not None and not entry.get("damaged"):
        if not set(entry.get("restore", {})) & set(targets):
            return
    try:
        SLEEP.unlink()
    except FileNotFoundError:
        pass


def sleep(config, action, args):
    items = resources(config)
    view = snapshot(items)
    if action == "cancel":
        entry = sleep_entry(view["bridgeId"])
        forget_sleep(None)
        if not entry:
            return {"state": snapshot(resources(config))}
        lights = [light for light in view["lights"] if light["id"] in entry["restore"] and light["reachable"]]
        restore = entry["restore"]
        light_issues = set()
        warning = write_each_light(config, lights, "restore",
                                   lambda light: with_fade(restore[light["id"]]), light_issues) if lights else ""
        return after_write(config, warning, light_issues)

    kind, target, minutes = args
    if not minutes.isdecimal() or int(minutes) not in SLEEP_CHOICES:
        raise HueError("Choose a sleep timer of %s minutes." % ", ".join(map(str, SLEEP_CHOICES)))
    if kind == "all":
        service, name, affected = view["home"], "Entire home", view["lights"]
    elif kind == "group":
        group = next((g for g in view["groups"] if g["id"] == target), None)
        if not group:
            raise HueError("Group not found.")
        raw_group = next(x for x in items if x.get("id") == target)
        owners = {x["id"]: x.get("owner", {}).get("rid") for x in items if x.get("type") == "light"}
        service, name, affected = group["service"], group["name"], members(raw_group, view["lights"], owners)
    else:
        raise HueError("Unknown sleep scope.")
    if not service:
        raise HueError("No group service is available on the bridge.")
    lit = [light for light in affected if light["on"] and light["reachable"]]
    if not lit:
        raise HueError("Nothing is on in %s." % name)
    duration = int(minutes) * 60_000
    # The bridge runs the fade itself, so it finishes even if this computer sleeps.
    save({"bridgeId": view["bridgeId"], "name": name, "endsAt": time.time() + duration / 1000,
          "restore": {light["id"]: light_settings(light) for light in lit}}, SLEEP)
    light_issues = set()
    try:
        request(config, "PUT", "/clip/v2/resource/grouped_light/" + resource_id(service),
                {"on": {"on": False}, "dynamics": {"duration": duration}})
    except HueLightError as exc:
        light_issues.update(exc.targets)
    except REQUEST_ERRORS:
        forget_sleep(None)
        raise
    return after_write(config, light_issues=light_issues)


def relocate(config):
    """Follow the paired bridge to a new DHCP address, matched by its pinned certificate."""
    paired(config)
    for bridge in discover(online=False).get("bridges", []):
        if bridge["ip"] == config["ip"]:
            continue
        try:
            if fingerprint(bridge["ip"]) != config["fingerprint"]:
                continue
        except (OSError, HueError):
            continue
        save(dict(config, ip=bridge["ip"]))
        return {"relocated": True, "ip": bridge["ip"]}
    return {"relocated": False}


def emit(message):
    print(json.dumps(message), flush=True)


def changed_types(data):
    try:
        events = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return set()
    kinds = set()
    for event in events if isinstance(events, list) else []:
        for item in event.get("data", []) if isinstance(event, dict) else []:
            if isinstance(item, dict) and item.get("type") in WATCHED_TYPES:
                kinds.add(item["type"])
    return kinds


def watch(config):
    """Stream bridge changes as JSON lines until the bridge goes away."""
    paired(config)
    while True:
        conn = PinnedConnection(address(config["ip"]), config["fingerprint"])
        streaming = False
        try:
            conn.request("GET", "/eventstream/clip/v2",
                         headers={"Accept": "text/event-stream", "hue-application-key": config["key"]})
            response = conn.getresponse()
            if response.status in (401, 403):
                raise HueAuthError("Bridge returned HTTP %d." % response.status)
            if response.status >= 400:
                raise HueUnavailableError("Bridge returned HTTP %d." % response.status)
            conn.sock.settimeout(WATCH_IDLE_SECONDS)
            streaming = True
            emit({"connected": True})
            while True:
                line = response.readline(MAX_EVENT_LINE + 1)
                if not line:
                    break
                if len(line) > MAX_EVENT_LINE:
                    raise HueError("The bridge sent an oversized event.")
                if line.startswith(b"data:"):
                    kinds = changed_types(line[5:])
                    if kinds:
                        emit({"changed": sorted(kinds)})
        except TimeoutError:
            # Quiet for a while: reconnect, which also proves the bridge is still there.
            # A bridge that does not answer at all ends the watch instead.
            if not streaming:
                raise
        finally:
            conn.close()
        time.sleep(1)


def discovered_bridges(candidates):
    bridges = {}
    for candidate in candidates:
        try:
            ip = address(candidate.get("ip"))
        except HueError:
            continue
        bridges[ip] = {"ip": ip, "id": str(candidate.get("id", ""))[:128]}
        if len(bridges) == MAX_DISCOVERED_BRIDGES:
            break
    return list(bridges.values())


def discover(online=True):
    try:
        scan = subprocess.run(["avahi-browse", "-rtp", "_hue._tcp"],
                              capture_output=True, text=True, errors="replace", timeout=4, check=False)
        local = (line.split(";") for line in scan.stdout.splitlines())
        found = discovered_bridges({"ip": parts[7], "id": parts[3]} for parts in local
                                   if len(parts) >= 8 and parts[0] == "=" and parts[2] == "IPv4")
        if found:
            return {"bridges": found}
    except (OSError, subprocess.TimeoutExpired):
        pass
    if not online:
        return {"bridges": []}
    try:
        with urllib.request.urlopen("https://discovery.meethue.com/", timeout=4) as response:
            raw = response.read(MAX_DISCOVERY_BYTES + 1)
        if len(raw) <= MAX_DISCOVERY_BYTES:
            records = json.loads(raw)
            if isinstance(records, list):
                return {"bridges": discovered_bridges({"ip": item.get("internalipaddress"), "id": item.get("id", "")}
                                                       for item in records if isinstance(item, dict))}
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return {"bridges": [], "error": "Bridge not found. Enter its IP address manually."}


def trust(value, expected):
    ip = address(value)
    expected = expected.lower()
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise HueError("Invalid certificate fingerprint.")
    if fingerprint(ip) != expected:
        raise HueError("The certificate changed since it was checked.")
    try:
        config = load()
    except HueError:
        config = {}
    # The pinned certificate identifies the bridge, so its key survives a new
    # DHCP address. A different certificate always requires pairing again.
    key = config.get("key", "") if config.get("fingerprint") == expected else ""
    save({"ip": ip, "fingerprint": expected, "key": key})
    return {"trusted": True, "paired": bool(key)}


def main(args):
    command = args[0] if args else "status"
    if command == "discover":
        return discover()
    if command == "probe" and len(args) == 2:
        ip = address(args[1])
        return {"ip": ip, "fingerprint": fingerprint(ip)}
    if command == "trust" and len(args) == 3:
        return trust(args[1], args[2])
    if command == "prefs" and len(args) == 4 and args[1] == "set":
        return set_pref(args[2], args[3])
    config = load()
    if command == "cinema" and (
        len(args) == 2 and args[1] in ("start", "restore") or len(args) >= 3 and args[1] == "save"
    ):
        return cinema(config, args[1], args[2:])
    if command == "recall" and len(args) == 2:
        return recall(config, args[1])
    if command == "favorite" and len(args) == 4:
        return favorite(config, *args[1:])
    if command == "sleep" and (len(args) == 2 and args[1] == "cancel" or len(args) == 5 and args[1] == "start"):
        return sleep(config, args[1], args[2:])
    if command == "relocate" and len(args) == 1:
        return relocate(config)
    if command == "watch" and len(args) == 1:
        return watch(config)
    if command == "pair":
        if not config.get("fingerprint"):
            raise HueError("Trust the bridge first.")
        result = request(config, "POST", "/api", {"devicetype": "omarchy_hue#laptop"})
        if not isinstance(result, list) or not result:
            raise HueError("Unexpected pairing response from the bridge.")
        if "error" in result[0]:
            error = result[0]["error"]
            if error.get("type") == 101:
                return {"waiting": True, "message": "Press the button on the bridge."}
            raise HueError(error.get("description", "Pairing failed."))
        key = result[0].get("success", {}).get("username")
        if not key:
            raise HueError("The bridge did not return an application key.")
        config["key"] = key
        save(config)
        return {"paired": True}
    if command == "status":
        if not config.get("key"):
            return {"paired": False, "trusted": bool(config.get("fingerprint")), "ip": config.get("ip", "")}
        try:
            return dict(snapshot(resources(config)), ip=config["ip"])
        except HueCertificateError as exc:
            return {"paired": False, "trusted": False, "ip": config["ip"],
                    "certificateChanged": True, "message": str(exc)}
        except HueAuthError as exc:
            # A 403 can also mean insufficient permission or a temporary
            # bridge condition. Keep the key; manual re-pairing replaces it.
            return {"paired": False, "trusted": True, "ip": config["ip"],
                    "authError": True,
                    "message": "Bridge rejected access (%s). Your key was kept. Retry or pair again." % exc}
        except (HueError, OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
            return {"paired": True, "offline": True, "ip": config["ip"],
                    "message": "Bridge unavailable: %s" % exc}
    if command == "set" and len(args) == 5:
        return control(config, *args[1:])
    raise HueError("Invalid Hue command.")


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1:]), ensure_ascii=False))
    except (HueError, OSError, ssl.SSLError, json.JSONDecodeError, KeyError, ValueError, http.client.HTTPException) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        sys.exit(1)
