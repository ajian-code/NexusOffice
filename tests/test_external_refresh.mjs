import assert from "node:assert/strict";
import test from "node:test";
import { createController } from "../static/workspace/opening.js";
import { createController as createPolling } from "../static/workspace/polling.js";
import { bindEditor } from "../static/workspace/session-bindings.js";

function fixture(t) {
  const nodes = new Map();
  const timers = new Map();
  const events = [];
  const failures = [];
  const navigations = [];
  let released = 0;
  let timerId = 0;
  const globals = {
    document: { getElementById: (id) => {
      if (!nodes.has(id)) nodes.set(id, { hidden: true });
      return nodes.get(id);
    } },
    window: { parent: {} },
    location: { origin: "https://nexus.example", replace: (url) => navigations.push(url) },
    setTimeout: (callback, ms) => { timers.set(++timerId, { callback, ms }); return timerId; },
    clearTimeout: (id) => timers.delete(id),
  };
  for (const [name, value] of Object.entries(globals)) {
    const previous = globalThis[name];
    globalThis[name] = value;
    t.after(() => { globalThis[name] = previous; });
  }
  const ctx = {
    state: {
      embedded: true, auth: "browser-token", errors: {},
      current: { id: "file", externalId: "external", version: "v1", source: "external", businessUrl: "https://business.example/file" },
      context: { grantId: "a".repeat(32), versionPolicy: "latest" },
    },
    idle: { state: "active" },
    session: {
      openFailed: (...args) => { controller.stop(); failures.push(args); },
      releaseSession: async () => { released++; },
      terminate: () => { throw new Error("must not terminate refresh on stale authorization"); },
    },
    transport: { api: async () => ({ error: "EXTERNAL_VERSION_CONFLICT" }), notifyParent: (...args) => events.push(args) },
  };
  const controller = createController(ctx);
  const node = (id) => document.getElementById(id);
  const tick = async (ms) => {
    const entry = [...timers].find(([, value]) => value.ms === ms);
    assert.ok(entry, `expected timer ${ms}`);
    timers.delete(entry[0]);
    await entry[1].callback();
  };
  const conflict = () => controller.failed("EXTERNAL_VERSION_CONFLICT", "fallback");
  const reply = (extra = {}) => ({ requestId: events.at(-1)?.[1].requestId, status: "ready", url: `https://nexus.example/embed/${"b".repeat(32)}#ticket=fresh`, ...extra });
  return { ctx, controller, node, tick, events, failures, navigations, timers, conflict, reply, released: () => released };
}

test("opening polls the exact load and reports conflicts without waiting for engine timeout", async (t) => {
  const f = fixture(t);
  let request;
  f.ctx.transport.api = async (...args) => { request = args; return { error: "EXTERNAL_VERSION_CONFLICT" }; };
  f.controller.start("load-1");
  await f.tick(1000);
  assert.deepEqual(request, ["/embed/load-status?loadId=load-1", {}, "browser-token"]);
  assert.match(f.failures[0][0], /已更新/);
  assert.equal(f.node("source-refresh").hidden, false);
  assert.equal(f.node("retry").hidden, true);
  assert.equal(f.node("source-business-link").href, "https://business.example/file");
  assert.equal(f.timers.size, 0);
});

test("a previous load's delayed failure cannot close a new or already loaded document", async (t) => {
  const f = fixture(t);
  let finish;
  f.ctx.transport.api = () => new Promise((resolve) => { finish = resolve; });
  f.controller.start("old");
  const polling = f.tick(1000);
  f.controller.reset();
  f.controller.start("new");
  finish({ error: "EXTERNAL_VERSION_CONFLICT" });
  await polling;
  assert.equal(f.failures.length, 0);
  const second = f.tick(1000);
  f.ctx.state.everLoaded = true;
  f.controller.stop();
  finish({ error: "EXTERNAL_VERSION_CONFLICT" });
  await second;
  assert.equal(f.failures.length, 0);
});

test("refresh releases own session, deduplicates clicks and accepts only correlated fresh URLs", async (t) => {
  const f = fixture(t);
  f.conflict();
  await f.controller.requestRefresh();
  await f.controller.requestRefresh();
  assert.equal(f.released(), 1);
  assert.equal(f.events.length, 1);
  assert.equal(f.events[0][0], "refreshRequested");
  assert.equal(f.events[0][1].expectedVersion, "v1");
  f.controller.receive(f.reply({ requestId: "unrelated" }));
  assert.equal(f.navigations.length, 0);
  f.controller.receive(f.reply());
  assert.equal(f.navigations.length, 1);
  assert.equal(f.timers.size, 0);
});

test("bad origin, credentials, reused grant and missing tickets never navigate", async (t) => {
  const f = fixture(t);
  for (const url of [
    `https://attacker.example/embed/${"b".repeat(32)}#ticket=fresh`,
    `https://user:password@nexus.example/embed/${"b".repeat(32)}#ticket=fresh`,
    `https://nexus.example/embed/${"a".repeat(32)}#ticket=fresh`,
    `https://nexus.example/embed/${"b".repeat(32)}`,
  ]) {
    f.controller.reset();
    f.conflict();
    await f.controller.requestRefresh();
    f.controller.receive(f.reply({ url }));
    assert.match(f.node("loading-text").textContent, /链接无效/);
  }
  assert.equal(f.navigations.length, 0);
});

test("timeout covers session release and rejects late replies with bounded manual retries", async (t) => {
  const f = fixture(t);
  f.conflict();
  let release;
  f.ctx.session.releaseSession = () => new Promise((resolve) => { release = resolve; });
  const opening = f.controller.requestRefresh();
  await f.tick(30000);
  release();
  await opening;
  assert.equal(f.events.length, 0);
  f.ctx.session.releaseSession = async () => {};
  for (let i = 0; i < 2; i++) {
    await f.controller.requestRefresh();
    const old = f.reply();
    await f.tick(30000);
    f.controller.receive(old);
  }
  await f.controller.requestRefresh();
  assert.equal(f.events.length, 2);
  assert.equal(f.navigations.length, 0);
  assert.equal(f.node("source-refresh").disabled, true);
});

test("historical, loaded, unsaved and recovery states cannot request a latest-version refresh", async (t) => {
  const f = fixture(t);
  for (const flag of ["everLoaded", "dirty", "unconfirmed", "pendingSave"]) {
    f.ctx.state[flag] = true;
    f.conflict();
    await f.controller.requestRefresh();
    assert.equal(f.node("source-refresh").hidden, true);
    f.ctx.state[flag] = false;
  }
  for (const context of [{ versionPolicy: "pinned" }, { recovery: { count: 1 } }]) {
    f.ctx.state.context = context;
    f.conflict();
    await f.controller.requestRefresh();
    assert.equal(f.node("source-refresh").hidden, true);
  }
  assert.equal(f.events.length, 0);
});

test("context polling cannot cancel host refresh when registration revokes the old grant", async (t) => {
  const f = fixture(t);
  const polling = createPolling(f.ctx);
  let reject;
  let calls = 0;
  f.ctx.transport.api = () => { calls++; return new Promise((_, fail) => { reject = fail; }); };
  const running = polling.refreshEditorContext();
  f.conflict();
  reject(Object.assign(new Error("revoked"), { code: "SESSION_EXPIRED" }));
  await running;
  await polling.refreshEditorContext();
  assert.equal(calls, 1);
});

test("refresh replies require the parent window, origin, file and grant", async (t) => {
  const f = fixture(t);
  let receive;
  let accepted = 0;
  window.addEventListener = (_, handler) => { receive = handler; };
  f.ctx.opening = { receive: () => { accepted++; } };
  f.ctx.state.context.parentOrigin = "https://business.example";
  bindEditor(f.ctx);
  const data = {
    source: "presentation-host", type: "refreshResult", fileId: "file",
    grantId: f.ctx.state.context.grantId,
  };
  const event = { source: window.parent, origin: "https://business.example", data };
  for (const changed of [
    { origin: "https://attacker.example" }, { source: {} },
    { data: { ...data, fileId: "other" } },
    { data: { ...data, grantId: "expired-grant" } },
  ]) await receive({ ...event, ...changed });
  assert.equal(accepted, 0);
  await receive(event);
  assert.equal(accepted, 1);
});

test("business refusal shows a known reason and permits a manual retry", async (t) => {
  const f = fixture(t);
  f.ctx.state.errors.EXTERNAL_FILE_BUSY = "等待其他编辑者关闭";
  f.conflict();
  await f.controller.requestRefresh();
  f.controller.receive(f.reply({ status: "failed", code: "EXTERNAL_FILE_BUSY" }));
  assert.equal(f.node("loading-text").textContent, "等待其他编辑者关闭");
  assert.equal(f.node("source-refresh").disabled, false);
  assert.equal(f.navigations.length, 0);
  await f.controller.requestRefresh();
  assert.equal(f.events.length, 2);
});
