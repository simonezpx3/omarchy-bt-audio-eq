import QtQuick
import Quickshell.Io

Item {
  id: wrapper
  visible: false
  width: 0
  height: 0

  property alias command: proc.command
  property alias running: proc.running
  property int maxOutBytes: 131072
  property int maxErrBytes: 8192
  property int timeoutMs: 15000
  property string outBuf: ""
  property string errBuf: ""
  property bool overflowed: false
  property bool timedOut: false

  signal finished(string stdoutText, string stderrText, bool wasOverflowed)

  function signal(sig) {
    proc.signal(sig);
  }

  Timer {
    id: deadlineTimer
    interval: Math.max(1000, wrapper.timeoutMs)
    repeat: false
    onTriggered: {
      if (proc.running) {
        wrapper.timedOut = true;
        proc.signal(15);
        killTimer.restart();
      }
    }
  }

  Timer {
    id: killTimer
    interval: 2000
    repeat: false
    onTriggered: {
      if (proc.running) {
        proc.signal(9);
      }
    }
  }

  Process {
    id: proc

    onStarted: {
      wrapper.outBuf = "";
      wrapper.errBuf = "";
      wrapper.overflowed = false;
      wrapper.timedOut = false;
      if (wrapper.timeoutMs > 0) {
        deadlineTimer.restart();
      }
    }

    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        if (wrapper.overflowed) return;
        wrapper.outBuf += chunk;
        if (wrapper.outBuf.length > wrapper.maxOutBytes) {
          wrapper.overflowed = true;
          wrapper.outBuf = "";
          proc.signal(15);
          killTimer.restart();
        }
      }
    }

    stderr: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        if (wrapper.errBuf.length < wrapper.maxErrBytes) {
          wrapper.errBuf += chunk.slice(0, wrapper.maxErrBytes - wrapper.errBuf.length);
        }
      }
    }

    onExited: function(code, status) {
      deadlineTimer.stop();
      killTimer.stop();
      const out = wrapper.outBuf.trim();
      let err = wrapper.errBuf.trim();
      if (wrapper.timedOut && err.length === 0) {
        err = "Command timed out";
      }
      const ovf = wrapper.overflowed;
      wrapper.outBuf = "";
      wrapper.errBuf = "";
      wrapper.finished(out, err, ovf);
    }
  }

  Component.onDestruction: {
    deadlineTimer.stop();
    killTimer.stop();
    if (proc.running) {
      proc.signal(15);
    }
  }
}
