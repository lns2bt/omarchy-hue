import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import qs.Ui
import qs.Commons
import qs.Commons as Commons

Panel {
  id: root
  moduleName: "local.hue"
  ipcTarget: "local.hue"

  readonly property string helper: (Quickshell.env("XDG_CONFIG_HOME") || (Quickshell.env("HOME") + "/.config")) + "/omarchy/plugins/local.hue/hue.py"
  readonly property color foreground: (bar && bar.foreground) || Commons.Color.foreground
  readonly property color urgent: (bar && bar.urgent) || Commons.Color.urgent
  readonly property string fontFamily: (bar && bar.fontFamily) || Style.font.family
  property var bridgeState: ({paired: false, trusted: false, lights: [], groups: []})
  property var discovered: []
  property string candidateIp: ""
  property string candidateFingerprint: ""
  property string errorText: ""
  property string statusMessage: ""
  property string actionNotice: ""
  property var lightIssues: []
  property string infoText: ""
  property string tab: "all"
  property string chosenGroup: ""
  property string chosenLight: ""
  property var lightSections: ({})
  readonly property string expandedLightSection: lightSections[tab] || ""
  property string expandedCinemaSection: ""
  property bool favoritesExpanded: false
  property var keyboardTarget: null
  property var editingSlider: null
  property real sliderDraft: 0
  property bool settingUp: false
  property bool pairing: false
  property int pairAttempts: 0
  property int actionGeneration: 0
  readonly property bool busy: !!actionProc && actionProc.running
  readonly property bool connected: bridgeState.paired === true
  readonly property bool online: connected && bridgeState.offline !== true
  readonly property bool certificateChanged: bridgeState.certificateChanged === true
  readonly property bool showingSetup: !connected || settingUp
  readonly property var groups: bridgeState.groups || []
  readonly property var lights: bridgeState.lights || []
  property var quickLightIds: []
  readonly property var unavailableLights: lights.filter(light => light.reachable === false || lightIssues.includes(light.id))
  readonly property var commandIssueLights: lights.filter(light => lightIssues.includes(light.id))
  readonly property var scenes: bridgeState.scenes || []
  readonly property var favorites: bridgeState.favorites || []
  readonly property var cinema: bridgeState.cinema || null
  readonly property bool cinemaActive: cinema !== null && cinema.phase === "active"
  readonly property bool canUseCinema: online && !busy && cinema !== null && !cinema.error
  readonly property bool cinemaNeedsSave: !cinemaActive && cinemaDraft
  readonly property string cinemaAction: strings.t(cinemaActive ? "cinema.restore" : "cinema.start")
  readonly property string cinemaStatus: strings.t(busy && actionProc.kind === "cinema" ? "cinema.working"
      : cinemaActive ? "cinema.active" : cinema && cinema.phase === "partial" ? "cinema.incomplete" : "cinema.off")
  property int cinemaBrightness: 5
  property string cinemaColor: "#800000"
  property var cinemaLightsOff: []
  property bool cinemaDraft: false

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  component PanelButton: Button {
    id: control
    property string navigationId: ""
    hasCursor: root.keyboardTarget === (navigationId || control)
    function keyboardActivate() { clicked() }
  }

  component SectionButton: PanelButton {
    property bool expanded: false
    width: parent.width
    clip: true
    leftAlign: true
    horizontalPadding: Style.space(6)
    verticalPadding: Style.space(4)
    iconText: expanded ? "▾" : "▸"
    fontSize: Style.font.bodySmall
    foreground: root.foreground
    fontFamily: root.fontFamily
  }

  component LightSlider: Controls.Slider {
    id: control
    property string caption: ""
    property string readout: ""
    property bool movedWhilePressed: false
    readonly property bool keyboardEditing: root.editingSlider === control
    readonly property real displayValue: keyboardEditing ? root.sliderDraft : value
    readonly property real displayPosition: to > from ? (displayValue - from) / (to - from) : 0
    signal committed(real level)
    focusPolicy: Qt.NoFocus
    padding: 0
    implicitHeight: Style.space(28)
    hoverEnabled: true
    opacity: root.online ? 1 : 0.6
    enabled: root.online && !root.busy
    Accessible.name: caption
    function keyboardActivate() { root.editSlider(control) }
    onEnabledChanged: if (!enabled && keyboardEditing) root.editingSlider = null
    onVisibleChanged: if (!visible && keyboardEditing) root.editingSlider = null
    onMoved: {
      if (pressed) movedWhilePressed = true
      else if (visible && enabled) committed(value)
    }
    onPressedChanged: {
      if (pressed) movedWhilePressed = false
      else if (movedWhilePressed && visible && enabled) committed(value)
    }
    background: Rectangle {
      x: control.leftPadding
      y: control.topPadding
      width: control.availableWidth
      height: control.availableHeight
      color: "transparent"
      border.width: 1
      border.color: control.keyboardEditing ? Commons.Color.accent
        : Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b,
                  control.pressed || control.hovered || root.keyboardTarget === control ? 0.9 : 0.38)
      Rectangle {
        anchors.left: parent.left
        anchors.leftMargin: 1
        anchors.verticalCenter: parent.verticalCenter
        width: Math.max(0, (parent.width - 2) * control.displayPosition)
        height: parent.height - 2
        color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.19)
      }
    }
    handle: Rectangle {
      width: Style.space(2)
      height: control.availableHeight - 2
      x: control.leftPadding + (control.mirrored ? 1 - control.displayPosition : control.displayPosition)
         * (control.availableWidth - width)
      y: control.topPadding + 1
      color: Qt.rgba(root.foreground.r, root.foreground.g, root.foreground.b, 0.8)
    }
    Text {
      anchors.left: parent.left
      anchors.leftMargin: Style.space(9)
      anchors.verticalCenter: parent.verticalCenter
      text: control.caption
      textFormat: Text.PlainText
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }
    Text {
      anchors.right: parent.right
      anchors.rightMargin: Style.space(9)
      anchors.verticalCenter: parent.verticalCenter
      text: control.keyboardEditing ? "‹ " + control.readout + " ›" : control.readout
      textFormat: Text.PlainText
      color: root.foreground
      opacity: 0.75
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }
  }

  component LightTile: PanelButton {
    id: tile
    required property var lamp
    navigationId: "quick:" + lamp.id
    readonly property bool unavailable: lamp.reachable === false || root.lightIssues.includes(lamp.id)
    readonly property bool lit: lamp.on === true && !unavailable
    readonly property color lampColor: lamp.swatchHex || lamp.colorHex || "#e8d8ba"
    readonly property color signalColor: unavailable ? Commons.Color.warning : root.foreground
    height: aperture.height + Style.space(4)
    radius: 0
    color: "transparent"
    borderSpec: Border.none()
    tooltipText: root.lightTooltip(lamp)
    Accessible.role: Accessible.Button
    Accessible.name: lamp.name
    Accessible.description: tooltipText
    onClicked: root.setLight("on", !lamp.on, "light", lamp.id)
    onRightClicked: if (lamp.temperature) root.setLight("next_white", "", "light", lamp.id)

    Item {
      id: aperture
      anchors.left: parent.left
      anchors.leftMargin: Style.space(3)
      anchors.verticalCenter: parent.verticalCenter
      width: Style.space(28)
      height: width

      Item {
        anchors.fill: parent
        anchors.margins: Style.space(4)
        opacity: tile.lit ? 1 : 0
        visible: opacity > 0
        Behavior on opacity {
          NumberAnimation {
            duration: Style.duration(tile.lit ? 180 : 120)
            easing.type: Easing.OutCubic
          }
        }
        Rectangle {
          id: swatch
          anchors.fill: parent
          color: tile.lampColor
          Rectangle {
            anchors.left: parent.left
            anchors.right: parent.right
            y: Math.round(parent.height * 0.72)
            height: 1
            color: "#38000000"
          }
        }
        MultiEffect {
          anchors.fill: swatch
          source: swatch
          shadowEnabled: true
          shadowColor: tile.lampColor
          shadowOpacity: 0.72
          shadowBlur: 0.55
          shadowScale: 1.24
          shadowVerticalOffset: 0
        }
      }
      Rectangle {
        anchors.fill: parent
        color: "transparent"
        border.width: 1
        border.color: tile.signalColor
        opacity: tile.hot ? 1 : 0.28
      }
      Rectangle {
        anchors.top: parent.top
        anchors.left: parent.left
        width: Style.space(7)
        height: 1
        color: tile.signalColor
        opacity: tile.hot || tile.unavailable ? 1 : 0.62
        Rectangle { width: 1; height: parent.width; color: parent.color }
      }
      Rectangle {
        anchors.bottom: parent.bottom
        anchors.right: parent.right
        width: Style.space(7)
        height: 1
        color: tile.signalColor
        opacity: tile.hot || tile.unavailable ? 1 : 0.62
        Rectangle {
          anchors.bottom: parent.bottom
          anchors.right: parent.right
          width: 1
          height: parent.width
          color: parent.color
        }
      }
      Text {
        visible: tile.unavailable || !tile.lamp.on
        anchors.centerIn: parent
        text: tile.unavailable ? "×" : "·"
        textFormat: Text.PlainText
        color: tile.signalColor
        opacity: tile.unavailable ? 0.9 : 0.48
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }
    }
    Text {
      id: label
      anchors.left: aperture.right
      anchors.leftMargin: Style.space(9)
      anchors.verticalCenter: aperture.verticalCenter
      text: tile.lamp.shortName || tile.lamp.name.slice(0, 3).toUpperCase()
      textFormat: Text.PlainText
      color: tile.signalColor
      opacity: tile.hot || tile.unavailable ? 1 : tile.lamp.on ? 0.8 : 0.52
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.letterSpacing: Style.space(1)
    }
    Rectangle {
      anchors.left: label.right
      anchors.leftMargin: Style.space(8)
      anchors.right: parent.right
      anchors.rightMargin: Style.space(5)
      anchors.verticalCenter: aperture.verticalCenter
      height: 1
      color: tile.signalColor
      opacity: tile.hot ? 0.45 : 0.13
    }
  }

  onLightsChanged: {
    // Keep the tiles alive across status refreshes so power changes can animate.
    const ids = lights.map(lamp => lamp.id)
    if (ids.length !== quickLightIds.length || ids.some((id, index) => id !== quickLightIds[index]))
      quickLightIds = ids
  }

  function lightTooltip(light) {
    const unavailable = light.reachable === false || lightIssues.includes(light.id)
    const status = unavailable ? strings.t("panel.unreachable") : strings.t(light.on ? "panel.on" : "panel.off")
    if (unavailable) return strings.t("panel.light_status").arg(light.name).arg(status)
    return strings.t(light.temperature ? "panel.light_white_hint" : "panel.light_toggle_hint")
                  .arg(light.name).arg(status)
  }

  function syncLightSliders() {
    brightnessSlider.value = Qt.binding(() => root.brightness)
    temperatureSlider.value = Qt.binding(() => root.temperature)
  }

  function keyboardItems(container, items) {
    if (!container.visible) return
    if (typeof container.keyboardActivate === "function") items.push(container)
    for (const child of container.children) keyboardItems(child, items)
  }

  function currentKeyboardItem(items) {
    return items.find(item => (item.navigationId || item) === keyboardTarget)
  }

  function revealKeyboardItem(item) {
    // Reveal the item in its own list first, then in the panel itself.
    for (let parent = item.parent; parent; parent = parent.parent) {
      if (!(parent instanceof Flickable)) continue
      const top = item.mapToItem(parent.contentItem, 0, 0).y
      const bottom = top + item.height
      if (top < parent.contentY) parent.contentY = top
      else if (bottom > parent.contentY + parent.height) parent.contentY = bottom - parent.height
    }
  }

  function moveKeyboard(dx, dy) {
    if (editingSlider) {
      const step = editingSlider.stepSize
      sliderDraft = Math.max(editingSlider.from, Math.min(editingSlider.to,
                    sliderDraft + (dx || -dy) * step))
      return
    }

    const items = []
    keyboardItems(content, items)
    const current = currentKeyboardItem(items)
    let next = items.find(item => item.enabled)
    if (current) {
      const origin = current.mapToItem(content, current.width / 2, current.height / 2)
      const horizontal = dx * (Commons.I18n.rightToLeft ? -1 : 1)
      let best = Infinity
      next = null
      for (const item of items) {
        if (item === current || !item.enabled) continue
        const point = item.mapToItem(content, item.width / 2, item.height / 2)
        const forward = horizontal * (point.x - origin.x) + dy * (point.y - origin.y)
        if (forward < 1) continue
        const sideways = horizontal ? Math.abs(point.y - origin.y) : Math.abs(point.x - origin.x)
        const span = horizontal ? current.height + item.height : current.width + item.width
        const score = forward + sideways * 0.2 + Math.max(0, sideways - span / 2) * 4
        if (score < best) {
          best = score
          next = item
        }
      }
    }
    if (!next) return
    keyboardTarget = next.navigationId || next
    revealKeyboardItem(next)
  }

  function activateKeyboard() {
    const items = []
    keyboardItems(content, items)
    const item = currentKeyboardItem(items)
    if (item && item.enabled) item.keyboardActivate()
  }

  function editSlider(slider) {
    if (editingSlider === slider) {
      editingSlider = null
      if (sliderDraft !== slider.value) slider.committed(sliderDraft)
    } else {
      sliderDraft = slider.value
      editingSlider = slider
    }
  }

  function restoreKeyboardFocus() {
    Qt.callLater(() => { if (opened) keys.forceActiveFocus() })
  }

  function loadCinemaSettings() {
    if (!cinema || cinema.error) return
    cinemaBrightness = cinema.brightness
    cinemaColor = cinema.color || "#800000"
    cinemaLightsOff = cinema.offLights.slice()
    cinemaDraft = false
  }

  function toggleCinema() {
    if (canUseCinema && !cinemaNeedsSave) run("cinema", [cinemaActive ? "restore" : "start"])
  }

  onCinemaChanged: if (!cinemaDraft) loadCinemaSettings()
  readonly property var favoriteRows: favorites.map(function(f) {
    const item = (f.kind === "scene" ? scenes : groups).find(function(x) { return x.id === f.id })
    return item ? {kind: f.kind, item: item} : null
  }).filter(function(f) { return f !== null })

  function isFavorite(kind, id) {
    return favorites.some(function(f) { return f.kind === kind && f.id === id })
  }
  function toggleFavorite(kind, id) {
    if (online && !busy && !bridgeState.favoritesError) run("favorite", [kind, id, String(!isFavorite(kind, id))])
  }
  function activateScene(id) {
    if (online && !busy) run("recall", [id])
  }
  readonly property var group: groups.find(function(g) { return g.id === chosenGroup }) || null
  readonly property var light: lights.find(function(l) { return l.id === chosenLight }) || null
  readonly property string scope: tab === "all" ? "all" : tab === "groups" ? "group" : "light"
  readonly property string target: tab === "all" ? "home" : tab === "groups" ? chosenGroup : tab === "lights" ? chosenLight : ""
  readonly property var selected: tab === "all" ? bridgeState : tab === "groups" ? group : tab === "lights" ? light : null
  readonly property bool canColor: selected ? selected.color === true : false
  readonly property bool canTemperature: selected ? selected.temperature === true : false
  readonly property real temperatureMin: selected ? Math.ceil(1000000 / (selected.mirekMax || 500)) : 2000
  readonly property real temperatureMax: selected ? Math.floor(1000000 / (selected.mirekMin || 153)) : 6500
  readonly property real temperature: selected && selected.mirek ? 1000000 / selected.mirek : (temperatureMin + temperatureMax) / 2
  readonly property real brightness: selected && selected.brightness != null ? selected.brightness : 100

  onTargetChanged: if (lightPicker) {
    syncLightSliders()
    Qt.callLater(lightPicker.reset)
  }
  onTabChanged: {
    expandedCinemaSection = ""
    if (popupScroll) popupScroll.contentY = 0
    if (keyboardTarget) keyboardTarget = "tab:" + tab
  }

  implicitWidth: icon.implicitWidth
  implicitHeight: icon.implicitHeight

  function refresh() {
    if (busy || pairing || settingUp || candidateFingerprint || status.running
        || brightnessSlider.pressed || temperatureSlider.pressed) return
    status.generation = actionGeneration
    status.running = true
  }

  function readResult(raw) {
    try {
      const result = JSON.parse(raw)
      if (result && typeof result === "object" && !Array.isArray(result)) return result
    } catch (e) {}
    return {error: "Invalid response from the Hue helper."}
  }

  function applyState(next) {
    if (next.error) { errorText = next.error; return }
    if (next.offline) {
      if (certificateChanged) return
      bridgeState = Object.assign({}, bridgeState, {paired: true, offline: true, ip: next.ip || bridgeState.ip})
      statusMessage = next.message || "Bridge unavailable."
      return
    }
    if (!next.ip && bridgeState.ip) next.ip = bridgeState.ip
    if (next.bridgeId !== bridgeState.bridgeId) {
      cinemaDraft = false
      lightIssues = []
    } else {
      // Remove transient markers when the bridge confirms a disconnected lamp is back.
      lightIssues = lightIssues.filter(id => !lights.some(light => light.id === id && light.reachable === false)
          || !(next.lights || []).some(light => light.id === id && light.reachable === true))
    }
    bridgeState = next
    statusMessage = next.authError || next.certificateChanged ? next.message : ""
    if (statusMessage) infoText = ""
    if (!groups.some(function(g) { return g.id === chosenGroup }))
      chosenGroup = groups.length ? groups[0].id : ""
    if (!lights.some(function(l) { return l.id === chosenLight }))
      chosenLight = lights.length ? lights[0].id : ""
    if (next.ip && !ipInput.activeFocus) ipInput.text = next.ip
  }

  function run(kind, args) {
    if (actionProc.running) return
    actionGeneration++
    if (kind === "probe" || kind === "discover") {
      candidateFingerprint = ""
      infoText = ""
    }
    if (kind === "discover") discovered = []
    errorText = ""
    actionNotice = ""
    if (kind === "set" || kind === "recall" || kind === "cinema") lightIssues = []
    actionProc.kind = kind
    actionProc.command = ["python3", helper, kind].concat(args || [])
    actionProc.running = true
  }

  function setLight(operation, value, scopeName, id) {
    if (!online || busy || !(id || target)) return
    run("set", [scopeName || scope, id || target, operation, String(value)])
  }

  function startPair() {
    if (busy || !bridgeState.trusted || ipInput.text.trim() !== bridgeState.ip) return
    pairing = true
    pairAttempts = 0
    infoText = "Press the button on your Hue Bridge …"
    run("pair", [])
  }

  function probeBridge() {
    const ip = ipInput.text.trim()
    if (ip && !busy && !pairing) run("probe", [ip])
  }

  onOpenedChanged: {
    if (opened) {
      keyboardTarget = showingSetup ? null : "tab:" + tab
      refresh()
    } else {
      pairing = false
      pairRetry.stop()
      settingUp = false
      candidateFingerprint = ""
      expandedCinemaSection = ""
      keyboardTarget = null
      editingSlider = null
      if (popupScroll) popupScroll.contentY = 0
    }
  }
  Component.onCompleted: refresh()

  Process {
    id: status
    property int generation: -1
    command: ["python3", root.helper, "status"]
    onExited: if (generation !== root.actionGeneration) Qt.callLater(root.refresh)
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        if (status.generation !== root.actionGeneration || root.busy || root.pairing
            || root.settingUp || root.candidateFingerprint
            || brightnessSlider.pressed || temperatureSlider.pressed) return
        const result = root.readResult(text)
        if (result.error) {
          if (root.connected) root.applyState({paired: true, offline: true, ip: root.bridgeState.ip, message: result.error})
          else root.statusMessage = result.error
        }
        else root.applyState(result)
      }
    }
  }

  Process {
    id: actionProc
    property string kind: ""
    onExited: {
      if (kind === "set" || kind === "recall" || kind === "pair" || kind === "trust" || kind === "cinema")
        Qt.callLater(root.refresh)
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        const result = root.readResult(text)
        if (result.error) {
          root.errorText = result.error
          root.pairing = false
          if (actionProc.kind === "set") root.syncLightSliders()
          if (actionProc.kind === "trust") {
            root.candidateFingerprint = ""
            root.infoText = ""
          }
          return
        }
        if (actionProc.kind === "discover") {
          root.discovered = result.bridges || []
          if (root.discovered.length === 1 && !ipInput.text) ipInput.text = root.discovered[0].ip
          root.infoText = root.discovered.length ? "Bridge found. Check the address and connect." : "No bridge found. Enter its local IP address."
        } else if (actionProc.kind === "probe") {
          if (!root.opened) return
          root.candidateIp = result.ip
          root.candidateFingerprint = result.fingerprint
          root.infoText = "Check and confirm the bridge certificate."
        } else if (actionProc.kind === "trust") {
          root.candidateFingerprint = ""
          root.settingUp = false
          root.applyState({paired: result.paired, trusted: true, ip: root.candidateIp, lights: [], groups: []})
          root.infoText = result.paired ? "Bridge connected." : "Press the bridge button, then pair."
          if (result.paired) Qt.callLater(root.refresh)
        } else if (actionProc.kind === "pair") {
          if (result.paired) {
            root.pairing = false
            root.infoText = "Pairing complete."
            Qt.callLater(root.refresh)
          } else if (result.waiting && root.pairing) {
            root.pairAttempts++
            if (root.pairAttempts >= 22) {
              root.pairing = false
              root.errorText = "Pairing timed out. Try again and press the bridge button."
            } else pairRetry.restart()
          }
        } else if (actionProc.kind === "set" || actionProc.kind === "recall" || actionProc.kind === "favorite" || actionProc.kind === "cinema") {
          if (result.state) root.applyState(result.state)
          if (result.lightIssues) root.lightIssues = result.lightIssues
          if (actionProc.kind === "set" && result.lightIssues) root.syncLightSliders()
          if (actionProc.kind === "cinema") {
            if (result.cinema) root.bridgeState = Object.assign({}, root.bridgeState, {cinema: result.cinema})
            root.loadCinemaSettings()
            cinemaPicker.reset()
          }
          if (result.warning) root.actionNotice = result.warning
        }
      }
    }
  }

  Timer {
    id: pairRetry
    interval: 2000
    onTriggered: if (root.pairing && !root.busy) root.run("pair", [])
  }
  Timer {
    interval: 5000
    repeat: true
    running: root.opened && (root.connected || !!root.bridgeState.trusted)
    onTriggered: if (!status.running) root.refresh()
  }

  BarIconButton {
    id: icon
    anchors.fill: parent
    bar: root.bar
    text: "\uf0eb"
    tooltipText: root.certificateChanged ? "Hue · Certificate changed"
      : "Hue · " + (root.connected ? (root.online ? "Connected" : "Offline") : "Set up")
    onPressed: root.toggle()
  }

  KeyboardPanel {
    id: popup
    anchorItem: icon
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keys
    contentWidth: popup.fittedContentWidth(Style.space(380))
    contentHeight: popup.fittedContentHeight(content.implicitHeight)

    PanelKeyCatcher {
      id: keys
      anchors.fill: parent
      blocked: ipInput.activeFocus || lightPicker.editingText || cinemaPicker.editingText
      onMoveRequested: function(dx, dy) { root.moveKeyboard(dx, dy) }
      onActivateRequested: root.activateKeyboard()
      onCloseRequested: {
        if (root.editingSlider) root.editingSlider = null
        else root.close()
      }
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Flickable {
        id: popupScroll
        anchors.fill: parent
        contentWidth: width
        contentHeight: content.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        interactive: contentHeight > height
        Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }
      Column {
        id: content
        width: parent.width
        spacing: Style.space(8)

        PanelHero {
          title: "Philips Hue"
          meta: {
            if (root.certificateChanged) return "CERTIFICATE CHANGED"
            if (root.bridgeState.authError) return "BRIDGE ACCESS DENIED"
            if (!root.connected) return "CONNECT LOCAL BRIDGE"
            if (!root.online) return "BRIDGE OFFLINE"
            return root.lights.length + " lights · " + root.groups.length + " groups"
          }
          foreground: root.foreground
          fontFamily: root.fontFamily
          iconComponent: Text {
            text: "\uf0eb"
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.title
          }
          trailingControl: PanelButton {
            navigationId: "bridge-settings"
            visible: root.connected
            iconText: root.settingUp ? "←" : "\uf013"
            tooltipText: strings.t(root.settingUp ? "panel.back" : "panel.bridge")
            foreground: root.foreground
            fontFamily: root.fontFamily
            enabled: !root.busy
            onClicked: {
              root.settingUp = !root.settingUp
              root.candidateFingerprint = ""
              root.discovered = []
              root.infoText = ""
              root.errorText = ""
              root.actionNotice = ""
              if (!root.settingUp) root.refresh()
            }
          }
        }

        Text {
          visible: root.errorText !== "" && root.showingSetup
          width: parent.width
          text: root.errorText
          textFormat: Text.PlainText
          wrapMode: Text.WordWrap
          color: root.urgent
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
        }
        Text {
          visible: root.infoText !== "" && root.showingSetup
          width: parent.width
          text: root.infoText
          textFormat: Text.PlainText
          wrapMode: Text.WordWrap
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
        }
        Text {
          visible: root.statusMessage !== ""
          width: parent.width
          text: root.statusMessage
          textFormat: Text.PlainText
          wrapMode: Text.WordWrap
          color: root.urgent
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
        }

        Column {
          visible: root.showingSetup
          width: parent.width
          spacing: Style.space(10)
          PanelSeparator { width: parent.width; foreground: root.foreground }
          PanelSectionHeader { text: "BRIDGE"; foreground: root.foreground; fontFamily: root.fontFamily }
          TextField {
            id: ipInput
            hasCursor: root.keyboardTarget === ipInput
            width: parent.width
            placeholderText: "Bridge IP, e.g. 192.168.1.15"
            foreground: root.foreground
            font.family: root.fontFamily
            selectByMouse: true
            enabled: !root.busy && !root.pairing
            function keyboardActivate() { forceActiveFocus() }
            Keys.onEscapePressed: root.restoreKeyboardFocus()
            onAccepted: {
              root.probeBridge()
              root.restoreKeyboardFocus()
            }
          }
          Row {
            width: parent.width
            spacing: Style.space(8)
            PanelButton {
              text: "Discover"
              bordered: true
              foreground: root.foreground
              fontFamily: root.fontFamily
              enabled: !root.busy && !root.pairing
              onClicked: root.run("discover", [])
            }
            PanelButton {
              text: root.certificateChanged ? "Check new certificate" : "Connect"
              bordered: true
              foreground: root.foreground
              fontFamily: root.fontFamily
              enabled: !root.busy && !root.pairing && ipInput.text.trim() !== ""
              onClicked: root.probeBridge()
            }
          }
          Flow {
            visible: !root.candidateFingerprint && (root.discovered.length > 1 ||
                      (root.discovered.length === 1 && root.discovered[0].ip !== ipInput.text.trim()))
            width: parent.width
            spacing: Style.space(4)
            Repeater {
              model: root.discovered
              PanelButton {
                required property var modelData
                navigationId: "bridge:" + modelData.ip
                text: modelData.ip
                selected: ipInput.text.trim() === modelData.ip
                bordered: true
                foreground: root.foreground
                fontFamily: root.fontFamily
                enabled: !root.busy && !root.pairing
                onClicked: ipInput.text = modelData.ip
              }
            }
          }
          Column {
            visible: root.candidateFingerprint !== ""
            width: parent.width
            spacing: Style.space(8)
            Text {
              width: parent.width
              text: "Certificate from " + root.candidateIp + " (SHA-256):\n" + root.candidateFingerprint
              textFormat: Text.PlainText
              wrapMode: Text.WrapAnywhere
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
            }
            PanelButton {
              text: root.certificateChanged ? "Trust bridge again" : "Trust bridge"
              bordered: true
              foreground: root.foreground
              fontFamily: root.fontFamily
              enabled: !root.busy && !root.pairing
              onClicked: root.run("trust", [root.candidateIp, root.candidateFingerprint])
            }
          }
          PanelButton {
            visible: !!root.bridgeState.trusted && !root.candidateFingerprint && !root.connected
            text: root.pairing ? "Waiting for button press …" : "Press button & pair"
            bordered: true
            foreground: root.foreground
            fontFamily: root.fontFamily
            enabled: !root.pairing && !root.busy && ipInput.text.trim() === root.bridgeState.ip
            onClicked: root.startPair()
          }
        }

        Column {
          visible: !root.showingSetup
          width: parent.width
          spacing: Style.space(7)

          PanelSeparator { width: parent.width; foreground: root.foreground }
          Flow {
            width: parent.width
            spacing: Style.space(4)
            Repeater {
              model: [
                {key: "all", label: "All"}, {key: "groups", label: "Groups"},
                {key: "lights", label: "Lights"}, {key: "scenes", label: "Scenes"},
                {key: "cinema", label: strings.t("cinema.tab")}
              ]
              PanelButton {
                required property var modelData
                navigationId: "tab:" + modelData.key
                text: modelData.label
                bordered: true
                selected: root.tab === modelData.key
                horizontalPadding: Style.space(7)
                verticalPadding: Style.space(4)
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                onClicked: root.tab = modelData.key
              }
            }
          }

          Row {
            visible: root.tab === "cinema"
            width: parent.width
            spacing: Style.space(8)
            Text {
              width: parent.width - cinemaButton.width - parent.spacing
              anchors.verticalCenter: cinemaButton.verticalCenter
              textFormat: Text.PlainText
              text: root.cinemaStatus
              wrapMode: Text.WordWrap
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
            }
            PanelButton {
              id: cinemaButton
              text: strings.t(root.cinemaActive ? "cinema.restore_short" : "cinema.start_short")
              tooltipText: root.cinemaAction
              bordered: true
              selected: root.cinemaActive
              horizontalPadding: Style.space(7)
              verticalPadding: Style.space(4)
              fontSize: Style.font.bodySmall
              foreground: root.foreground
              fontFamily: root.fontFamily
              enabled: root.canUseCinema && !root.cinemaNeedsSave
              onClicked: root.toggleCinema()
            }
          }
          Text {
            visible: text !== ""
            width: parent.width
            text: root.errorText || root.actionNotice ||
                  ((root.tab === "all" || root.tab === "cinema") && root.cinema ? root.cinema.error || "" : "") ||
                  ((root.tab === "all" || root.tab === "cinema") && root.cinemaNeedsSave ? strings.t("cinema.unsaved") : "") ||
                  (root.tab !== "lights" && root.tab !== "cinema" ? root.bridgeState.favoritesError || "" : "")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: !root.errorText && (root.actionNotice || root.cinemaNeedsSave) ? root.foreground : root.urgent
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }
          Text {
            readonly property var issues: root.tab === "lights" ? root.unavailableLights : root.commandIssueLights
            visible: root.tab !== "all" && text !== ""
            width: parent.width
            text: issues.length ? strings.t("panel.unreachable_names").arg(issues.map(light => light.name).join(", "))
                  : ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            maximumLineCount: 2
            elide: Text.ElideRight
            color: Commons.Color.warning
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }
          Column {
            visible: root.tab === "cinema" && root.cinema !== null && !root.cinema.error
            width: parent.width
            spacing: Style.space(6)
            Text {
              visible: root.cinemaActive
              width: parent.width
              text: strings.t("cinema.restore_help")
              textFormat: Text.PlainText
              wrapMode: Text.WordWrap
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
            }
            SectionButton {
              expanded: root.expandedCinemaSection === "ambient"
              text: strings.t("cinema.ambient").arg(Commons.I18n.formatNumber(root.cinemaBrightness))
              onClicked: root.expandedCinemaSection = expanded ? "" : "ambient"
              Rectangle {
                anchors.right: parent.right
                anchors.rightMargin: Style.space(8)
                anchors.verticalCenter: parent.verticalCenter
                width: Style.space(14)
                height: width
                radius: Style.cornerRadius
                color: root.cinemaColor
                border.width: 1
                border.color: root.foreground
              }
            }
            Column {
              visible: root.expandedCinemaSection === "ambient"
              width: parent.width
              spacing: Style.space(4)
              LightSlider {
                width: parent.width
                caption: strings.t("panel.brightness")
                readout: Commons.I18n.formatNumber(Math.round(displayValue)) + "%"
                from: 1
                to: 100
                stepSize: 1
                value: root.cinemaBrightness
                enabled: root.canUseCinema && !root.cinemaActive
                onCommitted: function(level) {
                  root.cinemaBrightness = Math.round(level)
                  root.cinemaDraft = true
                }
              }
              HuePicker {
                id: cinemaPicker
                keyboardTarget: root.keyboardTarget
                width: parent.width
                foreground: root.foreground
                fontFamily: root.fontFamily
                referenceHex: root.cinemaColor
                liveDraft: true
                enabled: root.canUseCinema && !root.cinemaActive
                onPicked: function(hex) {
                  root.cinemaColor = hex
                  root.cinemaDraft = true
                  root.errorText = ""
                }
                onInvalidColor: root.errorText = strings.t("panel.invalid_color")
                onEditingDone: root.restoreKeyboardFocus()
              }
            }
            SectionButton {
              expanded: root.expandedCinemaSection === "lights"
              text: strings.t("cinema.lights_off").arg(Commons.I18n.formatNumber(
                      root.lights.filter(light => root.cinemaLightsOff.includes(light.id)).length))
              onClicked: root.expandedCinemaSection = expanded ? "" : "lights"
            }
            Flickable {
              id: cinemaLightList
              visible: root.expandedCinemaSection === "lights"
              width: parent.width
              height: Math.min(Style.space(150), cinemaLightRows.implicitHeight)
              contentWidth: width
              contentHeight: cinemaLightRows.implicitHeight
              clip: true
              boundsBehavior: Flickable.StopAtBounds
              interactive: contentHeight > height
              Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }
              Grid {
                id: cinemaLightRows
                width: cinemaLightList.width - Style.space(8)
                columns: 2
                columnSpacing: Style.space(4)
                Repeater {
                  model: cinemaLightList.visible ? root.lights : []
                  PanelButton {
                    required property var modelData
                    navigationId: "cinema-light:" + modelData.id
                    width: (cinemaLightRows.width - cinemaLightRows.columnSpacing) / 2
                    clip: true
                    leftAlign: true
                    horizontalPadding: Style.space(5)
                    verticalPadding: Style.space(3)
                    fontSize: Style.font.bodySmall
                    selected: root.cinemaLightsOff.includes(modelData.id)
                    text: modelData.name
                    tooltipText: text
                    iconText: selected ? "☑" : "☐"
                    foreground: root.foreground
                    fontFamily: root.fontFamily
                    enabled: root.canUseCinema && !root.cinemaActive
                    onClicked: {
                      const id = modelData.id
                      root.cinemaLightsOff = selected ? root.cinemaLightsOff.filter(lightId => lightId !== id)
                                                      : root.cinemaLightsOff.concat([id])
                      root.cinemaDraft = true
                    }
                  }
                }
              }
            }
            Row {
              visible: root.cinemaDraft
              spacing: Style.space(6)
              PanelButton {
                text: strings.t("cinema.save")
                bordered: true
                foreground: root.foreground
                fontFamily: root.fontFamily
                enabled: root.canUseCinema && !root.cinemaActive && cinemaPicker.validDraft
                onClicked: {
                  const ids = root.cinemaLightsOff.filter(id => root.lights.some(light => light.id === id))
                  root.run("cinema", ["save", String(root.cinemaBrightness), "--color", root.cinemaColor].concat(ids))
                }
              }
              PanelButton {
                text: strings.t("cinema.discard")
                foreground: root.foreground
                fontFamily: root.fontFamily
                enabled: !root.busy
                onClicked: {
                  root.loadCinemaSettings()
                  cinemaPicker.reset()
                  root.errorText = ""
                }
              }
            }
          }

          Flickable {
            id: sceneList
            visible: root.tab === "scenes"
            width: parent.width
            height: Math.min(Style.space(300), sceneColumn.implicitHeight)
            contentWidth: width
            contentHeight: sceneColumn.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }
            Column {
              id: sceneColumn
              width: sceneList.width - Style.space(9)
              spacing: Style.space(3)
              Repeater {
                model: root.scenes
                Row {
                  required property var modelData
                  width: sceneColumn.width
                  spacing: Style.space(4)
                  PanelButton {
                    navigationId: "scene:" + modelData.id
                    width: parent.width - sceneStar.implicitWidth - parent.spacing
                    clip: true
                    leftAlign: true
                    fontSize: Style.font.bodySmall
                    text: modelData.groupName + " · " + modelData.name
                    tooltipText: text
                    selected: modelData.active !== "inactive"
                    foreground: root.foreground
                    fontFamily: root.fontFamily
                    enabled: root.online && !root.busy
                    onClicked: root.activateScene(modelData.id)
                  }
                  PanelButton {
                    id: sceneStar
                    navigationId: "scene-star:" + modelData.id
                    text: root.isFavorite("scene", modelData.id) ? "★" : "☆"
                    tooltipText: "Toggle favorite"
                    foreground: root.foreground
                    fontFamily: root.fontFamily
                    enabled: root.online && !root.busy && !root.bridgeState.favoritesError
                    onClicked: root.toggleFavorite("scene", modelData.id)
                  }
                }
              }
            }
          }
          Text {
            visible: root.tab === "scenes" && root.scenes.length === 0
            text: "No scenes found on this bridge."
            color: root.foreground
            font.family: root.fontFamily
          }
          Flickable {
            id: groupList
            visible: root.tab === "groups"
            width: parent.width
            height: Math.min(Style.space(150), groupRows.implicitHeight)
            contentWidth: width
            contentHeight: groupRows.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            interactive: contentHeight > height
            Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }
            Grid {
              id: groupRows
              width: groupList.width - (groupList.interactive ? Style.space(8) : 0)
              columns: 2
              columnSpacing: Style.space(5)
              rowSpacing: Style.space(3)
              Repeater {
                model: root.groups
                PanelButton {
                  required property var modelData
                  navigationId: "group:" + modelData.id
                  width: (groupRows.width - groupRows.columnSpacing) / 2
                  clip: true
                  leftAlign: true
                  horizontalPadding: Style.space(6)
                  verticalPadding: Style.space(4)
                  fontSize: Style.font.bodySmall
                  text: modelData.kind + " · " + modelData.name
                  tooltipText: text
                  bordered: true
                  selected: root.chosenGroup === modelData.id
                  foreground: root.foreground
                  fontFamily: root.fontFamily
                  onClicked: root.chosenGroup = modelData.id
                }
              }
            }
          }

          Flickable {
            id: lightList
            visible: root.tab === "lights"
            width: parent.width
            height: Math.min(Style.space(150), lightRows.implicitHeight)
            contentWidth: width
            contentHeight: lightRows.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            interactive: contentHeight > height

            Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }

            Column {
              id: lightRows
              width: lightList.width - (lightList.contentHeight > lightList.height ? Style.space(9) : 0)
              spacing: Style.space(2)
              Repeater {
                model: root.lights
                Row {
                  required property var modelData
                  width: lightRows.width
                  spacing: Style.space(5)
                  PanelButton {
                    navigationId: "light:" + modelData.id
                    width: parent.width - lightSwitch.implicitWidth - parent.spacing
                    clip: true
                    leftAlign: true
                    horizontalPadding: Style.space(6)
                    verticalPadding: Style.space(4)
                    fontSize: Style.font.bodySmall
                    text: modelData.name
                    tooltipText: text
                    selected: root.chosenLight === modelData.id
                    foreground: root.foreground
                    fontFamily: root.fontFamily
                    onClicked: root.chosenLight = modelData.id
                  }
                  PanelButton {
                    id: lightSwitch
                    navigationId: "light-switch:" + modelData.id
                    text: modelData.reachable === false || root.lightIssues.includes(modelData.id)
                          ? "×" : strings.t(modelData.on ? "panel.on" : "panel.off")
                    tooltipText: root.lightTooltip(modelData)
                    bordered: true
                    verticalPadding: Style.space(4)
                    foreground: root.foreground
                    fontFamily: root.fontFamily
                    enabled: root.online && !root.busy
                    onClicked: root.setLight("on", !modelData.on, "light", modelData.id)
                    onRightClicked: if (modelData.temperature) root.setLight("next_white", "", "light", modelData.id)
                  }
                }
              }
            }
          }

          Text {
            visible: root.tab === "groups" && root.groups.length === 0 || root.tab === "lights" && root.lights.length === 0
            text: "No entries found on the bridge."
            color: root.foreground
            font.family: root.fontFamily
          }

          Column {
            visible: root.tab === "all" || root.selected !== null
            width: parent.width
            spacing: Style.space(5)
            PanelSeparator { width: parent.width; foreground: root.foreground }
            Row {
              width: parent.width
              spacing: Style.space(5)
              Text {
                width: parent.width - scopeToggle.width - parent.spacing
                       - (groupStar.visible ? groupStar.width + parent.spacing : 0)
                       - (cinemaShortcut.visible ? cinemaShortcut.width + parent.spacing : 0)
                anchors.verticalCenter: parent.verticalCenter
                text: root.tab === "all" ? "Entire home" : root.selected ? root.selected.name : ""
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.title
              }
              PanelButton {
                id: groupStar
                visible: root.tab === "groups" && root.group !== null
                iconText: root.isFavorite("group", root.chosenGroup) ? "★" : "☆"
                tooltipText: strings.t(root.isFavorite("group", root.chosenGroup) ? "panel.unpin" : "panel.pin")
                horizontalPadding: Style.space(6)
                verticalPadding: Style.space(4)
                foreground: root.foreground
                fontFamily: root.fontFamily
                enabled: root.online && !root.busy && !root.bridgeState.favoritesError
                onClicked: root.toggleFavorite("group", root.chosenGroup)
              }
              PanelButton {
                id: cinemaShortcut
                visible: root.tab === "all"
                text: strings.t("cinema.tab")
                iconText: "\uf008"
                iconSize: Style.font.bodySmall
                tooltipText: root.cinemaNeedsSave ? strings.t("cinema.unsaved") : root.cinemaAction
                selected: root.cinemaActive
                bordered: true
                horizontalPadding: Style.space(6)
                verticalPadding: Style.space(4)
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                enabled: root.canUseCinema && !root.cinemaNeedsSave
                Accessible.name: root.cinemaAction
                onClicked: root.toggleCinema()
              }
              PanelButton {
                id: scopeToggle
                text: root.selected && root.selected.on ? "Turn off" : "Turn on"
                bordered: true
                horizontalPadding: Style.space(7)
                verticalPadding: Style.space(4)
                fontSize: Style.font.bodySmall
                foreground: root.foreground
                fontFamily: root.fontFamily
                enabled: root.online && !root.busy && !!root.target
                onClicked: root.setLight("on", !(root.selected && root.selected.on))
              }
            }
            LightSlider {
              id: brightnessSlider
              visible: root.selected && root.selected.brightness != null
              width: parent.width
              caption: strings.t("panel.brightness")
              readout: Commons.I18n.formatNumber(Math.round(displayValue)) + "%"
              from: 1
              to: 100
              stepSize: 1
              value: root.brightness
              onCommitted: function(level) { root.setLight("brightness", Math.round(level)) }
            }
            Column {
              visible: root.tab === "all" && root.lights.length > 0
              width: parent.width
              spacing: Style.space(3)

              Row {
                width: parent.width
                spacing: Style.space(4)
                Text {
                  width: parent.width - (unavailableCount.visible ? unavailableCount.width + parent.spacing : 0)
                  anchors.verticalCenter: parent.verticalCenter
                  text: strings.t("panel.quick_lights")
                  textFormat: Text.PlainText
                  color: root.foreground
                  opacity: 0.65
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                }
                Text {
                  id: unavailableCount
                  visible: root.unavailableLights.length > 0
                  text: strings.t("panel.unreachable_count").arg(Commons.I18n.formatNumber(root.unavailableLights.length))
                  textFormat: Text.PlainText
                  color: Commons.Color.warning
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                }
              }
              Grid {
                id: quickLights
                width: parent.width
                columns: 2
                columnSpacing: Style.space(10)
                rowSpacing: Style.space(3)
                Repeater {
                  model: root.tab === "all" ? root.quickLightIds : []
                  LightTile {
                    required property string modelData
                    width: Math.floor((quickLights.width - quickLights.columnSpacing) / 2)
                    lamp: root.lights.find(light => light.id === modelData) || {id: modelData, name: ""}
                  }
                }
              }
            }
            SectionButton {
              visible: root.tab !== "all" && root.canTemperature
              expanded: root.expandedLightSection === "white"
              text: strings.t("panel.white").arg(root.selected && root.selected.mixedTemperature ? strings.t("panel.mixed")
                    : root.selected && root.selected.mirek ? Commons.I18n.formatNumber(Math.round(root.temperature / 50) * 50) + " K"
                    : strings.t("panel.inactive"))
              onClicked: root.lightSections = Object.assign({}, root.lightSections, {[root.tab]: expanded ? "" : "white"})
            }
            LightSlider {
              id: temperatureSlider
              visible: root.tab !== "all" && root.canTemperature && root.expandedLightSection === "white"
              width: parent.width
              caption: strings.t("panel.white_range")
              readout: Commons.I18n.formatNumber(Math.round(displayValue / 50) * 50) + " K"
              from: root.temperatureMin
              to: root.temperatureMax
              stepSize: 50
              value: root.temperature
              onCommitted: function(level) { root.setLight("temperature", Math.round(level)) }
            }
            SectionButton {
              visible: root.canColor
              expanded: root.expandedLightSection === "color"
              text: root.selected && root.selected.mixedColor ? strings.t("panel.color_mixed")
                    : root.selected && root.selected.whiteMode ? strings.t("panel.color_white") : strings.t("panel.color")
              onClicked: {
                root.lightSections = Object.assign({}, root.lightSections, {[root.tab]: expanded ? "" : "color"})
                if (!expanded) lightPicker.reset()
              }
              Rectangle {
                visible: !!(root.selected && root.selected.colorHex)
                anchors.right: parent.right
                anchors.rightMargin: Style.space(8)
                anchors.verticalCenter: parent.verticalCenter
                width: Style.space(14)
                height: width
                radius: Style.cornerRadius
                color: root.selected && root.selected.colorHex ? root.selected.colorHex : "transparent"
                border.width: 1
                border.color: root.foreground
              }
            }
            HuePicker {
              id: lightPicker
              keyboardTarget: root.keyboardTarget
              visible: root.canColor && root.expandedLightSection === "color"
              width: parent.width
              foreground: root.foreground
              fontFamily: root.fontFamily
              referenceHex: root.selected && root.selected.colorHex ? root.selected.colorHex : "#ffac4b"
              enabled: root.online && !root.busy
              onPicked: function(hex) { root.setLight("color", hex) }
              onInvalidColor: root.errorText = strings.t("panel.invalid_color")
              onEditingDone: root.restoreKeyboardFocus()
            }
          }
          Column {
            visible: root.tab === "all" && root.favoriteRows.length > 0
            width: parent.width
            spacing: Style.space(4)
            SectionButton {
              expanded: root.favoritesExpanded
              text: strings.t("panel.favorites").arg(Commons.I18n.formatNumber(root.favoriteRows.length))
              onClicked: root.favoritesExpanded = !expanded
            }
            Flickable {
              id: favoriteList
              visible: root.favoritesExpanded
              width: parent.width
              height: Math.min(Style.space(90), favoriteColumn.implicitHeight)
              contentWidth: width
              contentHeight: favoriteColumn.implicitHeight
              clip: true
              boundsBehavior: Flickable.StopAtBounds
              Controls.ScrollBar.vertical: Controls.ScrollBar { policy: Controls.ScrollBar.AsNeeded }
              Column {
                id: favoriteColumn
                width: favoriteList.width - Style.space(9)
                spacing: Style.space(2)
                Repeater {
                  model: root.favoriteRows
                  PanelButton {
                    required property var modelData
                    navigationId: "favorite:" + modelData.kind + ":" + modelData.item.id
                    width: favoriteColumn.width
                    clip: true
                    leftAlign: true
                    fontSize: Style.font.bodySmall
                    text: "★ " + modelData.item.name + (modelData.kind === "scene" ? " · " + modelData.item.groupName : "")
                    tooltipText: text
                    foreground: root.foreground
                    fontFamily: root.fontFamily
                    enabled: !root.busy && (modelData.kind !== "scene" || root.online)
                    onClicked: {
                      if (modelData.kind === "scene") root.activateScene(modelData.item.id)
                      else { root.chosenGroup = modelData.item.id; root.tab = "groups" }
                    }
                  }
                }
              }
            }
          }
        }
      }
      }
    }
  }
}
