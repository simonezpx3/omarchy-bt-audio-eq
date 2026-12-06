import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import qs.Commons
import qs.Ui

BorderSurface {
  id: slidersRoot
  required property var hostWidget
  required property var eq
  required property var eqLabels
  required property color foreground
  required property color background
  required property color accent
  required property string uiFont

  Layout.fillWidth: true
  implicitHeight: eqRow.implicitHeight + Style.space(14)
  radius: Style.cornerRadius
  color: Qt.rgba(slidersRoot.foreground.r, slidersRoot.foreground.g, slidersRoot.foreground.b, 0.03)
  borderSpec: Border.controlSpec("normal", slidersRoot.foreground, slidersRoot.accent)

  Connections {
    target: slidersRoot.hostWidget
    function onSpectrumLevelsChanged() {
      spectrumCanvas.requestPaint();
    }
  }

  Canvas {
    id: spectrumCanvas
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.top: parent.top
    anchors.bottom: parent.bottom
    anchors.leftMargin: Style.space(10)
    anchors.rightMargin: Style.space(10)
    anchors.topMargin: Style.space(26)
    anchors.bottomMargin: Style.space(24)
    antialiasing: true
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()

    onPaint: {
      const ctx = getContext("2d");
      ctx.clearRect(0, 0, width, height);
      const lvls = slidersRoot.hostWidget ? slidersRoot.hostWidget.spectrumLevels : [];
      const peaks = slidersRoot.hostWidget ? slidersRoot.hostWidget.spectrumPeaks : [];
      if (!lvls || lvls.length < 2 || width <= 0 || height <= 0) return;

      const n = lvls.length;
      const c = slidersRoot.accent;

      function makePoints(arr) {
        let maxV = 0;
        const pts = [];
        for (let i = 0; i < n; i++) {
          const v = Math.max(0, Math.min(1, Number(arr[i])));
          if (v > maxV) maxV = v;
          pts.push({
            x: (i / (n - 1)) * width,
            y: height - v * (height - 2) - 1
          });
        }
        return { pts: pts, maxV: maxV };
      }

      function traceSpline(pts) {
        ctx.beginPath();
        ctx.moveTo(pts[0].x, pts[0].y);
        for (let i = 1; i < n - 1; i++) {
          const midX = (pts[i].x + pts[i + 1].x) / 2;
          const midY = (pts[i].y + pts[i + 1].y) / 2;
          ctx.quadraticCurveTo(pts[i].x, pts[i].y, midX, midY);
        }
        ctx.lineTo(pts[n - 1].x, pts[n - 1].y);
      }

      if (peaks && peaks.length === n) {
        const pk = makePoints(peaks);
        if (pk.maxV >= 0.005) {
          traceSpline(pk.pts);
          ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.28);
          ctx.lineWidth = 1.0;
          ctx.stroke();
        }
      }

      const live = makePoints(lvls);
      if (live.maxV < 0.005) return;

      const grad = ctx.createLinearGradient(0, 0, 0, height);
      grad.addColorStop(0, Qt.rgba(c.r, c.g, c.b, 0.22));
      grad.addColorStop(1, Qt.rgba(c.r, c.g, c.b, 0.02));

      traceSpline(live.pts);
      ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.14);
      ctx.lineWidth = 4.5;
      ctx.stroke();

      traceSpline(live.pts);
      ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.65);
      ctx.lineWidth = 1.5;
      ctx.stroke();

      ctx.lineTo(width, height);
      ctx.lineTo(0, height);
      ctx.closePath();
      ctx.fillStyle = grad;
      ctx.fill();
    }
  }

  RowLayout {
    id: eqRow
    anchors.fill: parent
    anchors.margins: Style.space(8)
    spacing: 2

    Repeater {
      model: 10
      delegate: ColumnLayout {
        id: bandCol
        required property int index
        readonly property real externalVal: (slidersRoot.eq.bands && slidersRoot.eq.bands.length > index) ? Number(slidersRoot.eq.bands[index]) : 0
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        spacing: Style.space(4)

        Timer {
          id: eqDebounce
          interval: 60
          repeat: false
          onTriggered: {
            if (slidersRoot.hostWidget) {
              slidersRoot.hostWidget.setEqBandValue(bandCol.index, bandSlider.value);
            }
          }
        }

        Text {
          Layout.fillWidth: true
          horizontalAlignment: Text.AlignHCenter
          text: (bandSlider.value > 0 ? "+" : "") + bandSlider.value.toFixed(1)
          textFormat: Text.PlainText
          color: bandSlider.value !== 0 && slidersRoot.eq.enabled ? slidersRoot.accent : Qt.rgba(slidersRoot.foreground.r, slidersRoot.foreground.g, slidersRoot.foreground.b, 0.75)
          font.family: slidersRoot.uiFont
          font.pixelSize: Style.font.caption
          font.bold: bandSlider.value !== 0
          font.features: ({ "tnum": 1 })
        }

        Slider {
          id: bandSlider
          Layout.alignment: Qt.AlignHCenter
          Layout.preferredHeight: 112
          Layout.preferredWidth: 24
          orientation: Qt.Vertical
          from: -15
          to: 15
          stepSize: 0.5
          value: bandCol.externalVal

          Connections {
            target: bandCol
            function onExternalValChanged() {
              if (!bandSlider.pressed && Math.abs(bandSlider.value - bandCol.externalVal) > 0.01) {
                bandSlider.value = bandCol.externalVal;
              }
            }
          }

          onMoved: eqDebounce.restart()

          background: Rectangle {
            x: bandSlider.leftPadding + bandSlider.availableWidth / 2 - width / 2
            y: bandSlider.topPadding
            width: 4
            height: bandSlider.availableHeight
            radius: 2
            color: Qt.rgba(slidersRoot.foreground.r, slidersRoot.foreground.g, slidersRoot.foreground.b, 0.14)

            Rectangle {
              width: parent.width
              height: 1
              y: parent.height / 2
              color: Qt.rgba(slidersRoot.foreground.r, slidersRoot.foreground.g, slidersRoot.foreground.b, 0.35)
            }

            Rectangle {
              width: parent.width
              y: bandSlider.value >= 0
                ? (bandSlider.visualPosition * parent.height)
                : (parent.height / 2)
              height: Math.abs(bandSlider.visualPosition * parent.height - parent.height / 2)
              radius: 2
              color: slidersRoot.eq.enabled ? slidersRoot.accent : Qt.rgba(slidersRoot.foreground.r, slidersRoot.foreground.g, slidersRoot.foreground.b, 0.4)
            }
          }

          handle: Rectangle {
            x: bandSlider.leftPadding + bandSlider.availableWidth / 2 - width / 2
            y: bandSlider.topPadding + bandSlider.visualPosition * (bandSlider.availableHeight - height)
            width: 12
            height: 12
            radius: 6
            color: bandSlider.pressed ? slidersRoot.accent : slidersRoot.foreground
            border.width: 1
            border.color: slidersRoot.background
          }
        }

        Text {
          Layout.alignment: Qt.AlignHCenter
          text: slidersRoot.eqLabels[index]
          textFormat: Text.PlainText
          color: Qt.rgba(slidersRoot.foreground.r, slidersRoot.foreground.g, slidersRoot.foreground.b, 0.55)
          font.family: slidersRoot.uiFont
          font.pixelSize: Style.font.caption
        }
      }
    }
  }
}
