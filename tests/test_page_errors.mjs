import assert from "node:assert/strict";
import test from "node:test";
import { bindRenameForm } from "../static/document-browser/bindings.js";
import { createController as createHistory } from "../static/document-browser/history.js";
import { bindAdminLogout } from "../static/admin/bindings.js";
import { createController as createWorkspaceView } from "../static/workspace/view.js";

function documentHarness(t) {
  const nodes = new Map();
  const element = () => ({
    children: [],
    dataset: {},
    open: true,
    hidden: true,
    value: "renamed.pptx",
    append(...children) {
      this.children.push(...children);
    },
    replaceChildren(...children) {
      this.children = children;
    },
    showModal() {
      this.open = true;
    },
    close() {
      this.open = false;
    },
  });
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  };
  const original = Object.getOwnPropertyDescriptor(
    globalThis,
    "document",
  );
  globalThis.document = { getElementById: get, createElement: element };
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "document", original);
    else delete globalThis.document;
  });
  return get;
}

test("workspace notices reveal the main panel behind mobile navigation", (t) => {
  const get = documentHarness(t);
  const classes = new Set(["library-visible"]);
  get("workspace").classList = { remove: (name) => classes.delete(name) };
  const view = createWorkspaceView({});
  view.notice("Request failed");
  assert.equal(classes.has("library-visible"), false);
  assert.equal(get("notice").hidden, false);
  assert.equal(get("notice").textContent, "Request failed");
  assert.equal(get("notice").dataset.kind, "error");
  view.notice("Created", "success");
  assert.equal(get("notice").dataset.kind, "success");
  classes.add("library-visible");
  view.notice();
  assert.equal(classes.has("library-visible"), true);
  assert.equal(get("notice").hidden, true);
});

test("rename refresh errors remain visible after the dialog closes", async (t) => {
  const get = documentHarness(t);
  const notices = [];
  const ctx = {
    state: { renaming: { id: "one" } },
    deps: {
      api: async () => ({ id: "one" }),
      onChanged() {},
      notice: (s) => notices.push(s),
    },
    listing: {
      load: async () => {
        throw Error("refresh failed");
      },
    },
  };
  bindRenameForm(ctx);
  await get("rename-form").onsubmit({ preventDefault() {} });
  assert.equal(get("rename-dialog").open, false);
  assert.deepEqual(notices, ["refresh failed"]);
  assert.equal(get("rename-submit").disabled, false);
});

test("history download errors are shown inside the open history dialog", async (t) => {
  const get = documentHarness(t);
  const actions = [];
  const ctx = {
    state: {},
    deps: {
      api: async () => [{ id: "v1", current: true, size: 5 }],
      token: () => "token",
    },
    listing: {
      action: (label, run) => {
        actions.push(run);
        return {};
      },
    },
  };
  t.mock.method(
    globalThis,
    "fetch",
    async () => new Response("offline", { status: 503 }),
  );
  await createHistory(ctx).showHistory({ id: "one", name: "test.pptx" });
  await actions[0]();
  assert.equal(get("history-dialog").open, true);
  assert.equal(get("history-error").hidden, false);
  assert.match(get("history-error").textContent, /下载失败/);
});

test("logout errors from settings use the visible page notice", async (t) => {
  const get = documentHarness(t);
  const notices = [];
  bindAdminLogout({
    storage: { close: async () => {} },
    session: {
      api: async () => {
        throw Error("logout offline");
      },
    },
    view: { notice: (...args) => notices.push(args) },
  });
  await get("admin-logout").onclick();
  assert.deepEqual(notices, [["logout offline", true]]);
});
