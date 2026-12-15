const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const context = vm.createContext({ window: {} });
vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/dom.js"), "utf8"), context);
const { isBackdropClick } = context.window.LoginPrototype.dom;
const dialog = { getBoundingClientRect: () => ({ left: 100, right: 580, top: 100, bottom: 400 }) };

for (const [label, clientX, clientY, expected] of [
  ["left padding", 103, 250, false],
  ["top padding", 340, 103, false],
  ["right padding", 577, 250, false],
  ["bottom padding", 340, 397, false],
  ["left backdrop", 99, 250, true],
  ["right backdrop", 581, 250, true],
  ["top backdrop", 340, 99, true],
  ["bottom backdrop", 340, 401, true],
]) {
  test(`${label} is ${expected ? "a backdrop click" : "inside the dialog"}`, () => {
    assert.equal(isBackdropClick({ target: dialog, clientX, clientY }, dialog), expected);
  });
}

test("dialog children are not backdrop clicks", () => {
  assert.equal(isBackdropClick({ target: {}, clientX: 150, clientY: 150 }, dialog), false);
});
