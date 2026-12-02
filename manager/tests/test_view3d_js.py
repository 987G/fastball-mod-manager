"""web/view3d.js (the 3D STADIUMS and ON A PLAYER viewer) under Node with a stand-in WebGL context: loading a second
model frees the first one's buffers and textures (a park's textures never pile up), and a lost context is reported and
stops drawing. Skipped where Node is not installed."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

VIEW3D = Path(__file__).resolve().parent.parent / "web" / "view3d.js"

HARNESS = r"""
const fs = require("fs");
const calls = { deleteTexture: 0, deleteBuffer: 0, createTexture: 0, draws: 0 };
const listeners = {};
const gl = new Proxy({}, { get(t, name) {
  if (name in t) return t[name];
  if (typeof name === "string" && /^[A-Z_0-9]+$/.test(name)) return 1;
  return (...args) => {
    if (name in calls) calls[name]++;
    if (name === "getShaderParameter" || name === "getProgramParameter") return true;
    if (name === "getAttribLocation") return 0;
    if (name === "drawElements") calls.draws++;
    return {};
  };
} });
const canvas = { clientWidth: 100, clientHeight: 100, width: 0, height: 0, getContext: () => gl,
  addEventListener: (k, f) => { listeners[k] = f; }, focus() {}, getBoundingClientRect: () => ({ left: 0, top: 0 }) };
global.window = {};
global.document = { createElement: () => ({ getContext: () => ({ drawImage() {} }), width: 0, height: 0 }) };
global.ResizeObserver = class { observe() {} };
let frames = 0;
global.requestAnimationFrame = (f) => { frames++; };
eval(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
let lost = 0;
const v = window.View3D.create(canvas, { onLost: () => { lost++; } });
function blob() {
  const head = Buffer.from(JSON.stringify({ meshes: [{ index: 0, vertices: 3, triangles: 1, pos: 0, nrm: -1, uv: -1, idx: 36 }],
    bounds: [0, 0, 0, 1, 1, 1] }));
  const pad = (4 - ((head.length + 8) % 4)) % 4;
  const buf = new ArrayBuffer(8 + head.length + pad + 44);
  const dv = new DataView(buf);
  dv.setUint32(4, head.length + pad, true);
  new Uint8Array(buf, 8, head.length).set(head);
  new Uint8Array(buf, 8 + head.length, pad).fill(32);
  return buf;
}
v.load(blob(), () => ({ texture: "a" }));
v.texture("a", { width: 4, height: 4 });
v.texture("b", { width: 4, height: 4 });
const before = { size: v.textures.size, deleted: calls.deleteTexture };
v.load(blob(), () => ({ texture: "a" }));
const after = { size: v.textures.size, deleted: calls.deleteTexture, buffers: calls.deleteBuffer };
listeners.webglcontextlost({ preventDefault() {} });
const framesBefore = frames;
v.redraw();
console.log(JSON.stringify({ before, after, lost, redrawAfterLoss: frames - framesBefore }));
"""


# A click on a page drawn at a bigger text size (SETTINGS: the page is zoomed, so the canvas is 130 page pixels wide
# for 100 of its own): the picked pixel is where the pointer is on the canvas, not 1.3 times further on.
PICK = r"""
const fs = require("fs");
const read = [];
const listeners = {};
const gl = new Proxy({}, { get(t, name) {
  if (typeof name === "string" && /^[A-Z_0-9]+$/.test(name)) return 1;
  return (...args) => {
    if (name === "readPixels") read.push([args[0], args[1]]);
    if (name === "getShaderParameter" || name === "getProgramParameter") return true;
    if (name === "getAttribLocation") return 0;
    return {};
  };
} });
const canvas = { clientWidth: 100, clientHeight: 100, width: 100, height: 100, getContext: () => gl,
  addEventListener: (k, f) => { listeners[k] = f; }, focus() {}, setPointerCapture() {},
  getBoundingClientRect: () => ({ left: 10, top: 20, width: 130, height: 130 }) };
global.window = {};
global.document = { createElement: () => ({ getContext: () => ({ drawImage() {} }), width: 0, height: 0 }) };
global.ResizeObserver = class { observe() {} };
global.requestAnimationFrame = () => {};
eval(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
const v = window.View3D.create(canvas, { onPick: () => {} });
listeners.pointerdown({ clientX: 10 + 65, clientY: 20 + 26, button: 0, pointerId: 1 });
listeners.pointerup({ clientX: 10 + 65, clientY: 20 + 26, button: 0 });
console.log(JSON.stringify(read));
"""


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class View3dTest(unittest.TestCase):
    def test_second_load_frees_textures_and_loss_is_said(self):
        out = subprocess.run(["node", "-e", HARNESS, "--", str(VIEW3D)], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(got["before"], {"size": 2, "deleted": 0})
        self.assertEqual((got["after"]["size"], got["after"]["deleted"]), (0, 2))
        self.assertGreaterEqual(got["after"]["buffers"], 4)
        self.assertEqual((got["lost"], got["redrawAfterLoss"]), (1, 0))

    def test_pick_uses_page_pixels(self):
        out = subprocess.run(["node", "-e", PICK, "--", str(VIEW3D)], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(got, [[50, 100 - 1 - 20]])     # half way across, a fifth of the way down


if __name__ == "__main__":
    unittest.main()
