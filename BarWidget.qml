import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import qs.Commons as Commons
import qs.Ui
import "components"

BarWidget {
  id: root
  moduleName: "simonez.btquality"

  property alias anchorButton: button
  property bool opened: false
  property bool waveOverlayEnabled: false
  property var spectrumLevels: [0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0]
  property var spectrumPeaks: [0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0]
  property bool busy: false
  property string currentQuality: "mq"
  property string currentLabel: "MQ"
  property bool qualityConfigurable: true
  property var qualityOptions: []
  property string qualityNote: ""
  property var rateOptions: []
  property int activeRate: 48000
  property string deviceName: ""
  property string activeProfile: ""
  property var adapters: []
  property var codecs: []
  property string lastError: ""
  property var autoeqResults: []
  property bool autoeqSearching: false
  property var eqState: ({
    enabled: false,
    preset: "Flat",
    autoeq: "",
    preampEnabled: true,
    preampDb: 0.0,
    bands: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
  })
  property var telemetry: ({
    codec: "",
    sample: "",
    liveQuality: "",
    volume: -1,
    muted: false,
    streamState: "",
    quant: 0,
    rate: 0,
    busy: "",
    xruns: 0,
    usbPower: "",
    usbStatus: "",
    adapterHw: "",
    battery: null,
    batteryLeft: null,
    batteryRight: null,
    batteryCase: null
  })

  readonly property string scriptPath: Qt.resolvedUrl("scripts/bt_ldac_quality.py").toString().replace(/^file:\/\//, "")

  function safeTooltipText(val, maxLen) {
    const limit = maxLen || 80;
    return String(val || "").replace(/[<>&\r\n]/g, "").slice(0, limit);
  }

  function applyStatus(rawText) {
    try {
      const data = JSON.parse(rawText);
      if (data.quality !== undefined) root.currentQuality = String(data.quality);
      if (data.label) root.currentLabel = String(data.label);
      root.qualityConfigurable = (data.qualityConfigurable !== undefined) ? Boolean(data.qualityConfigurable) : true;
      root.qualityOptions = data.qualityOptions ? data.qualityOptions : [];
      root.qualityNote = data.qualityNote ? String(data.qualityNote) : "";
      root.rateOptions = data.rateOptions ? data.rateOptions : [];
      if (data.activeRate !== undefined) root.activeRate = Number(data.activeRate);
      root.deviceName = data.device ? String(data.device) : "";
      root.activeProfile = data.profile ? String(data.profile) : "";
      root.adapters = data.adapters ? data.adapters : [];
      root.codecs = data.codecs ? data.codecs : [];
      root.lastError = data.error ? String(data.error) : "";
      if (data.telemetry) {
        root.telemetry = data.telemetry;
      }
      if (data.eq) {
        root.eqState = data.eq;
      }
    } catch (e) {
      root.lastError = "Invalid status response";
    }
  }

  function refresh() {
    if (statusProc.running || setProc.running) return;
    statusProc.command = ["python3", "-B", root.scriptPath, "get"];
    statusProc.running = true;
  }

  function setQuality(mode) {
    if (setProc.running) return;
    root.busy = true;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "set", String(mode)];
    setProc.running = true;
  }

  function setCodec(profileName) {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "codec-set", String(profileName)];
    setProc.running = true;
  }

  function setSampleRate(hz) {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "rate-set", String(hz)];
    setProc.running = true;
  }

  function setAdapter(hciName) {
    if (setProc.running) return;
    root.busy = true;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "adapter-set", String(hciName)];
    setProc.running = true;
  }

  function setAdapterPower(hciName, enabled) {
    if (setProc.running) return;
    root.busy = true;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "adapter-power", String(hciName), enabled ? "on" : "off"];
    setProc.running = true;
  }

  function toggleEq() {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "eq-toggle"];
    setProc.running = true;
  }

  function setEqPreset(name) {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "eq-preset", String(name)];
    setProc.running = true;
  }

  function adjustEqBand(idx, delta) {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "eq-band", String(idx), String(delta)];
    setProc.running = true;
  }

  function setEqBandValue(idx, val) {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "eq-set", String(idx), String(val)];
    setProc.running = true;
  }

  function saveCustomEq() {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "eq-save-custom"];
    setProc.running = true;
  }

  function resetCustomEq() {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "eq-reset-custom"];
    setProc.running = true;
  }

  function searchAutoEq(query) {
    if (autoeqSearchProc.running) return;
    root.autoeqSearching = true;
    root.lastError = "";
    autoeqSearchProc.command = ["python3", "-B", root.scriptPath, "autoeq-search", String(query)];
    autoeqSearchProc.running = true;
  }

  function applyAutoEq(relPath, label) {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "autoeq-apply", String(relPath), String(label)];
    setProc.running = true;
  }

  function toggleWaveOverlay() {
    root.waveOverlayEnabled = !root.waveOverlayEnabled;
  }

  function toggleAutoEq() {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "autoeq-toggle"];
    setProc.running = true;
  }

  function togglePreamp() {
    if (setProc.running) return;
    root.lastError = "";
    setProc.command = ["python3", "-B", root.scriptPath, "preamp-toggle"];
    setProc.running = true;
  }

  function open() {
    root.opened = true;
    root.refresh();
    if (panelLoader.item) {
      panelLoader.item.open();
    }
  }

  function close() {
    if (panelLoader.item) {
      panelLoader.item.close();
    }
    root.opened = false;
  }

  function toggle() {
    if (root.opened) {
      root.close();
    } else {
      root.open();
    }
  }

  function togglePanel() {
    root.toggle();
  }

  readonly property bool popoutSwitchClosing: panelLoader.item ? panelLoader.item.popoutSwitchClosing === true : false

  function closeForPopoutSwitch() {
    if (panelLoader.item) {
      panelLoader.item.closeForPopoutSwitch();
    }
    root.opened = false;
  }

  function injectPanel() {
    const target = panelLoader.item;
    if (!target) return;
    if ("bar" in target) target.bar = root.bar;
    if ("settings" in target) target.settings = root.settings;
    if ("anchorItem" in target) target.anchorItem = button;
    if ("hostWidget" in target) target.hostWidget = root;
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  onBarChanged: injectPanel()
  onSettingsChanged: injectPanel()

  BoundedProcess {
    id: statusProc
    onFinished: function(stdoutText, stderrText, wasOverflowed) {
      if (!wasOverflowed && stdoutText.length > 0) {
        root.applyStatus(stdoutText);
      }
    }
  }

  BoundedProcess {
    id: setProc
    onFinished: function(stdoutText, stderrText, wasOverflowed) {
      root.busy = false;
      if (!wasOverflowed && stdoutText.length > 0) {
        root.applyStatus(stdoutText);
      } else if (stderrText.length > 0 && root.lastError.length === 0) {
        root.lastError = stderrText;
      }
    }
  }

  BoundedProcess {
    id: autoeqSearchProc
    onFinished: function(stdoutText, stderrText, wasOverflowed) {
      root.autoeqSearching = false;
      if (wasOverflowed || stdoutText.length === 0) {
        if (wasOverflowed) root.lastError = "AutoEq search response exceeded limit";
        return;
      }
      try {
        const data = JSON.parse(stdoutText);
        root.autoeqResults = data.results ? data.results : [];
        if (data.error) root.lastError = String(data.error);
      } catch (e) {
        root.lastError = "Invalid AutoEq search response";
      }
    }
  }

  Timer {
    interval: 2000
    running: root.opened
    repeat: true
    onTriggered: root.refresh()
  }

  Timer {
    id: subscribeDebounce
    interval: 250
    repeat: false
    onTriggered: root.refresh()
  }

  Timer {
    id: pactlRestartTimer
    interval: 2000
    repeat: false
    onTriggered: {
      if (!pactlSubscribeProc.running) pactlSubscribeProc.running = true;
    }
  }

  Process {
    id: pactlSubscribeProc
    command: ["pactl", "subscribe"]
    running: true
    stdout: SplitParser {
      onRead: function(line) {
        if (line.indexOf("on card") !== -1 || line.indexOf("on sink") !== -1) {
          subscribeDebounce.restart();
        }
      }
    }
    onExited: pactlRestartTimer.restart()
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: {
      const xruns = (root.telemetry && root.telemetry.xruns > 0) ? ("!" + root.telemetry.xruns) : "";
      if (!root.deviceName) {
        if (root.busy) return (root.bar && root.bar.vertical) ? "..." : "EQ ...";
        return "EQ" + (xruns ? (" " + xruns) : "");
      }
      const c = (root.telemetry && root.telemetry.codec) ? root.telemetry.codec : "LDAC";
      if (root.busy) return (root.bar && root.bar.vertical) ? "..." : (c + " ...");
      if (!root.qualityConfigurable) {
        return c + (xruns ? (" " + xruns) : "");
      }
      if (root.bar && root.bar.vertical) return root.currentLabel + xruns;
      return c + " " + root.currentLabel + (xruns ? (" " + xruns) : "");
    }
    labelVisible: false
    fixedWidth: (root.bar && root.bar.vertical) ? -1 : Commons.Style.bar.iconSlot
    fixedHeight: (root.bar && root.bar.vertical) ? Commons.Style.bar.iconSlot : -1
    keepSpace: true
    hasVisualContent: true
    active: root.opened
    horizontalMargin: 8.5

    Item {
      id: pillIconSlot
      anchors.centerIn: parent
      width: Commons.Style.bar.iconSize
      height: Commons.Style.bar.iconSize
      scale: button.pressScale

      Image {
        id: barIcon
        anchors.fill: parent
        source: Qt.resolvedUrl(root.deviceName ? "assets/headphones.svg" : "assets/eq-bars.svg")
        sourceSize.width: Commons.Style.bar.iconSize * 2
        sourceSize.height: Commons.Style.bar.iconSize * 2
        smooth: true
        asynchronous: true
        visible: false
        layer.enabled: true
      }

      Rectangle {
        anchors.fill: barIcon
        color: button.active && button.useActiveColor ? button.activeColor : button.foreground
        layer.enabled: true
        layer.effect: MultiEffect {
          maskEnabled: true
          maskSource: barIcon
          maskThresholdMin: 0.5
          maskSpreadAtMin: 1.0
        }
      }
    }

    tooltipText: {
      const codec = root.safeTooltipText((root.telemetry && root.telemetry.codec) ? root.telemetry.codec : "LDAC", 24);
      const waveState = root.waveOverlayEnabled ? "ON" : "OFF";
      if (!root.deviceName) {
        const sysDev = root.safeTooltipText((root.telemetry && root.telemetry.systemDevice) ? root.telemetry.systemDevice : "System Audio", 64);
        const sample = root.safeTooltipText((root.telemetry && root.telemetry.sample) ? root.telemetry.sample : "", 32);
        return sysDev + "\n" + codec + (sample ? (" · " + sample) : "") + "\nLeft click: Open panel · Right click: Wave (" + waveState + ")";
      }
      const dev = root.safeTooltipText(root.deviceName, 48) + " (" + root.safeTooltipText(root.activeProfile || "no profile", 24) + ")";
      const liveQ = root.safeTooltipText((root.telemetry && root.telemetry.liveQuality) ? root.telemetry.liveQuality.toUpperCase() : "?", 16);
      const xruns = root.telemetry ? (root.telemetry.xruns || 0) : 0;
      const qInfo = root.qualityConfigurable ? ("Conf: " + root.safeTooltipText(root.currentLabel, 16)) : root.safeTooltipText(root.qualityNote || "Fixed profile", 40);
      let batInfo = "";
      if (root.telemetry && root.telemetry.battery !== null && root.telemetry.battery !== undefined && root.telemetry.battery >= 0) {
        batInfo = " · " + root.telemetry.battery + "%";
        const parts = [];
        if (root.telemetry.batteryLeft !== null && root.telemetry.batteryLeft !== undefined) parts.push("L" + root.telemetry.batteryLeft);
        if (root.telemetry.batteryRight !== null && root.telemetry.batteryRight !== undefined) parts.push("R" + root.telemetry.batteryRight);
        if (root.telemetry.batteryCase !== null && root.telemetry.batteryCase !== undefined) parts.push("C" + root.telemetry.batteryCase);
        if (parts.length > 0) batInfo += " (" + parts.join(" ") + ")";
      }
      return "Bluetooth " + codec + " // " + qInfo + " · Live: " + liveQ + "\n" + dev + root.safeTooltipText(batInfo, 32) + " · ERR: " + xruns + "\nLeft click: Switch quality · Right click: Wave (" + waveState + ")";
    }

    onPressed: function(btn) {
      if (btn === Qt.RightButton || btn === 3) {
        root.toggleWaveOverlay();
      } else {
        root.togglePanel();
      }
    }
  }

  Process {
    id: spectrumProc
    running: root.opened || root.waveOverlayEnabled
    command: ["python3", "-B", Qt.resolvedUrl("scripts/live_spectrum.py").toString().replace(/^file:\/\//, "")]
    stdout: SplitParser {
      onRead: function(line) {
        try {
          const arr = JSON.parse(line);
          if (Array.isArray(arr) && arr.length === 32) {
            const prev = root.spectrumPeaks;
            const nextPeaks = [];
            for (let i = 0; i < 32; i++) {
              const p = (prev && prev.length === 32) ? Number(prev[i]) : 0;
              nextPeaks.push(Math.max(Number(arr[i]), Math.max(0, p - 0.006)));
            }
            root.spectrumPeaks = nextPeaks;
            root.spectrumLevels = arr;
          }
        } catch (e) {}
      }
    }
    onRunningChanged: {
      if (!running) {
        const z = [0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0];
        root.spectrumPeaks = z;
        root.spectrumLevels = z;
      }
    }
  }

  Loader {
    id: waveOverlayLoader
    active: root.waveOverlayEnabled
    source: Qt.resolvedUrl("components/WaveOverlay.qml")
    onLoaded: {
      if (item) item.hostWidget = root;
    }
  }

  Loader {
    id: panelLoader
    active: root.opened
    source: Qt.resolvedUrl("Panel.qml")
    visible: false
    onLoaded: {
      root.injectPanel();
      if (root.opened && panelLoader.item) {
        panelLoader.item.open();
      }
    }
  }

  Component.onCompleted: root.refresh()
}
