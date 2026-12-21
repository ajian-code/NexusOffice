import assert from "node:assert/strict";
import test from "node:test";
import { createController } from "../static/workspace/saving.js";

function harness() {
  const events = [];
  let reads = 0;
  const ctx = {
    state: {
      loaded: true,
      mode: "edit",
      embedded: true,
      dirty: true,
      unconfirmed: true,
      modification: 1,
      current: { id: "one", savedAt: 1, version: "old" },
    },
    label: (_, zh) => zh,
    view: {
      controls() {},
      notice: (message) => events.push(["notice", message]),
    },
    transport: {
      post: (...args) => events.push(args),
      notifyParent: (...args) => events.push(args),
      api: async path => path === "/embed/save" ? { previousSave: 1 } : ({
        file: { id: "one", savedAt: ++reads === 1 ? 1 : 2, version: "new" },
      }),
    },
    library: { refreshFiles: async () => {} },
  };
  const controller = createController(ctx);
  return { ctx, controller, events };
}

test("callback authorization failure rejects promptly with its specific code", async () => {
  const { ctx, controller, events } = harness();
  ctx.state.errors = { EXTERNAL_AUTH_REJECTED: "业务系统拒绝保存授权" };
  const result = controller.saveFile();
  const failure = assert.rejects(result, (error) => error.code === "EXTERNAL_AUTH_REJECTED");
  await Promise.resolve();
  controller.handleSaveError({ code: "EXTERNAL_AUTH_REJECTED", at: 10 });
  await failure;
  assert.equal(ctx.state.pendingSave, null);
  assert.equal(ctx.state.unconfirmed, true);
  assert.ok(events.some(([type, data]) => type === "error" && data.code === "EXTERNAL_AUTH_REJECTED"));
  assert.ok(!events.some(([type]) => type === "saved"));
});

test("previous recovery failure does not dirty a reopened business version", () => {
  const { ctx, controller, events } = harness();
  ctx.state.dirty = false;
  ctx.state.unconfirmed = false;
  ctx.state.lastSaveErrorAt = 10;
  controller.handleSaveError({ code: "EXTERNAL_VERSION_CONFLICT", at: 10 });
  controller.handleSaveError({ code: "EXTERNAL_VERSION_CONFLICT", at: 10 });
  assert.equal(ctx.state.unconfirmed, false);
  assert.equal(events.filter(([type]) => type === "error").length, 0);
});

test("a save refreshes context and preserves previous recovery evidence", async () => {
  const { ctx, controller } = harness();
  const request = ctx.transport.api;
  ctx.transport.api = async path => ({ ...await request(path), recovery: { version: "old" } });
  await controller.saveFile();
  assert.equal(ctx.state.current.savedAt, 2);
  assert.equal(ctx.state.context.recovery.version, "old");
});

test("an open session skips preflight but waits for a fresh persisted revision", async () => {
  const { ctx, controller } = harness();
  ctx.state.context = { file: ctx.state.current };
  const paths = [];
  const request = ctx.transport.api;
  ctx.transport.api = async path => {
    paths.push(path);
    return request(path);
  };
  await controller.saveFile();
  assert.deepEqual(paths, ["/embed/save", "/embed/context", "/embed/context"]);
  assert.equal(ctx.state.current.savedAt, 2);
});

test("a rejected command prevents leaving a document", async () => {
  const { ctx, controller, events } = harness();
  ctx.transport.api = async path => {
    if (path === "/embed/save") throw Error("not authorized");
    return {};
  };
  await assert.rejects(controller.saveBeforeLeaving(), /not authorized/);
  assert.equal(ctx.state.dirty, true);
  assert.equal(ctx.state.pendingSave, null);
  assert.equal(events.some(([event]) => event === "saved"), false);
});

test("an already saved document can be closed after two no-change checks", async () => {
  const { ctx, controller } = harness();
  ctx.state.dirty = ctx.state.unconfirmed = false;
  let count = 0;
  ctx.transport.api = async path => {
    if (path === "/embed/save") {
      count++;
      return { unchanged: true, previousSave: 1 };
    }
    return { file: ctx.state.current };
  };
  await controller.saveBeforeLeaving();
  assert.equal(count, 2);
});

test("an expired grant is rejected before a command is issued", async () => {
  const { ctx, controller } = harness();
  ctx.transport.api = async path => {
    assert.equal(path, "/embed/context");
    throw Error("expired");
  };
  await assert.rejects(controller.saveFile(), /expired/);
});

test("a failed refresh after persistence leaves the acknowledged revision intact", async () => {
  const { ctx, events, controller } = harness();
  ctx.state.embedded = false;
  ctx.library.refreshFiles = async () => { throw Error("list offline"); };
  await controller.saveFile();
  assert.equal(ctx.state.confirmedVersion, "new");
  assert.ok(events.some(([name, message]) => name === "notice" && message === "list offline"));
});

test("failure may be retried against a new baseline", async () => {
  const { ctx, controller } = harness();
  const request = ctx.transport.api;
  ctx.transport.api = async () => { throw Error("offline"); };
  await assert.rejects(controller.saveFile(), /offline/);
  ctx.transport.api = request;
  await controller.saveFile();
  assert.equal(ctx.state.unconfirmed, false);
});

test("unconfirmed changes stay visible if the editor is disconnected", async () => {
  const { ctx, controller } = harness();
  ctx.state.loaded = false;
  await assert.rejects(controller.saveBeforeLeaving(), /修改尚未确认保存/);
  assert.equal(ctx.state.unconfirmed, true);
});

test("read-only state never starts a force-save", async () => {
  const { ctx, controller } = harness();
  ctx.state.editorWritable = false;
  await assert.rejects(controller.saveFile(), /编辑暂不可用/);
  ctx.state.dirty = ctx.state.unconfirmed = false;
  ctx.transport.api = async () => assert.fail("unexpected command");
  await controller.saveBeforeLeaving();
  ctx.state.mode = "view";
  await controller.saveFile();
});
