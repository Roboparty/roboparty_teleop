"""Exercise the embedded Viser lifecycle without starting ROS or a viewer."""
from pathlib import Path
import subprocess

from test_frontend_settings import node


def test_preview_loads_only_the_current_live_viewer_and_preserves_its_camera():
    source = (Path(__file__).resolve().parents[1] / "static/app.js").read_text()
    preview = source[source.index("function localPreviewUrl"):source.index("function renderSetup(run)")]
    script = """
const assert = require('node:assert/strict');
const location = new URL('http://localhost:8090');
let connected = true, src = null;
const loads = [], els = {};
const $ = id => els[id] ??= {classList: {toggle() {}}};
const show = (el, on) => { el.visible = on; };
els.previewFrame = {
  getAttribute: () => src, removeAttribute: () => { src = null; },
  set src(value) { loads.push(value); src = value; },
};
""" + preview + """
const url = 'http://127.0.0.1:8187'; // Reported port can differ from the YAML default.
const run = {teleop: {preview_url: url}, mock: false};
for (const status of ['idle', 'starting', 'stopping', 'exited', 'failed']) {
  renderPreview({...run, status});
  assert.equal($('posePreview').visible, false);
  assert.equal(src, null);
}
run.status = 'running';
for (const absent of [null, 'https://example.org', location.origin]) {
  renderPreview({...run, teleop: {preview_url: absent}});
  assert.equal($('previewEmpty').visible, true);
  assert.equal(src, null);
}
renderPreview({...run, mock: true});
assert.match($('previewMessage').textContent, /模拟/);
assert.deepEqual(loads, []);
renderPreview(run); renderPreview(run);
assert.equal($('previewFrame').visible, true);
assert.deepEqual(loads, [url]); // No iframe navigation on repeated state/clock renders.
connected = false; renderPreview(run);
assert.equal(src, null);
connected = true; renderPreview(run);
assert.equal(src, url);
renderPreview({...run, status: 'exited'});
assert.equal(src, null);
"""
    subprocess.run([node(), "-e", script], check=True, timeout=5)
