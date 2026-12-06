import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons as Commons

PanelWindow {
  id: waveRoot
  property var hostWidget: null
  screen: (waveRoot.hostWidget && waveRoot.hostWidget.bar && waveRoot.hostWidget.bar.screen) ? waveRoot.hostWidget.bar.screen : (Quickshell.screens.length > 0 ? Quickshell.screens[0] : null)

  anchors {
    bottom: true
  }
  implicitWidth: 1140
  implicitHeight: 180
  color: "transparent"
  WlrLayershell.layer: WlrLayer.Overlay
  WlrLayershell.exclusiveZone: 0
  WlrLayershell.namespace: "omarchy-btquality-wave"
  mask: Region {}

  Connections {
    target: waveRoot.hostWidget
    function onSpectrumLevelsChanged() {
      waveCanvas.requestPaint();
    }
  }

  Canvas {
    id: waveCanvas
    anchors.fill: parent
    antialiasing: true
    renderTarget: Canvas.FramebufferObject
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()

    onPaint: {
      const ctx = getContext("2d");
      ctx.clearRect(0, 0, width, height);
      if (!waveRoot.hostWidget || width <= 0 || height <= 0) return;

      const lvls = waveRoot.hostWidget.spectrumLevels;
      const peaks = waveRoot.hostWidget.spectrumPeaks;
      if (!lvls || lvls.length < 2) return;

      const n = lvls.length;
      const gap = 0;
      const halfW = (width - gap) / 2;
      const c = (waveRoot.hostWidget && waveRoot.hostWidget.bar && waveRoot.hostWidget.bar.accent) ? waveRoot.hostWidget.bar.accent : Commons.Color.accent;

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

      function drawHalf(arr, isRight, isPeak) {
        let maxV = 0;
        const pts = [];
        const xStart = isRight ? (halfW + gap) : 0;
        for (let i = 0; i < n; i++) {
          const srcIdx = isRight ? i : (n - 1 - i);
          const taper = Math.pow(Math.sin(Math.PI * (i / (n - 1))), 0.45);
          const v = Math.max(0, Math.min(1, Number(arr[srcIdx]))) * taper;
          if (v > maxV) maxV = v;
          let y = height - v * (height - 8) - 1;
          if (isPeak) y = Math.max(1, y - 4);
          pts.push({
            x: xStart + (i / (n - 1)) * halfW,
            y: y
          });
        }
        if (maxV < 0.005) return;

        if (isPeak) {
          traceSpline(pts);
          ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.34);
          ctx.lineWidth = 1.1;
          ctx.stroke();
          return;
        }

        const grad = ctx.createLinearGradient(0, 0, 0, height);
        grad.addColorStop(0, Qt.rgba(c.r, c.g, c.b, 0.28));
        grad.addColorStop(1, Qt.rgba(c.r, c.g, c.b, 0.0));

        traceSpline(pts);
        ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.16);
        ctx.lineWidth = 8.0;
        ctx.stroke();

        traceSpline(pts);
        ctx.strokeStyle = Qt.rgba(c.r, c.g, c.b, 0.80);
        ctx.lineWidth = 1.8;
        ctx.stroke();

        ctx.lineTo(xStart + halfW, height);
        ctx.lineTo(xStart, height);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();
      }

      if (peaks && peaks.length === n) {
        drawHalf(peaks, false, true);
        drawHalf(peaks, true, true);
      }
      drawHalf(lvls, false, false);
      drawHalf(lvls, true, false);
    }
  }
}
