import assert from "node:assert/strict";
import test from "node:test";
import { bindEditor } from "../static/workspace/session-bindings.js";

function fixture(t) {
  const previous = globalThis.window;
  let receive;
  const parent = {};
  globalThis.window = {
    parent,
    addEventListener: (_, handler) => {
      receive = handler;
    },
  };
  t.after(() => {
    globalThis.window = previous;
  });
  const events = [];
  let saves = 0;
  const ctx = {
    state: {
      embedded: true,
      loaded: true,
      mode: "edit",
      current: { id: "file" },
      context: { parentOrigin: "https://business.example", grantId: "grant" },
    },
    saving: {
      saveFile: async () => {
        saves++;
      },
    },
    transport: { notifyParent: (...args) => events.push(args) },
    view: { notice() {} },
  };
  bindEditor(ctx);
  return {
    ctx,
    receive,
    events,
    saves: () => saves,
    send: (data = {}) =>
      receive({
        source: parent,
        origin: "https://business.example",
        data: {
          source: "presentation-host",
          type: "save",
          fileId: "file",
          grantId: "grant",
          ...data,
        },
      }),
  };
}

test("host save accepts only the current file and grant", async (t) => {
  const f = fixture(t);
  await f.send({ fileId: "other" });
  await f.send({ grantId: "old" });
  assert.equal(f.saves(), 0);
  await f.send();
  assert.equal(f.saves(), 1);
});

test("host receives a save error when the editor is expired or read-only", async (t) => {
  const f = fixture(t);
  for (const state of [
    { loaded: false, mode: "edit" },
    { loaded: true, mode: "view" },
    { loaded: true, mode: "edit", editorWritable: false },
  ]) {
    Object.assign(f.ctx.state, state);
    await f.send();
    const [type, detail] = f.events.at(-1);
    assert.equal(type, "error");
    assert.equal(detail.stage, "save");
    assert.equal(
      detail.code,
      state.loaded ? "EDITOR_READ_ONLY" : "EDITOR_NOT_READY",
    );
    assert.ok(detail.message);
  }
  assert.equal(f.saves(), 0);
});

test("native save waits for newer edits without replaying stale or failed saves", async (t) => {
  const f = fixture(t), previous = globalThis.document;
  const editor = { contentWindow: {} }, save = { disabled: true };
  globalThis.document = { getElementById: id => id === "editor" ? editor : save };
  t.after(() => { globalThis.document = previous; });
  const state = f.ctx.state;
  state.editorOrigin = "https://editor.example";
  const press = () => f.receive({
    source: editor.contentWindow, origin: state.editorOrigin, data: { MessageId: "UI_Save" },
  });
  for (const scenario of ["same", "replaced", "failed", "hidden", "new"]) {
    let finish, fail;
    const promise = new Promise((resolve, reject) => { finish = resolve; fail = reject; });
    promise.catch(() => {});
    state.auth = "session";
    state.pendingSave = { modification: 1, promise };
    state.modification = scenario === "same" ? 1 : 2;
    save.disabled = true;
    save.hidden = false;
    const queued = press();
    assert.equal(f.saves(), 0);
    state.pendingSave = null;
    save.disabled = false;
    save.hidden = scenario === "hidden";
    if (scenario === "replaced") state.auth = "other";
    if (scenario === "failed") fail(new Error("disconnected"));
    else finish();
    await queued;
    assert.equal(f.saves(), scenario === "new" ? 1 : 0, scenario);
  }
});
