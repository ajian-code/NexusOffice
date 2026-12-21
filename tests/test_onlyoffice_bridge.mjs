import assert from "node:assert/strict";
import test from "node:test";
import { positions } from "../onlyoffice/objects.js";
import { requestViewMode, receiveViewMode, switchWorkspaceMode } from "../static/workspace/view-mode.js";
import { createController as saving } from "../static/workspace/saving.js";

function fixture(t) {
  const previous = globalThis.document;
  const editor = { inert: false };
  globalThis.document = { getElementById: () => editor };
  t.after(() => { globalThis.document = previous; });
  const events = [], commands = [], calls = [];
  const ctx = {
    state: {
      loaded: true, embedded: true, mode: "edit", editorWritable: true, modification: 2,
      current: { id: "one", savedAt: 1 }, context: { grantId: "grant" },
      editorOrigin: "https://docs.example",
    },
    view: { notice() {}, controls() {}, participants() {} },
    transport: {
      post: (...args) => commands.push(args),
      notifyParent: (...args) => events.push(args),
      api: async (path) => {
        calls.push(path);
        return path === "/embed/save" ? { previousSave: 1 } :
          { file: { id: "one", savedAt: 2, version: "v2" } };
      },
    },
  };
  ctx.saving = saving(ctx);
  return { ctx, events, commands, calls, editor };
}

const preview = { requestId: "one", mode: "view", hostModeSwitch: true };

test("a matching mode receipt changes the UI without replacing the edit grant", (t) => {
  const { ctx, editor, commands, events } = fixture(t);
  requestViewMode(ctx, preview);
  assert.equal(editor.inert, true);
  receiveViewMode(ctx, { ...preview, requestId: "old", success: true });
  receiveViewMode(ctx, { ...preview, mode: "edit", success: true });
  assert.equal(events.length, 0);
  requestViewMode(ctx, { ...preview, requestId: "two" });
  assert.equal(events[0][1].success, false);
  assert.equal(commands.length, 1);
  receiveViewMode(ctx, { ...preview, success: true });
  assert.equal(ctx.state.viewMode, "view");
  assert.equal(ctx.state.mode, "edit");
  assert.equal(ctx.state.editorWritable, false);
  assert.equal(editor.inert, false);
  const edit = { ...preview, mode: "edit", requestId: "back" };
  requestViewMode(ctx, edit);
  receiveViewMode(ctx, { ...edit, success: true });
  assert.equal(ctx.state.editorWritable, true);
  assert.equal(ctx.state.context.grantId, "grant");
});

test("no upgrade, pending save, dirty or unconfirmed switch is forwarded", (t) => {
  const { ctx, commands, events } = fixture(t);
  for (const patch of [{ loaded: false }, { unconfirmed: true }, { dirty: true },
    { pendingSave: {} }, { mode: "view" }]) {
    requestViewMode({ ...ctx, state: { ...ctx.state, ...patch } },
      { ...preview, mode: patch.mode ? "edit" : "view" });
  }
  assert.equal(commands.length, 0);
  assert.equal(events.length, 5);
  assert.ok(events.every(([name, value]) => name === "viewModeChanged" && !value.success));
});

test("switch timeout unblocks the document and ignores a late success", (t) => {
  let expire;
  t.mock.method(globalThis, "setTimeout", (fn) => { expire = fn; });
  const { ctx, events, editor } = fixture(t);
  requestViewMode(ctx, preview);
  expire();
  receiveViewMode(ctx, { ...preview, success: true });
  assert.equal(editor.inert, false);
  assert.equal(ctx.state.editorWritable, true);
  assert.equal(events.length, 1);
  assert.equal(events[0][1].success, false);
});

test("an uncommitted cell keeps the editor open without issuing a force-save", async (t) => {
  const { ctx, commands, calls } = fixture(t);
  ctx.state.dirty = true;
  const switching = switchWorkspaceMode(ctx, "view");
  const [name, { id }] = commands[0];
  assert.equal(name, "Nexus_Flush");
  ctx.saving.flushed({ id: "older", success: true });
  ctx.saving.flushed({ id, success: false });
  await assert.rejects(switching, (e) => e.code === "SAVE_UNCONFIRMED");
  assert.equal(ctx.state.unconfirmed, true);
  assert.equal(ctx.state.editorWritable, true);
  assert.equal(commands.length, 1);
  assert.equal(calls.length, 0);
});

test("a delayed native save cannot confirm a host request or unlock a mode switch", async t => {
  const { ctx, commands, events, calls } = fixture(t);
  ctx.label = (_, zh) => zh;
  const attempt = ctx.saving.saveFile("host1");
  const { id } = commands[0][1];
  ctx.saving.flushed({ id, success: false, waiting: true });
  await assert.rejects(attempt, e => e.code === "SAVE_UNCONFIRMED" && /自动保存/.test(e.message));
  assert.equal(ctx.state.unconfirmed, true);
  assert.equal(ctx.state.pendingSave, null);
  ctx.saving.flushed({ id, success: true });
  assert.deepEqual(calls, []);
  assert.ok(!events.some(([name]) => name === "saved"));
  const retry = ctx.saving.saveFile();
  ctx.saving.flushed({ id: commands.at(-1)[1].id, success: true });
  await retry;
  assert.equal(events.filter(([name]) => name === "saved").length, 1);
  assert.equal(ctx.state.unconfirmed, false);
});

test("duplicate flush replies trigger one write and later input blocks switching", async (t) => {
  const { ctx, commands, calls } = fixture(t);
  ctx.state.unconfirmed = true;
  const switching = switchWorkspaceMode(ctx, "view");
  const { id } = commands[0][1];
  ctx.saving.flushed({ id, success: true });
  ctx.saving.flushed({ id, success: true });
  ctx.state.modification++;
  await assert.rejects(switching, /新的修改/);
  assert.equal(calls.filter((path) => path === "/embed/save").length, 1);
  assert.equal(commands.length, 1);
});

test("only a unique named slide object can override the supplied bounds", () => {
  const item = { name: "Chart", x: 0, y: 0, width: 0.2, height: 0.3, key: "a" };
  const chart = { name: "Chart", x: 0.1, y: 0.2, width: 0.6, height: 0.5 };
  assert.deepEqual(positions([item], [chart]), [{ ...item, ...chart }]);
  for (const shapes of [[], [chart, chart], [{ ...chart, width: NaN }]])
    assert.deepEqual(positions([item], shapes), [item]);
});
