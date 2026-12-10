import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

Column {
  id: picker

  required property color foreground
  required property string fontFamily
  property string referenceHex: "#ffac4b"
  property bool liveDraft: false
  property var keyboardTarget: null
  // The panel's active keyboard editor; arrows then adjust the square or strip.
  property var editingItem: null
  readonly property bool editingText: hexInput.activeFocus
  readonly property bool validDraft: validHex(hexInput.text)
  property real hue: 0
  property real saturation: 0
  property real brightness: 1
  readonly property color preview: Qt.hsva(hue, saturation, brightness, 1)

  signal picked(string hex)
  signal invalidColor()
  signal editingDone()
  signal editRequested(var item)

  spacing: Style.space(5)

  function validHex(hex) {
    return /^#[0-9a-f]{6}$/i.test(hex) && hex !== "#000000"
  }

  function readHex(hex) {
    if (!validHex(hex)) return
    const color = Qt.rgba(parseInt(hex.slice(1, 3), 16) / 255,
                          parseInt(hex.slice(3, 5), 16) / 255,
                          parseInt(hex.slice(5, 7), 16) / 255, 1)
    if (color.hsvHue >= 0) hue = color.hsvHue
    saturation = color.hsvSaturation
    brightness = color.hsvValue
  }

  function reset() {
    const hex = validHex(referenceHex) ? referenceHex : "#ffac4b"
    readHex(hex)
    hexInput.text = hex
  }

  function previewHex() {
    const color = preview
    return "#" + [color.r, color.g, color.b].map(channel =>
      Math.round(channel * 255).toString(16).padStart(2, "0")).join("")
  }

  function updateArea(x, y) {
    saturation = Math.max(0, Math.min(1, x / square.width))
    brightness = Math.max(0.01, Math.min(1, 1 - y / square.height))
    hexInput.text = previewHex()
  }

  function updateHue(x) {
    hue = Math.max(0, Math.min(1, x / strip.width))
    hexInput.text = previewHex()
  }

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value))
  }

  function commitDraft() {
    if (enabled) picked(previewHex())
  }

  function apply() {
    if (!enabled) return false
    const hex = hexInput.text.trim().toLowerCase()
    if (!validHex(hex)) {
      invalidColor()
      return false
    }
    readHex(hex)
    hexInput.text = hex
    picked(hex)
    return true
  }

  Component.onCompleted: reset()
  onVisibleChanged: if (!visible && !validDraft) reset()
  onReferenceHexChanged: {
    if (!editingText && !colorArea.pressed && !hueArea.pressed
        && hexInput.text.toLowerCase() !== referenceHex.toLowerCase()) reset()
  }

  Rectangle {
    id: square
    width: parent.width
    height: Style.space(88)
    radius: Style.cornerRadius
    clip: true
    color: Qt.hsva(picker.hue, 1, 1, 1)
    readonly property bool keyboardEditing: picker.editingItem === square
    function keyboardActivate() { picker.editRequested(square) }
    function keyboardAdjust(dx, dy) {
      picker.saturation = picker.clamp(picker.saturation + dx * 0.05, 0, 1)
      picker.brightness = picker.clamp(picker.brightness - dy * 0.05, 0.01, 1)
      hexInput.text = picker.previewHex()
    }
    function keyboardCommit() { picker.commitDraft() }
    function keyboardCancel() { picker.reset() }

    Rectangle {
      anchors.fill: parent
      gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: "white" }
        GradientStop { position: 1; color: "#00ffffff" }
      }
    }
    Rectangle {
      anchors.fill: parent
      gradient: Gradient {
        GradientStop { position: 0; color: "transparent" }
        GradientStop { position: 1; color: "black" }
      }
    }
    Rectangle {
      x: picker.saturation * (square.width - width)
      y: (1 - picker.brightness) * (square.height - height)
      width: Style.space(12)
      height: width
      radius: width / 2
      color: "transparent"
      border.width: 2
      border.color: "white"
      Rectangle {
        anchors.fill: parent
        anchors.margins: 2
        radius: width / 2
        color: "transparent"
        border.width: 1
        border.color: "#222222"
      }
    }
    MouseArea {
      id: colorArea
      anchors.fill: parent
      preventStealing: true
      cursorShape: Qt.CrossCursor
      onPressed: function(mouse) { picker.updateArea(mouse.x, mouse.y) }
      onPositionChanged: function(mouse) { if (pressed) picker.updateArea(mouse.x, mouse.y) }
      onReleased: {
        // Keep the hue selected on the strip even for a neutral shade.
        picker.picked(picker.previewHex())
      }
      onCanceled: picker.reset()
    }
    Rectangle {
      anchors.fill: parent
      radius: parent.radius
      color: "transparent"
      visible: square.keyboardEditing || picker.keyboardTarget === square
      border.width: square.keyboardEditing ? 2 : 1
      border.color: square.keyboardEditing ? Commons.Color.accent : picker.foreground
    }
  }

  Rectangle {
    id: strip
    width: parent.width
    height: Style.space(16)
    radius: Style.cornerRadius
    clip: true
    gradient: Gradient {
      orientation: Gradient.Horizontal
      GradientStop { position: 0; color: "#ff0000" }
      GradientStop { position: 1 / 6; color: "#ffff00" }
      GradientStop { position: 2 / 6; color: "#00ff00" }
      GradientStop { position: 3 / 6; color: "#00ffff" }
      GradientStop { position: 4 / 6; color: "#0000ff" }
      GradientStop { position: 5 / 6; color: "#ff00ff" }
      GradientStop { position: 1; color: "#ff0000" }
    }
    readonly property bool keyboardEditing: picker.editingItem === strip
    function keyboardActivate() { picker.editRequested(strip) }
    function keyboardAdjust(dx, dy) {
      picker.hue = (picker.hue + (dx || -dy) / 48 + 1) % 1
      hexInput.text = picker.previewHex()
    }
    function keyboardCommit() { picker.commitDraft() }
    function keyboardCancel() { picker.reset() }
    Rectangle {
      x: picker.hue * (strip.width - width)
      width: Style.space(7)
      height: parent.height
      radius: Style.space(2)
      color: "transparent"
      border.width: 2
      border.color: "white"
    }
    MouseArea {
      id: hueArea
      anchors.fill: parent
      preventStealing: true
      cursorShape: Qt.PointingHandCursor
      onPressed: function(mouse) { picker.updateHue(mouse.x) }
      onPositionChanged: function(mouse) { if (pressed) picker.updateHue(mouse.x) }
      onReleased: picker.picked(picker.previewHex())
      onCanceled: picker.reset()
    }
    Rectangle {
      anchors.fill: parent
      radius: parent.radius
      color: "transparent"
      visible: strip.keyboardEditing || picker.keyboardTarget === strip
      border.width: strip.keyboardEditing ? 2 : 1
      border.color: strip.keyboardEditing ? Commons.Color.accent : picker.foreground
    }
  }

  Row {
    width: parent.width
    spacing: Style.space(6)
    Rectangle {
      width: hexInput.height
      height: width
      anchors.verticalCenter: parent.verticalCenter
      radius: Style.cornerRadius
      color: picker.preview
      border.width: 1
      border.color: picker.foreground
    }
    TextField {
      id: hexInput
      hasCursor: picker.keyboardTarget === hexInput
      function keyboardActivate() {
        forceActiveFocus()
        selectAll()
      }
      width: parent.width - height - parent.spacing - (applyButton.visible ? applyButton.width + parent.spacing : 0)
      anchors.verticalCenter: parent.verticalCenter
      maximumLength: 7
      placeholderText: "#RRGGBB"
      foreground: picker.foreground
      font.family: picker.fontFamily
      selectByMouse: true
      Keys.onEscapePressed: {
        picker.reset()
        picker.editingDone()
      }
      onTextEdited: {
        const hex = text.toLowerCase()
        picker.readHex(hex)
        if (picker.liveDraft && picker.validHex(hex)) picker.picked(hex)
      }
      onAccepted: if (picker.apply()) picker.editingDone()
    }
    Button {
      id: applyButton
      hasCursor: picker.keyboardTarget === applyButton
      function keyboardActivate() { clicked() }
      visible: !picker.liveDraft
      text: "Set color"
      bordered: true
      foreground: picker.foreground
      fontFamily: picker.fontFamily
      onClicked: picker.apply()
    }
  }
}
