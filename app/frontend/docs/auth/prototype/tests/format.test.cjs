const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const context = vm.createContext({ window: {} });
vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/format.js"), "utf8"), context);
const { readOnlyReason } = context.window.LoginPrototype.format;

for (const [name, account_free, occupied_by, expected] of [
  ["online holder", false, { online: true }, "只读观看: 账号 admin 已在另一处操作."],
  ["offline reservation", false, { online: false }, "账号 admin 的此前会话已离线, 操作权仍在离线保留期内."],
  ["released account", true, null, "账号 admin 的操作权已释放. 可点「在此处操作」开始操作."],
]) {
  test(`read-only explanation distinguishes ${name}`, () => {
    assert.equal(readOnlyReason({ account: "admin", account_free, occupied_by }), expected);
  });
}
