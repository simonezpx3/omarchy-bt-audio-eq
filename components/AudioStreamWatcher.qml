import QtQuick
import Quickshell.Io

Item {
  id: watcherRoot
  visible: false
  width: 0
  height: 0

  required property var hostWidget
  property bool activeSpectrum: false
  property string spectrumScriptPath: ""
  property int maxLineBytes: 4096
  property string pactlBuf: ""
  property string spectrumBuf: ""
  property bool pactlDropUntilNl: false
  property bool spectrumDropUntilNl: false

  function consumeBoundedLines(chunk, bufKey, dropKey, onLine) {
    let text = String(chunk || "");
    if (watcherRoot[dropKey]) {
      const nl = text.indexOf("\n");
      if (nl === -1) return;
      watcherRoot[dropKey] = false;
      text = text.slice(nl + 1);
    }
    let acc = watcherRoot[bufKey] + text;
    if (acc.length > watcherRoot.maxLineBytes && acc.indexOf("\n") === -1) {
      watcherRoot[bufKey] = "";
      watcherRoot[dropKey] = true;
      return;
    }
    let start = 0;
    while (true) {
      const idx = acc.indexOf("\n", start);
      if (idx === -1) break;
      const line = acc.slice(start, idx).trim();
      start = idx + 1;
      if (line.length > 0 && line.length <= watcherRoot.maxLineBytes) {
        onLine(line);
      }
    }
    const tail = acc.slice(start);
    if (tail.length > watcherRoot.maxLineBytes) {
      watcherRoot[bufKey] = "";
      watcherRoot[dropKey] = true;
    } else {
      watcherRoot[bufKey] = tail;
    }
  }

  onActiveSpectrumChanged: {
    if (activeSpectrum) {
      spectrumRestartTimer.stop();
      if (!spectrumProc.running && spectrumScriptPath.length > 0) {
        spectrumProc.running = true;
      }
    } else {
      spectrumRestartTimer.stop();
      if (spectrumProc.running) {
        spectrumProc.signal(15);
      }
      watcherRoot.spectrumBuf = "";
      watcherRoot.spectrumDropUntilNl = false;
      if (watcherRoot.hostWidget) {
        watcherRoot.hostWidget.resetSpectrum();
      }
    }
  }

  Timer {
    id: subscribeDebounce
    interval: 250
    repeat: false
    onTriggered: {
      if (watcherRoot.hostWidget) {
        watcherRoot.hostWidget.syncAudio();
      }
    }
  }

  Timer {
    id: pactlRestartTimer
    interval: 2000
    repeat: false
    onTriggered: {
      if (!pactlSubscribeProc.running) {
        pactlSubscribeProc.running = true;
      }
    }
  }

  Timer {
    id: spectrumRestartTimer
    interval: 1000
    repeat: false
    onTriggered: {
      if (watcherRoot.activeSpectrum && !spectrumProc.running && watcherRoot.spectrumScriptPath.length > 0) {
        spectrumProc.running = true;
      }
    }
  }

  Process {
    id: pactlSubscribeProc
    command: ["/usr/bin/env", "LC_ALL=C", "pactl", "subscribe"]
    running: true
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        watcherRoot.consumeBoundedLines(chunk, "pactlBuf", "pactlDropUntilNl", function(line) {
          if (line.indexOf("on card") !== -1 || line.indexOf("on sink") !== -1) {
            subscribeDebounce.restart();
          }
        });
      }
    }
    onExited: {
      watcherRoot.pactlBuf = "";
      watcherRoot.pactlDropUntilNl = false;
      pactlRestartTimer.restart();
    }
  }

  Process {
    id: spectrumProc
    running: false
    command: ["/usr/bin/python3", "-I", "-B", watcherRoot.spectrumScriptPath]
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        watcherRoot.consumeBoundedLines(chunk, "spectrumBuf", "spectrumDropUntilNl", function(line) {
          if (watcherRoot.hostWidget) {
            watcherRoot.hostWidget.applySpectrumLine(line);
          }
        });
      }
    }
    onExited: {
      watcherRoot.spectrumBuf = "";
      watcherRoot.spectrumDropUntilNl = false;
      if (watcherRoot.activeSpectrum) {
        spectrumRestartTimer.restart();
      } else if (watcherRoot.hostWidget) {
        watcherRoot.hostWidget.resetSpectrum();
      }
    }
  }

  Component.onDestruction: {
    subscribeDebounce.stop();
    pactlRestartTimer.stop();
    spectrumRestartTimer.stop();
    if (pactlSubscribeProc.running) pactlSubscribeProc.signal(15);
    if (spectrumProc.running) spectrumProc.signal(15);
  }
}
