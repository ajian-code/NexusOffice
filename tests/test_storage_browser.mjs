import assert from "node:assert/strict";
import test from "node:test";
import { createStorageBrowser } from "../static/storage-browser/index.js";

class Element {
  children = [];
  value = "";
  dataset = {};
  hidden = false;
  classList = { add() {}, remove() {}, toggle() {} };
  append(...nodes) {
    this.children.push(...nodes);
  }
  prepend(...nodes) {
    this.children.unshift(...nodes);
  }
  replaceChildren(...nodes) {
    this.children = nodes;
  }
  setAttribute() {}
  addEventListener() {}
  closest() {
    return this;
  }
  showModal() {
    this.open = true;
  }
  close() {
    this.open = false;
  }
}

function harness(t) {
  const nodes = new Map();
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  for (const [name, value] of Object.entries({
    document: {
      getElementById: get,
      createElement: () => new Element(),
      createElementNS: () => new Element(),
      body: new Element(),
    },
    window: { addEventListener() {} },
  })) {
    const original = Object.getOwnPropertyDescriptor(globalThis, name);
    globalThis[name] = value;
    t.after(() => {
      if (original) Object.defineProperty(globalThis, name, original);
      else delete globalThis[name];
    });
  }
  get("storage-type").value = "all";
  get("storage-sort").value = "name";
  let objects = ["notes.txt", "slides.pptx"].map((name) => ({
    name,
    size: 10,
    updatedAt: "2026-01-01T00:00:00Z",
  }));
  const calls = [];
  const browser = createStorageBrowser({
    api: async (path, options) => {
      const body = JSON.parse(options.body);
      calls.push({ path, body, method: options.method });
      if (path.endsWith("/objects"))
        return { objects, folders: [], nextCursor: "" };
      if (path.endsWith("/delete"))
        objects = objects.filter((o) => o.name !== body.name);
      return {};
    },
    getToken: () => "test-token",
    errors: {},
    onDelete: async () => {},
  });
  const connect = () =>
    browser.connect({ provider: "s3", bucket: "audit" });
  return { browser, get, calls, connect };
}

test("the assembled storage browser lists objects without injected serialization helpers", async (t) => {
  const h = harness(t);
  await h.connect();
  assert.equal(h.get("storage-browser-error").hidden, true);
  assert.equal(h.get("storage-browser-status").textContent, "已连接");
  assert.equal(h.get("storage-object-list").children.length, 2);
  assert.equal(h.calls[0].method, "POST");
  assert.equal(h.calls[0].body.bucket, "audit");
});

test("select-all follows the visible filter and bulk delete uses the selected object names", async (t) => {
  const h = harness(t);
  await h.connect();
  h.get("storage-type").value = "text";
  h.get("storage-type").onchange();
  h.get("storage-select-all").onchange({ target: { checked: true } });
  assert.equal(
    h.get("storage-delete-selected").textContent,
    "删除所选 (1)",
  );
  h.get("storage-delete-selected").onclick();
  assert.equal(h.get("storage-delete-name").textContent, "notes.txt");
  await h.get("storage-delete-form").onsubmit({ preventDefault() {} });
  assert.equal(h.get("storage-delete-dialog").open, false);
  assert.deepEqual(
    h.calls
      .filter((c) => c.path.endsWith("/delete"))
      .map((c) => c.body.name),
    ["notes.txt"],
  );
  h.get("storage-type").value = "all";
  h.get("storage-type").onchange();
  assert.equal(h.get("storage-object-list").children.length, 1);
});

test("text preview fetches the object using the current credentials and config", async (t) => {
  const h = harness(t);
  await h.connect();
  t.mock.method(globalThis, "fetch", async (path, options) => {
    assert.equal(path, "/api/v1/admin/settings/storage/object/download");
    assert.equal(options.headers.Authorization, "Bearer test-token");
    assert.equal(JSON.parse(options.body).name, "notes.txt");
    return new Response("preview content");
  });
  const row = h.get("storage-object-list").children[0];
  await row.children[1].onclick();
  assert.equal(
    h.get("storage-preview-body").children[0].textContent,
    "preview content",
  );
  await h.browser.close();
  assert.equal(h.get("storage-preview-body").children.length, 0);
});
