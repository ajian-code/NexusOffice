import assert from "node:assert/strict";
import fs from "node:fs";
import { guardFormulaMenu, waitForRecovery } from "../onlyoffice/spreadsheet.js";
import vm from "node:vm";
import test from "node:test";
import { createController as library } from "../static/workspace/library.js";
import { createController } from "../static/workspace/messages.js";

function fixture(t) {
  const previous = globalThis.document;
  const nodes = new Map();
  globalThis.document = {
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, {});
      return nodes.get(id);
    },
  };
  t.after(() => {
    globalThis.document = previous;
  });
  const events = [];
  const ctx = {
    state: { loaded: true, mode: "edit", views: [{}], context: {} },
    idle: { start() {} },
    view: {
      controls() {},
      participants() {},
      notice: (message) => events.push(["notice", message]),
    },
    transport: { post() {}, notifyParent: (...args) => events.push(args) },
  };
  return { ctx, events, controller: createController(ctx) };
}

test("ONLYOFFICE initializes the bridge and gets members from the host", (t) => {
  const { ctx, controller } = fixture(t);
  const commands = [];
  ctx.transport.post = (...args) => commands.push(args);
  ctx.state.loaded = false;
  ctx.state.opening = true;
  ctx.state.context.views = [{ UserId: "editor", UserName: "Alex", Mode: "edit" }];
  controller.handleLoading({ Status: "Document_Loaded" });
  assert.equal(ctx.state.loaded, false);
  controller.handleLoading({ Status: "Editor_Ready", Writable: true });
  assert.equal(ctx.state.loaded, true);
  assert.equal(ctx.state.views.length, 1);
  assert.equal(ctx.state.views[0].ReadOnly, false);
  assert.deepEqual(commands, [["Nexus_Ready", { mode: "edit" }]]);
});

test("socket disconnection cancels a pending save without confirming it", async (t) => {
  const { ctx, controller, events } = fixture(t);
  let reject;
  const pending = new Promise((_, fail) => {
    reject = fail;
  });
  const failure = assert.rejects(pending, /连接中断，修改尚未确认/);
  ctx.state.pendingSave = { reject, timer: setTimeout(() => {}, 10000) };
  controller.handleLoading({ Status: "Document_Disconnected" });
  await failure;
  assert.equal(ctx.state.loaded, false);
  assert.equal(ctx.state.editorDisconnected, true);
  assert.equal(document.getElementById("editor").inert, true);
  assert.equal(ctx.state.unconfirmed, true);
  assert.equal(ctx.state.pendingSave, null);
  assert.deepEqual(ctx.state.views, []);
  assert.ok(!events.some(([type]) => type === "saved"));
  controller.handleLoading({ Status: "Document_Disconnected" });
  assert.equal(events.filter(([type]) => type === "error").length, 1);
  controller.handleLoading({ Status: "Document_Loaded" });
  controller.handleLoading({ Status: "Editor_Ready", Writable: false });
  assert.equal(ctx.state.loaded, false);
  assert.equal(ctx.state.unconfirmed, true);
  assert.ok(!events.some(([type]) => type === "ready"));
  controller.handleLoading({ Status: "Editor_Ready", Writable: true });
  controller.handleLoading({ Status: "Editor_Ready", Writable: true });
  assert.equal(events.filter(([type]) => type === "ready").length, 1);
  assert.equal(ctx.state.loaded, true);
  assert.equal(ctx.state.editorDisconnected, false);
  assert.equal(document.getElementById("editor").inert, false);
  assert.equal(ctx.state.unconfirmed, true);
  assert.ok(events.some(([type]) => type === "ready"));
  assert.ok(
    events.some(([type, value]) => type === "notice" && value === undefined),
  );
});

test("reconnecting during an unfinished native save waits for the save to finish", () => {
  const callbacks = {}, messages = [];
  const api = {
    asc_registerCallback: (type, fn) => { callbacks[type] = fn; },
    isDocumentModified: () => false,
    asc_isDocumentCanSave: () => false,
  };
  const main = { api, _isDocReady: true, appOptions: { isEdit: true } };
  const win = {
    SSE: { getController: () => main },
    Asc: { c_oAscAsyncAction: { Save: 1, Disconnect: 20 } },
    addEventListener() {},
  };
  const context = vm.createContext({
    guardFormulaMenu, waitForRecovery,
    document: { querySelector: () => ({ contentWindow: win }) },
    window: { addEventListener() {}, parent: { postMessage: (msg) => messages.push(msg) } },
    setInterval() {},
  });
  vm.runInContext(fs.readFileSync(new URL("../onlyoffice/bridge.js", import.meta.url), "utf8")
    .replace(/^import .*\.js";/gm, "")
    .concat("\nfunction installLet() {} function collaborativeRedo() {} function trackDraft() {} function protect() {}"), context);
  const ready = () => {
    vm.runInContext('grantEdit = true; connect("edit")', context);
    return messages.filter(m => m.MessageId === "Nexus_EditorState").at(-1).Values.Writable;
  };
  assert.equal(ready(), true);
  callbacks.asc_onStartAction(0, 1);
  callbacks.asc_onStartAction(0, 20);
  callbacks.asc_onEndAction(0, 20);
  assert.equal(ready(), false);
  callbacks.asc_onEndAction(0, 1);
  assert.equal(messages.at(-1).Values.Status, "Document_Loaded");
  assert.equal(ready(), true);
});

test("a disconnected tab exports a local copy only for the same active download grant", async (t) => {
  const { ctx, controller } = fixture(t);
  ctx.state.context = { grantId: "current", allowDownload: true };
  ctx.state.dirty = true;
  controller.handleConnectionError();
  const commands = [];
  ctx.transport.post = (name) => commands.push(name);
  const current = { ...ctx.state.context, editorActive: true };
  for (const change of [{ grantId: "other" }, { editorActive: false }, { allowDownload: false }, {}]) {
    ctx.transport.api = async () => ({ ...current, ...change });
    await library(ctx).download();
  }
  assert.deepEqual(commands, ["Nexus_LocalCopy"]);
  assert.equal(ctx.state.loaded, false);
  assert.equal(ctx.state.unconfirmed, true);
});

test("Excel's native backup warning holds ready and cannot consume an input suffix", (t) => {
  const { ctx, events, controller } = fixture(t);
  ctx.state.loaded = false;
  let onChange, guard, calls = 0;
  const alert = {
    textContent: "Backup copy", isConnected: true, getClientRects: () => [1],
    contains: () => false,
  };
  const win = {
    document: { querySelectorAll: () => [alert] },
    addEventListener: (_, handler) => { guard = handler; },
    removeEventListener: () => { guard = null; },
    MutationObserver: class {
      constructor(fn) { onChange = fn; }
      observe() {}
      disconnect() {}
    },
  };
  const start = () => waitForRecovery(win, { errorFileNotAssembled: "Backup copy<br>Compare" },
    (_, data) => controller.handleLoading(data), () => {
      calls++;
      controller.handleLoading({ Status: "Editor_Ready", Writable: true });
    });
  assert.ok(start());
  assert.ok(start());
  assert.equal(ctx.state.loaded, false);
  assert.equal(ctx.state.unconfirmed, true);
  assert.equal(events.length, 0);
  const enter = new globalThis.Event("keydown", { cancelable: true });
  guard(enter);
  assert.equal(enter.defaultPrevented, true);
  alert.isConnected = false;
  onChange();
  assert.equal(guard, null);
  assert.equal(calls, 1);
  assert.equal(ctx.state.loaded, true);
  assert.equal(ctx.state.unconfirmed, true);
});

test("an obsolete B suggestion cannot capture Enter after B2; valid choices and IME stay native", () => {
  let complete, keydown, hidden = 0;
  const holder = { documentHolder: { funcMenu: { hide() { hidden++; } } } };
  const win = {
    addEventListener(_, listener) { keydown = listener; },
    document: { getElementById: () => ({ classList: { contains: () => true } }) },
    SSE: { getController: () => holder },
  };
  guardFormulaMenu(win, {
    isCellEdited: true, asc_registerCallback(_, cb) { complete = cb; },
  });
  const key = { key: "Enter", target: { id: "area_id" } };
  complete(["BASE"]);
  keydown(key);
  complete(null);
  keydown({ ...key, isComposing: true });
  holder.argConstList = ["TRUE"];
  keydown(key);
  assert.equal(hidden, 0);
  holder.argConstList = null;
  keydown(key);
  assert.equal(hidden, 1);
});
