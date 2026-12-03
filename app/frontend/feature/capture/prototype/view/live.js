const CHANNELS = ["body", "left", "right"];
export const LIVE_INTERVAL = 200;

// 高频数字直接更新，保留预览节点和表单焦点。
export function createLiveUpdater(backend) {
  let readings = {};
  let lastReadAt = 0;

  return function updateLive() {
    const time = Date.now();
    if (time - lastReadAt >= LIVE_INTERVAL) {
      readings = backend.telemetryReadings();
      lastReadAt = time;
    }
    setLiveText("rec-elapsed", backend.fmt.mmss(backend.elapsed()));
    for (const channel of CHANNELS) {
      const reading = readings[channel];
      let text = "—";
      if (reading?.hz != null) text = `${reading.hz.toFixed(1)} Hz · ${reading.age} ms`;
      else if (reading?.age != null) text = `超时 · ${reading.age} ms`;
      setLiveText(`tele-${channel}`, text);
    }
    const fault = CHANNELS.map((channel) => readings[channel]).find((reading) => reading && reading.hz == null && reading.age != null);
    setLiveText("fault-age", fault ? `${fault.age} ms` : "—");
  };
}

function setLiveText(key, text) {
  for (const node of document.querySelectorAll(`[data-live="${key}"]`)) {
    if (node.textContent !== text) node.textContent = text;
  }
}
