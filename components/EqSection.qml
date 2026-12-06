import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// 4. 10-BAND PIPEWIRE EQ
ColumnLayout {
  id: eqRoot
  property bool autoeqOpen: false
  required property var hostWidget
  required property var eq
  required property var eqPresets
  required property var eqLabels
  required property color foreground
  required property color background
  required property color accent
  required property string uiFont
  function focusSearch() { autoeqDrawer.focusSearch(); }
  Layout.fillWidth: true
  spacing: Style.space(6)

  // Dedicated full-width AutoEq row (search selector + ON/OFF toggle)
  RowLayout {
    Layout.fillWidth: true
    spacing: Style.space(6)

    CursorSurface {
      Layout.fillWidth: true
      implicitHeight: autoeqBarRow.implicitHeight + Style.space(10)
      current: eqRoot.autoeqOpen
      hasCursor: autoeqBarMouse.containsMouse
      bordered: true
      foreground: eqRoot.foreground
      accent: eqRoot.accent

      RowLayout {
        id: autoeqBarRow
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: Style.space(8)
        anchors.rightMargin: Style.space(8)
        spacing: Style.space(8)

        Text {
          Layout.alignment: Qt.AlignVCenter
          text: "AutoEq"
          textFormat: Text.PlainText
          color: Qt.rgba(eqRoot.foreground.r, eqRoot.foreground.g, eqRoot.foreground.b, 0.65)
          font.family: eqRoot.uiFont
          font.pixelSize: Style.font.caption
          font.bold: true
        }

        Text {
          Layout.fillWidth: true
          Layout.alignment: Qt.AlignVCenter
          horizontalAlignment: Text.AlignRight
          elide: Text.ElideRight
          text: (eqRoot.eq && eqRoot.eq.autoeq) ? eqRoot.eq.autoeq : "Select headphones..."
          textFormat: Text.PlainText
          color: (eqRoot.eq.enabled && eqRoot.eq.autoeqActive) ? eqRoot.accent : eqRoot.foreground
          font.family: eqRoot.uiFont
          font.pixelSize: Style.font.caption
          font.bold: (eqRoot.eq.enabled && eqRoot.eq.autoeqActive)
        }

        Text {
          Layout.alignment: Qt.AlignVCenter
          text: eqRoot.autoeqOpen ? "▴" : "▾"
          textFormat: Text.PlainText
          color: eqRoot.autoeqOpen ? eqRoot.accent : Qt.rgba(eqRoot.foreground.r, eqRoot.foreground.g, eqRoot.foreground.b, 0.55)
          font.family: eqRoot.uiFont
          font.pixelSize: Style.font.caption
        }
      }

      MouseArea {
        id: autoeqBarMouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: {
          eqRoot.autoeqOpen = !eqRoot.autoeqOpen;
          if (eqRoot.autoeqOpen) {
            eqRoot.focusSearch();
          }
        }
      }
    }

    CursorSurface {
      readonly property bool aeqOn: Boolean(eqRoot.eq.enabled && eqRoot.eq.autoeqActive)
      implicitWidth: aeqToggleRow.implicitWidth + Style.space(14)
      implicitHeight: autoeqBarRow.implicitHeight + Style.space(10)
      current: aeqOn
      hasCursor: aeqToggleMouse.containsMouse
      bordered: true
      foreground: eqRoot.foreground
      accent: eqRoot.accent

      Row {
        id: aeqToggleRow
        anchors.centerIn: parent
        spacing: Style.space(5)

        Rectangle {
          width: 8
          height: 8
          radius: 4
          anchors.verticalCenter: parent.verticalCenter
          color: parent.parent.aeqOn ? Commons.Color.pick("success", "green") : Commons.Color.urgent
        }

        Text {
          anchors.verticalCenter: parent.verticalCenter
          text: parent.parent.aeqOn ? "ON" : "OFF"
          textFormat: Text.PlainText
          color: parent.parent.aeqOn ? eqRoot.accent : Qt.rgba(eqRoot.foreground.r, eqRoot.foreground.g, eqRoot.foreground.b, 0.7)
          font.family: eqRoot.uiFont
          font.pixelSize: Style.font.caption
          font.bold: true
        }
      }

      MouseArea {
        id: aeqToggleMouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: {
          if (!eqRoot.eq || !eqRoot.eq.autoeq) {
            eqRoot.autoeqOpen = true;
            autoeqDrawer.focusSearch();
            return;
          }
          if (eqRoot.hostWidget) eqRoot.hostWidget.toggleAutoEq();
        }
      }
    }
  }

  AutoEqDrawer {
    id: autoeqDrawer
    autoeqOpen: eqRoot.autoeqOpen
    hostWidget: eqRoot.hostWidget
    foreground: eqRoot.foreground
    accent: eqRoot.accent
    uiFont: eqRoot.uiFont
    onProfileApplied: eqRoot.autoeqOpen = false
    onEscapeRequested: eqRoot.autoeqOpen = false
  }

  RowLayout {
    Layout.fillWidth: true
    spacing: Style.space(6)
    readonly property bool preampOn: Boolean(eqRoot.eq && eqRoot.eq.enabled && eqRoot.eq.preampEnabled !== false)
    readonly property real preampVal: (eqRoot.eq && eqRoot.eq.preampDb !== undefined) ? Number(eqRoot.eq.preampDb) : 0.0

    BorderSurface {
      Layout.fillWidth: true
      implicitHeight: preampBarRow.implicitHeight + Style.space(10)
      radius: Style.cornerRadius
      color: Qt.rgba(eqRoot.foreground.r, eqRoot.foreground.g, eqRoot.foreground.b, 0.03)
      borderSpec: Border.controlSpec("normal", eqRoot.foreground, eqRoot.accent)

      RowLayout {
        id: preampBarRow
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: Style.space(8)
        anchors.rightMargin: Style.space(8)
        spacing: Style.space(8)

        Text {
          Layout.alignment: Qt.AlignVCenter
          text: "Auto-Preamp"
          textFormat: Text.PlainText
          color: Qt.rgba(eqRoot.foreground.r, eqRoot.foreground.g, eqRoot.foreground.b, 0.65)
          font.family: eqRoot.uiFont
          font.pixelSize: Style.font.caption
          font.bold: true
        }

        Text {
          Layout.fillWidth: true
          Layout.alignment: Qt.AlignVCenter
          horizontalAlignment: Text.AlignRight
          text: parent.parent.parent.preampOn ? (parent.parent.parent.preampVal.toFixed(1) + " dB") : "0.0 dB"
          textFormat: Text.PlainText
          color: (parent.parent.parent.preampOn && parent.parent.parent.preampVal < -0.05) ? eqRoot.accent : Qt.rgba(eqRoot.foreground.r, eqRoot.foreground.g, eqRoot.foreground.b, 0.55)
          font.family: eqRoot.uiFont
          font.pixelSize: Style.font.caption
          font.features: ({ "tnum": 1 })
        }
      }
    }

    CursorSurface {
      readonly property bool pOn: parent.preampOn
      implicitWidth: preampToggleRow.implicitWidth + Style.space(14)
      implicitHeight: preampBarRow.implicitHeight + Style.space(10)
      current: pOn
      hasCursor: preampToggleMouse.containsMouse
      bordered: true
      foreground: eqRoot.foreground
      accent: eqRoot.accent

      Row {
        id: preampToggleRow
        anchors.centerIn: parent
        spacing: Style.space(5)

        Rectangle {
          width: 8
          height: 8
          radius: 4
          anchors.verticalCenter: parent.verticalCenter
          color: parent.parent.pOn ? Commons.Color.pick("success", "green") : Commons.Color.urgent
        }

        Text {
          anchors.verticalCenter: parent.verticalCenter
          text: parent.parent.pOn ? "ON" : "OFF"
          textFormat: Text.PlainText
          color: parent.parent.pOn ? eqRoot.accent : Qt.rgba(eqRoot.foreground.r, eqRoot.foreground.g, eqRoot.foreground.b, 0.7)
          font.family: eqRoot.uiFont
          font.pixelSize: Style.font.caption
          font.bold: true
        }
      }

      MouseArea {
        id: preampToggleMouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: {
          if (eqRoot.hostWidget) eqRoot.hostWidget.togglePreamp();
        }
      }
    }
  }

  GridLayout {
    Layout.fillWidth: true
    columns: 3
    rowSpacing: Style.space(6)
    columnSpacing: Style.space(6)

    Repeater {
      model: eqRoot.eqPresets
      delegate: CursorSurface {
        required property string modelData
        readonly property bool isPreset: eqRoot.eq.enabled && eqRoot.eq.preset === modelData

        Layout.fillWidth: true
        implicitHeight: presetTxt.implicitHeight + Style.space(8)
        current: isPreset
        hasCursor: presetMouse.containsMouse
        bordered: true
        foreground: eqRoot.foreground
        accent: eqRoot.accent

        Text {
          id: presetTxt
          anchors.centerIn: parent
          text: modelData
          textFormat: Text.PlainText
          color: isPreset ? eqRoot.accent : eqRoot.foreground
          font.family: eqRoot.uiFont
          font.pixelSize: Style.font.caption
          font.bold: isPreset
        }

        MouseArea {
          id: presetMouse
          anchors.fill: parent
          hoverEnabled: true
          cursorShape: Qt.PointingHandCursor
          onClicked: {
            if (eqRoot.hostWidget) eqRoot.hostWidget.setEqPreset(modelData);
          }
        }

        Item {
          visible: modelData === "Custom" && isPreset
          anchors.right: parent.right
          anchors.rightMargin: Style.space(6)
          anchors.verticalCenter: parent.verticalCenter
          width: Style.space(20)
          height: parent.height

          Text {
            id: customResetIcon
            anchors.centerIn: parent
            text: "󰑐"
            textFormat: Text.PlainText
            color: customResetMouse.containsMouse ? eqRoot.accent : Qt.rgba(eqRoot.foreground.r, eqRoot.foreground.g, eqRoot.foreground.b, 0.7)
            font.family: eqRoot.uiFont
            font.pixelSize: Style.font.bodySmall
            font.bold: true
            transformOrigin: Item.Center

            RotationAnimator {
              id: customResetSpinner
              target: customResetIcon
              from: 0
              to: 360
              duration: Style.duration(280)
              running: false
            }
          }

          MouseArea {
            id: customResetMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: {
              if (Style.duration(280) > 0) customResetSpinner.restart();
              if (eqRoot.hostWidget) eqRoot.hostWidget.resetCustomEq();
            }
          }
        }
      }
    }
  }

  EqSlidersCard {
    hostWidget: eqRoot.hostWidget
    eq: eqRoot.eq
    eqLabels: eqRoot.eqLabels
    foreground: eqRoot.foreground
    background: eqRoot.background
    accent: eqRoot.accent
    uiFont: eqRoot.uiFont
  }
}
