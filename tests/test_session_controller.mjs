import assert from "node:assert/strict";
import test from "node:test";
import { createController } from "../static/workspace/session.js";
import { bindPagehide } from "../static/workspace/session-bindings.js";

test("page exit only releases a settled edit and identifies its specific launch", (t) => {
  const before = globalThis.window;
  const events = new globalThis.EventTarget();
  globalThis.window = events;
  t.after(() => { globalThis.window = before; });
  const calls = t.mock.method(globalThis, "fetch", async () => ({}));
  const state = {
    mode: "edit", embedded: true, loaded: true, ownsSession: true, auth: "browser",
    current: { source: "nas" }, loadId: "a".repeat(64), context: { grantId: "grant" },
  };
  bindPagehide({ state });
  for (const flag of ["busy", "pendingSave", "unconfirmed", "dirty", "editorDisconnected"]) {
    state[flag] = true;
    events.dispatchEvent(new globalThis.Event("pagehide"));
    state[flag] = false;
  }
  events.dispatchEvent(Object.assign(new globalThis.Event("pagehide"), { persisted: true }));
  assert.equal(calls.mock.callCount(), 0);
  events.dispatchEvent(new globalThis.Event("pagehide"));
  const [path, options] = calls.mock.calls[0].arguments;
  assert.equal(path, "/api/v1/embed/session?loadId=" + state.loadId);
  assert.equal(options.keepalive, true);
  assert.equal(options.headers.Authorization, "Bearer browser");
});

function harness(t) {
  const nodes = new Map();
  const calls = [];
  t.mock.method(globalThis, "setTimeout", () => 1);
  const original = Object.getOwnPropertyDescriptor(
    globalThis,
    "document",
  );
  globalThis.document = {
    getElementById(id) {
      if (!nodes.has(id))
        nodes.set(id, {
          src: "active-editor",
          contentWindow: {},
          addEventListener() {},
          cloneNode() { return { ...this, contentWindow: {} }; },
          replaceWith(replacement) { nodes.set(id, replacement); },
          classList: { remove() {} },
        });
      return nodes.get(id);
    },
  };
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "document", original);
    else delete globalThis.document;
  });
  const ctx = {
    state: {
      current: { id: "old", version: "v1" },
      context: { grantId: "old-grant" },
      auth: "browser-token",
      workspaceAuth: "workspace-token",
      loaded: true,
      ownsSession: true,
      dirty: true,
    },
    idle: { stop: () => calls.push("stop") },
    view: { controls() {}, participants() {}, notice() {} },
    library: { renderFiles() {} },
    saving: { saveBeforeLeaving: async () => calls.push("save") },
    transport: {
      api: async (path, options, token) => {
        calls.push([path, options.method, token]);
      },
      notifyParent() {},
    },
  };
  ctx.session = createController(ctx);
  return { ctx, calls, editor: document.getElementById("editor") };
}

test("closing saves before revoking access and clears editor state", async (t) => {
  const { ctx, calls, editor } = harness(t);
  assert.equal(await ctx.session.close(), true);
  assert.deepEqual(calls, [
    "save",
    ["/files/old/grants/old-grant", "DELETE", "workspace-token"],
    "stop",
  ]);
  assert.equal(document.getElementById("editor").src, "about:blank");
  assert.notEqual(document.getElementById("editor").contentWindow, editor.contentWindow);
  assert.equal(ctx.state.current, null);
  assert.equal(ctx.state.context, null);
  assert.equal(ctx.state.auth, "workspace-token");
  assert.equal(ctx.state.busy, false);
});

test("failed save preserves the active editor and does not revoke access", async (t) => {
  const { ctx, calls, editor } = harness(t);
  ctx.saving.saveBeforeLeaving = async () => {
    throw Error("unsaved");
  };
  await assert.rejects(ctx.session.close(), /unsaved/);
  assert.deepEqual(calls, []);
  assert.equal(editor.src, "active-editor");
  assert.equal(ctx.state.current.id, "old");
  assert.equal(ctx.state.dirty, true);
  assert.equal(ctx.state.busy, false);
});

test("failed revocation blocks switching instead of leaking the old session", async (t) => {
  const { ctx, editor } = harness(t);
  ctx.transport.api = async () => {
    throw Error("offline");
  };
  await assert.rejects(
    ctx.session.openFile({ id: "new" }, "view"),
    /offline/,
  );
  assert.equal(ctx.state.current.id, "old");
  assert.equal(editor.src, "active-editor");
  assert.equal(ctx.state.busy, false);
});

test("concurrent navigation cannot close or open another file during save", async (t) => {
  const { ctx, calls } = harness(t);
  let finish;
  ctx.saving.saveBeforeLeaving = () =>
    new Promise((resolve) => {
      finish = resolve;
    });
  const closing = ctx.session.close();
  assert.equal(ctx.state.busy, true);
  assert.equal(await ctx.session.close(), false);
  assert.equal(await ctx.session.openFile({ id: "new" }, "view"), false);
  assert.deepEqual(calls, []);
  finish();
  assert.equal(await closing, true);
  assert.equal(calls.filter(Array.isArray).length, 1);
});

test("embedded editor closes its connection without revoking host authorization", async (t) => {
  const { ctx, calls } = harness(t);
  ctx.state.embedded = true;
  await ctx.session.close();
  assert.deepEqual(calls[1], ["/embed/session", "DELETE", undefined]);
});

test("reopening uses existing save failures as baseline before launching the editor", async (t) => {
  const { ctx } = harness(t);
  ctx.state.embedded = true;
  ctx.transport.api = async (path, options = {}) => {
    if (options.method === "DELETE") return;
    if (path === "/embed/context") return { saveError: { at: 10 } };
    throw Error("editor unavailable");
  };
  await ctx.session.openFile({ id: "new", version: "v2" }, "edit");
  assert.equal(ctx.state.lastSaveErrorAt, 10);
});

test("an unlaunched workspace grant is revoked even before ticket exchange", async (t) => {
  const { ctx, calls } = harness(t);
  ctx.state.ownsSession = false;
  ctx.state.auth = ctx.state.workspaceAuth;
  await ctx.session.close();
  assert.deepEqual(calls[1], [
    "/files/old/grants/old-grant",
    "DELETE",
    "workspace-token",
  ]);
});

test("failed grant creation cannot attach the old grant to the next document", async (t) => {
  const { ctx, calls } = harness(t);
  ctx.transport.api = async (path, options) => {
    calls.push([path, options.method]);
    if (options.method === "POST") throw Error("creation failed");
  };
  const original = Object.getOwnPropertyDescriptor(
    globalThis,
    "location",
  );
  globalThis.location = { origin: "http://localhost" };
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "location", original);
    else delete globalThis.location;
  });
  await ctx.session.openFile({ id: "new", version: "v2" }, "view");
  assert.equal(ctx.state.context, null);
  assert.equal(ctx.state.auth, "workspace-token");
  await ctx.session.close();
  assert.equal(
    calls.filter((call) => Array.isArray(call) && call[1] === "DELETE")
      .length,
    1,
  );
});

test("expired document access preserves workspace login but clears embedded credentials", async (t) => {
  const { ctx } = harness(t);
  const removed = [];
  const original = Object.getOwnPropertyDescriptor(
    globalThis,
    "sessionStorage",
  );
  globalThis.sessionStorage = { removeItem: (key) => removed.push(key) };
  t.after(() => {
    if (original)
      Object.defineProperty(globalThis, "sessionStorage", original);
    else delete globalThis.sessionStorage;
  });
  ctx.state.storageKey = "workspace";
  ctx.session.terminate("expired document");
  assert.deepEqual(removed, []);
  ctx.state.embedded = true;
  ctx.state.storageKey = "embed";
  ctx.session.terminate("expired embed");
  assert.deepEqual(removed, ["embed"]);
});

test("deleting a document clears unconfirmed state and rejects an outstanding save", async (t) => {
  const { ctx, editor } = harness(t);
  let rejected;
  ctx.state.unconfirmed = true;
  ctx.state.pendingSave = {
    timer: 1,
    reject: (error) => {
      rejected = error.message;
    },
  };
  ctx.session.documentDeleted();
  assert.equal(ctx.state.pendingSave, null);
  assert.equal(ctx.state.unconfirmed, false);
  assert.equal(ctx.state.dirty, false);
  assert.equal(ctx.state.current, null);
  assert.equal(ctx.state.context, null);
  assert.equal(document.getElementById("editor").src, "about:blank");
  assert.notEqual(document.getElementById("editor").contentWindow, editor.contentWindow);
  assert.match(rejected, /回收站/);
});


test("cross-site reopen replaces the frame and keeps POST attached until load", async (t) => {
  const { ctx, editor } = harness(t);
  const handlers = [];
  editor.cloneNode = () => ({
    ...editor, contentWindow: {},
    addEventListener(event, callback, options) {
      handlers.push({ callback, once: options?.once });
    },
  });
  const load = () => {
    const current = handlers.splice(0);
    for (const handler of current) {
      if (!handler.once) handlers.push(handler);
      handler.callback();
    }
  };
  const forms = [];
  document.body = { append(form) { form.connected = true; } };
  document.createElement = (tag) => {
    if (tag !== "form") return {};
    const form = { fields: {}, append(input) { this.fields[input.name] = input.value; },
      remove() { this.connected = false; },
      submit() { this.submitted = true; assert.equal(this.connected, true); } };
    forms.push(form);
    return form;
  };
  ctx.state.embedded = true;
  ctx.transport.post = () => {};
  ctx.transport.api = async (path) => {
    if (path === "/embed/context") return {};
    if (path === "/embed/session") return {
      editorUrl: "https://editor.example/browser/cool.html",
      editorOrigin: "https://editor.example", accessToken: "test-token",
    };
  };
  const opening = ctx.session.openFile({ id: "new", source: "managed" }, "edit");
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(forms.length, 0);
  load();
  await opening;
  const current = document.getElementById("editor");
  assert.notEqual(current.contentWindow, editor.contentWindow);
  assert.equal(forms[0].target, current.name);
  assert.equal(forms[0].submitted, true);
  const { editorConfig } = JSON.parse(forms[0].fields.docs_api_config);
  assert.equal(editorConfig.customization.logo.visible, false);
  assert.equal(editorConfig.customization.forcesave, true);
  assert.equal(editorConfig.coEditing.mode, "fast");
  assert.equal(forms[0].connected, true);
  load();
  assert.equal(forms[0].connected, false);
  assert.equal(ctx.state.editorForm, null);
  const pending = { remove() { this.removed = true; } };
  ctx.state.editorForm = pending;
  ctx.session.disposeEditor();
  assert.equal(pending.removed, true);
});

test("NAS users can leave together while the first close finishes saving", async (t) => {
  const { ctx } = harness(t);
  ctx.state.nasOnly = true;
  globalThis.setTimeout.mock.mockImplementation(callback => { globalThis.queueMicrotask(callback); return 1; });
  let count = 0;
  ctx.transport.api = async (path, options) => {
    assert.equal(path, "/embed/session");
    assert.equal(options.method, "DELETE");
    if (++count === 1) throw Object.assign(new Error("busy"), { code: "SAVE_IN_PROGRESS" });
  };
  assert.equal(await ctx.session.close(), true);
  assert.equal(count, 2);
  assert.equal(ctx.state.ownsSession, false);
});

test("NAS close keeps the document open on a write failure", async (t) => {
  const { ctx } = harness(t);
  ctx.state.nasOnly = true;
  ctx.transport.api = async () => { throw Object.assign(new Error("failed"), { code: "NAS_DENIED" }); };
  await assert.rejects(ctx.session.close(), /failed/);
  assert.equal(ctx.state.ownsSession, true);
  assert.equal(ctx.state.current.id, "old");
});

for (const choice of ["save", "discard", "cancel"]) {
  test("workspace leave choice: " + choice, async t => {
    const { ctx, calls, editor } = harness(t);
    ctx.state.mode = "edit";
    const dialog = document.getElementById("leave-dialog");
    dialog.showModal = () => {
      dialog.returnValue = choice;
      dialog.onclose();
    };
    assert.equal(await ctx.session.close(), choice !== "cancel");
    if (choice === "cancel") {
      assert.deepEqual(calls, []);
      assert.equal(ctx.state.dirty, true);
      assert.equal(editor.inert, false);
      return;
    }
    assert.equal(calls.includes("save"), choice === "save");
    const suffix = choice === "discard" ? "?discardPending=true" : "";
    assert.equal(calls.find(Array.isArray)[0], "/files/old/grants/old-grant" + suffix);
    assert.equal(ctx.state.current, null);
  });
}
