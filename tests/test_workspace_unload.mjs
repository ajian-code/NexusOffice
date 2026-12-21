import assert from "node:assert/strict";
import test from "node:test";
import { bindHomeLink } from "../static/workspace/library-bindings.js";
import { bindPagehide } from "../static/workspace/session-bindings.js";

test("both workspace logos only navigate home after the editor closes", async t => {
  const elements = { "group-back": {}, "home-link": {}, "editor-home": {} };
  const previous = { document: globalThis.document, location: globalThis.location };
  t.after(() => Object.assign(globalThis, previous));
  const visits = [];
  globalThis.document = { getElementById: id => elements[id] };
  globalThis.location = { assign: url => visits.push(url) };
  let saved = false;
  const ctx = { state: { current: { id: "one" } }, session: { close: async () => saved } };
  bindHomeLink(ctx);
  for (const id of ["home-link", "editor-home"]) {
    const link = elements[id];
    link.href = "/workspace/nas";
    let prevented = false;
    const click = () => link.onclick({ currentTarget: link, preventDefault() { prevented = true; } });
    saved = false;
    await click();
    assert.ok(prevented);
    assert.equal(visits.length, 0);
    saved = true;
    await click();
    assert.equal(visits.pop(), "/workspace/nas");
  }
});

test("leaving a workspace revokes its grant without changing embedded or cached pages", async (t) => {
  let hide;
  const previous = Object.getOwnPropertyDescriptor(globalThis, "window");
  globalThis.window = {
    addEventListener: (_, callback) => {
      hide = callback;
    },
  };
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, "window", previous);
    else delete globalThis.window;
  });
  const requests = [];
  t.mock.method(globalThis, "fetch", async (...args) => {
    requests.push(args);
  });
  const ctx = {
    state: {
      current: { id: "one" },
      context: { grantId: "grant-one" },
      workspaceAuth: "workspace-token",
    },
  };
  bindPagehide(ctx);
  hide({ persisted: true });
  ctx.state.embedded = true;
  hide({ persisted: false });
  assert.equal(requests.length, 0);
  ctx.state.embedded = false;
  hide({ persisted: false });
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], "/api/v1/files/one/grants/grant-one");
  assert.deepEqual(requests[0][1], {
    method: "DELETE",
    headers: { Authorization: "Bearer workspace-token" },
    keepalive: true,
  });
  ctx.state.context = null;
  hide({ persisted: false });
  assert.equal(requests.length, 1);
});
