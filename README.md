# Hue for Omarchy

[![Checks](https://github.com/lns2bt/omarchy-hue/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/lns2bt/omarchy-hue/actions/workflows/checks.yml) [![MIT license](https://img.shields.io/badge/license-MIT-9584d1)](LICENSE)

![Philips Hue, right in the bar. The Omarchy panel shows a whole-home dimmer, a Cinema shortcut, and two columns of glowing lamp controls.](docs/images/hero.png)

A native [Omarchy](https://omarchy.org/) bar plugin for Philips Hue. It follows your shell theme and controls your Hue Bridge over the local network using the Hue v2 API. No Hue account or Python packages required.

## Get started

From a terminal in your Omarchy session:

```sh
omarchy plugin add https://github.com/lns2bt/omarchy-hue.git --enable --yes
```

You’ll need the Quickshell-based `omarchy-shell`, Python 3.11 or newer, and a Hue Bridge on the same local network. Hue Bridge Pro is supported.

1. Click the **lightbulb** in the bar. Choose **Discover**, or enter the bridge’s local IPv4 address and select **Connect**.
2. Review the displayed SHA-256 certificate fingerprint, then select **Trust bridge**.
3. Press the physical button on your Hue Bridge and select **Press button & pair**.

## A quick tour

| Quick lights | Cinema |
| :---: | :---: |
| ![All tab with a brightness slider and a two-column grid of individual lamps](docs/images/quick-lights.png) | ![Cinema tab with its ambient brightness slider, color picker, and lights-to-turn-off section](docs/images/cinema.png) |
| Dim the whole home or tap an individual lamp. | Pick the ambient color and which lights go dark. |

*Screenshots show the shipped panel with a demo bridge.*

- **All:** Switch or dim the whole home. The two-column **Quick lights** grid shows each lamp’s current color. Left-click a square to toggle its power; right-click to cycle through four white presets on supported lamps. Hover for the full lamp name.
- **Groups and Lights:** Control rooms, zones, or individual lamps. The color picker accepts HEX values, and the white-temperature slider preserves brightness.
- **Scenes and favorites:** Recall existing Hue scenes. Star a scene or group to pin it under **Favorites** on **All**.
- **Unreachable lamps:** An amber × marks a lamp that isn’t responding. The other lights stay controllable.

### In the bar

The lightbulb shows whether any lamp is lit and dims while the bridge is offline. Scroll over it to dim the whole home in 5% steps (with the Omarchy on-screen display), middle-click it to switch every light on or off, and hover for how many lamps are lit. The panel follows the bridge's event stream, so changes from the Hue app or a wall switch appear right away.

### Sleep timer, scenes, and theme

- **Sleep timer:** On **All** or a group, open **Sleep timer** and choose 10, 30, or 60 minutes. The bridge itself fades the lit lamps out, so it finishes even if this computer sleeps. **Cancel** brings back the previous lighting; changing a fading lamp by hand ends the timer.
- **Scenes:** Filter scenes by room or zone, or type part of a name. Press Enter in the filter to recall the only match.
- **Theme color:** In **Color**, **Theme color** tints the selection with the Omarchy theme accent and keeps its brightness. **Follow theme** does the same for the whole home or a group whenever the theme changes; dark rooms are left dark.
- **Mixed colors:** Group buttons and the color swatch show the colors of the lit lamps.

### Preferences

Open the gear for **Preferences**:

- **Transition:** Standard, 1 s, or 3 s fades for switching, dimming, colors, scenes, and Cinema.
- **Warm white with the night light:** When the Omarchy night light turns on, lamps already lit in white turn to 2700 K, and to 4000 K when it turns off. Colored lamps, Cinema, and a running sleep timer are left alone, and no lamp is switched on.

If the bridge gets a new address from your router, the panel finds it again over mDNS by its pinned certificate and keeps your pairing.

### Keybindings

The panel answers `omarchy-shell local.hue <command>`, for example in `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + SHIFT + H", "Hue: all lights on/off", "omarchy-shell -q local.hue lights toggle")
o.bind("SUPER + ALT + H", "Hue: Cinema on/off", "omarchy-shell -q local.hue cinema toggle")
o.bind("SUPER + CTRL + ALT + UP", "Hue: brighter", "omarchy-shell -q local.hue brightness +10", { repeating = true })
o.bind("SUPER + CTRL + ALT + DOWN", "Hue: dimmer", "omarchy-shell -q local.hue brightness -10", { repeating = true })
```

| Command | Arguments |
| :--- | :--- |
| `lights` | `on`, `off`, `toggle` |
| `brightness` | `40`, `+10`, `-10` |
| `scene` | `Relax` or `Living room/Relax` |
| `cinema` | `toggle`, `start`, `stop` |
| `sleep` | `10`, `30`, `60`, `cancel` |
| `status` | — (JSON) |

### Keyboard controls

- **Arrow keys** move the highlighted selection. **Enter** or **Space** activates it.
- On a slider, press **Enter**, adjust with the arrows, and press **Enter** again to apply. On a HEX field, press **Enter** to edit and again to apply.
- On the color square or hue strip, press **Enter**, adjust with the arrows, and press **Enter** again to apply.
- **Escape** leaves an editor or closes the panel. **Color** and **Favorites** keep their expanded state when you reopen the panel.

### Set up Cinema

In the **Cinema** tab, open **Ambient light** to choose a color and brightness, or **Lights to turn off** to choose which lamps go dark. Save the settings, then click **Cinema** beside the home power button on **All**. The default is dark red (`#800000`) at **5%**; lights named `Couch`, `Bar`, and `Kueche` are selected to turn off. Adjustable white-only bulbs just dim; non-dimmable devices stay as they are unless selected to turn off. All lamps get their command within about a tenth of a second and fade over at least one second, so the room changes as one.

Click **Cinema** again, or **Restore** in the Cinema tab, to restore the reachable lamps’ previous power, brightness, and static color or white temperature. Unreachable lamps are skipped, and the plugin does not replay missed commands when they reconnect. A fresh start takes precedence over an unfinished restore. Hue scenes and effects aren’t restarted.

## Update or remove

To update an installation made with `omarchy plugin add`:

```sh
omarchy plugin update local.hue --yes
```

To remove the plugin:

```sh
omarchy plugin remove local.hue --yes
```

Removal keeps your pairing, favorites, and Cinema settings on disk.

<details>
<summary>Install or update from a local checkout</summary>

```sh
git clone https://github.com/lns2bt/omarchy-hue.git
cd omarchy-hue
bash install.sh
```

The script installs the widget under `${XDG_CONFIG_HOME:-~/.config}/omarchy/plugins/local.hue/` and enables it in the bar. Use `bash install.sh --upgrade` for future updates to this manually installed copy. Backups are saved under `${XDG_STATE_HOME:-~/.local/state}/omarchy-hue/backups/`.

Run `bash uninstall.sh` to remove a manually installed copy, or `bash uninstall.sh --purge` to remove its local data as well. If Cinema is active, restore your lighting before purging.

</details>

<details>
<summary>Bridge discovery, pairing, and local data</summary>

Discovery tries local mDNS through `avahi-browse` if available, then falls back to `discovery.meethue.com`. Finding a bridge again after an address change uses mDNS only, at most every five minutes while it is offline. Enter the bridge IP manually to skip discovery. Lighting commands go directly to the bridge over pinned HTTPS.

To switch bridges, open settings with the gear in the panel. If a bridge’s certificate changes, choose **Check new certificate**, verify the fingerprint, select **Trust bridge again**, and pair using the physical button. A bridge access error leaves the existing application key in place until you re-pair.

The plugin stores `hue.json` (IP, certificate pin, and application key; mode `0600`), `hue-favorites.json`, `hue-cinema.json`, `hue-prefs.json`, and `hue-sleep.json` under `${XDG_CONFIG_HOME:-~/.config}/omarchy/`. Favorites and Cinema settings are scoped to a bridge.

</details>

## Development

```sh
python3 -B -m unittest discover -s tests -v
omarchy plugin validate .
```

The panel is written in QML; [`hue.py`](hue.py) handles the Hue v2 resource graph and HTTPS calls using Python’s standard library. GitHub Actions runs the test suite on Python 3.11–3.13. Rendering the panel requires a local Omarchy session.

Licensed under [MIT](LICENSE). Philips Hue is a trademark of Signify. This community project is not affiliated with Signify.
