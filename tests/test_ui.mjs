import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(
  new URL("../static/ui.js", import.meta.url),
);
const { readJson } = await import(
  `data:text/javascript;base64,${source.toString("base64")}`
);

test("preserves JSON responses for lists and server errors", async () => {
  for (const [status, data] of [
    [200, [{ id: "file" }]],
    [401, { error: "AUTH_REQUIRED" }],
  ]) {
    assert.deepEqual(
      await readJson(new Response(JSON.stringify(data), { status })),
      data,
    );
  }
});

test("handles proxy pages and empty responses without displaying their contents", async () => {
  for (const [status, body] of [
    [503, "<html>private-server-detail</html>"],
    [502, ""],
    [200, "invalid"],
  ]) {
    await assert.rejects(
      readJson(new Response(body, { status })),
      (error) => {
        assert.equal(error.code, "INVALID_RESPONSE");
        assert.match(error.message, /服务/);
        assert.doesNotMatch(
          error.message,
          /private-server-detail|Unexpected token|invalid/,
        );
        if (status >= 400)
          assert.ok(error.message.includes(String(status)));
        return true;
      },
    );
  }
});

const idleSource = await readFile(
  new URL("../static/idleSession.js", import.meta.url),
);
const { createIdleSession } = await import(
  `data:text/javascript;base64,${idleSource.toString("base64")}`
);

function idleHarness(overrides = {}) {
  let time = 0;
  const changes = [];
  const reports = [];
  let disconnected = 0;
  const idle = createIdleSession({
    now: () => time,
    changed: (value) => changes.push(value),
    report: async (value) => {
      reports.push(value);
      return { state: "active" };
    },
    save: async () => {},
    disconnect: async () => {
      disconnected++;
    },
    ...overrides,
  });
  idle.start({
    awaySeconds: 300,
    warningSeconds: 780,
    pauseSeconds: 900,
  });
  return {
    idle,
    reports,
    changes,
    advance(seconds) {
      time += seconds * 1000;
      idle.tick();
    },
    get disconnected() {
      return disconnected;
    },
  };
}
const settle = () => new Promise((resolve) => setImmediate(resolve));

test("idle warning, save, disconnect and explicit paused state", async () => {
  const h = idleHarness();
  await h.idle.observe(false, false);
  h.advance(300);
  assert.equal(h.idle.state, "away");
  await h.idle.observe(false, false);
  assert.equal(h.reports.at(-1).active, false);
  h.advance(480);
  assert.equal(h.idle.state, "warning");
  h.advance(120);
  await settle();
  assert.equal(h.disconnected, 1);
  assert.equal(h.idle.state, "paused");
  h.idle.active();
  await h.idle.observe(true, false);
  assert.equal(h.idle.state, "paused");
});

test("save failure preserves editor and allows deliberate retry", async () => {
  let fail = true;
  const h = idleHarness({
    save: async () => {
      if (fail) throw Error("storage offline");
    },
  });
  h.advance(900);
  await settle();
  assert.equal(h.idle.state, "blocked");
  assert.equal(h.disconnected, 0);
  h.advance(3600);
  assert.equal(h.disconnected, 0);
  fail = false;
  await h.idle.retry();
  assert.equal(h.disconnected, 1);
});

test("activity during save cancels suspension; stale completion cannot close a new view", async () => {
  let finish;
  const h = idleHarness({
    save: () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  });
  h.advance(900);
  h.idle.active();
  finish();
  await settle();
  assert.equal(h.idle.state, "active");
  assert.equal(h.disconnected, 0);
  h.advance(900);
  h.idle.stop();
  finish();
  await settle();
  assert.equal(h.idle.state, "stopped");
  assert.equal(h.disconnected, 0);
});

test("presenting is protected and returning to editing starts a fresh idle interval", async () => {
  const h = idleHarness();
  await h.idle.observe(false, true);
  h.advance(3600);
  assert.equal(h.idle.state, "active");
  await h.idle.observe(false, false);
  h.advance(779);
  assert.equal(h.idle.state, "away");
  assert.equal(h.disconnected, 0);
});

const { downloadBlob } = await import("../static/ui.js");
test("downloads release their anchor and blob URL even if the click fails", (t) => {
  const previous = Object.getOwnPropertyDescriptor(
    globalThis,
    "document",
  );
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, "document", previous);
    else delete globalThis.document;
  });
  const revoked = [];
  const timers = [];
  t.mock.method(URL, "createObjectURL", () => "blob:test");
  t.mock.method(URL, "revokeObjectURL", (url) => revoked.push(url));
  t.mock.method(globalThis, "setTimeout", (callback) =>
    timers.push(callback),
  );
  for (const fail of [false, true]) {
    let attached = false;
    const link = {
      click() {
        assert.equal(attached, true);
        assert.equal(this.download, "文稿.pptx");
        assert.equal(this.href, "blob:test");
        if (fail) throw Error("click failed");
      },
      remove() {
        attached = false;
      },
    };
    globalThis.document = {
      createElement: () => link,
      body: {
        append: () => {
          attached = true;
        },
      },
    };
    const download = () =>
      downloadBlob(new Blob(["content"]), "文稿.pptx");
    if (fail) assert.throws(download, /click failed/);
    else download();
    assert.equal(attached, false);
  }
  timers.forEach((callback) => callback());
  assert.deepEqual(revoked, ["blob:test", "blob:test"]);
});

test("embedded mode switching asks its host without changing grant permissions", async (t) => {
  const { bindModeSwitch } = await import("../static/workspace/bindings.js");
  const previous = globalThis.document;
  const nodes = { view: {}, edit: {} };
  globalThis.document = { getElementById: (id) => nodes[id] };
  t.after(() => { globalThis.document = previous; });
  const events = [];
  let opens = 0;
  const ctx = {
    state: { embedded: true, mode: "view", embedOptions: new URLSearchParams() },
    transport: { notifyParent: (...args) => events.push(args) },
    session: { openFile: () => { opens++; return Promise.resolve(); } },
    view: { notice() {} },
  };
  bindModeSwitch(ctx);
  nodes.edit.onclick();
  assert.equal(events.length, 0);
  ctx.state.embedOptions.set("hostModeSwitch", "1");
  nodes.view.onclick();
  assert.equal(events.length, 0);
  nodes.edit.disabled = true;
  nodes.edit.onclick();
  assert.equal(events.length, 0);
  nodes.edit.disabled = false;
  nodes.edit.onclick();
  assert.deepEqual(events, [["modeRequested", { requestedMode: "edit" }]]);
  assert.equal(ctx.state.mode, "view");
  assert.equal(opens, 0);
  ctx.state.mode = "edit";
  nodes.view.onclick();
  assert.deepEqual(events.at(-1), ["modeRequested", { requestedMode: "view" }]);
});


test("HTTP workspace IDs work without secure-context randomUUID", async (t) => {
  const { randomId } = await import("../static/ui.js");
  const original = Object.getOwnPropertyDescriptor(globalThis, "crypto");
  let calls = 0;
  Object.defineProperty(globalThis, "crypto", { configurable: true, value: {
    getRandomValues(bytes) {
      calls++;
      return original.get.call(globalThis).getRandomValues(bytes);
    },
  } });
  t.after(() => Object.defineProperty(globalThis, "crypto", original));
  const ids = Array.from({ length: 20 }, () => randomId());
  assert.equal(calls, 20);
  assert.equal(new Set(ids).size, 20);
  for (const id of ids) assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
});
