import assert from "node:assert/strict";
import test from "node:test";
import { bindConnections, populateConnections } from "../static/admin/storage-connection.js";
import { createController } from "../static/admin/settings.js";

function fixture(t, activeStorageId = "current") {
  const previous = globalThis.document;
  t.after(() => { globalThis.document = previous; });
  const nodes = new Map();
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, {
      value: "", hidden: false, children: [],
      replaceChildren() { this.children = []; },
      append(child) { this.children.push(child); },
      reportValidity() { return true; },
    });
    return nodes.get(id);
  };
  globalThis.document = { getElementById: get, createElement: () => ({}) };
  const config = { provider: "s3", endpoint: "https://storage.example.com", bucket: "ppt",
    prefix: "docs", region: "", accessKeyId: "test-key", pathStyle: true, cname: false };
  const data = {
    activeStorageId,
    storage: activeStorageId ? config : { ...config, provider: "local" },
    storageConnections: [
      { ...config, id: "old", revision: "r1" },
      { ...config, id: "current", revision: "r2" },
    ],
  };
  const calls = [];
  const ctx = {
    state: {}, storage: { reset() {}, async connect() {} },
    session: { async api(path, options) { calls.push({ path, ...options }); } },
    view: { notice() {}, showError(_, error) { throw error; } },
  };
  ctx.settings = createController(ctx);
  ctx.settings.refreshSettings = async () => {};
  ctx.settings.showSettingsTab = () => { calls.push({ refresh: true }); };
  bindConnections(ctx);
  populateConnections(ctx, data);
  return { get, ctx, calls, data };
}

test("default save updates the active connection, with its revision", async (t) => {
  const { get, ctx, calls } = fixture(t);
  assert.equal(get("storage-connection").value, "current");
  assert.equal(get("storage-connections").open, false);
  assert.equal(get("storage-bucket").disabled, true);
  await ctx.settings.storageAction(false);
  assert.equal(calls[0].path, "/admin/settings/storage/connections/current");
  assert.equal(calls[0].method, "PUT");
  assert.equal(JSON.parse(calls[0].body).expectedRevision, "r2");
});

test("replacement starts empty; cancelling restores the active settings without a request", (t) => {
  const { get, calls } = fixture(t);
  get("storage-change").onclick();
  assert.equal(get("storage-endpoint").value, "");
  assert.equal(get("storage-bucket").disabled, false);
  assert.equal(get("storage-secret").required, true);
  assert.equal(get("storage-migration-section").hidden, true);
  get("storage-endpoint").value = "https://other.example.com";
  get("storage-cancel").onclick();
  assert.equal(get("storage-endpoint").value, "https://storage.example.com");
  assert.equal(get("storage-operation").value, "update");
  assert.equal(get("storage-secret").required, false);
  assert.equal(get("storage-migration-section").hidden, false);
  assert.deepEqual(calls, [{ refresh: true }]);
});

test("old connections remain editable when current storage is local", async (t) => {
  const { get, ctx, calls } = fixture(t, null);
  assert.equal(get("storage-provider").value, "local");
  assert.equal(get("storage-save").hidden, true);
  assert.equal(get("storage-browser").hidden, true);
  assert.equal(get("storage-connections").hidden, false);
  get("storage-connection").value = "old";
  get("storage-connection").onchange();
  await ctx.settings.storageAction(true);
  assert.equal(calls[0].path, "/admin/settings/storage/connections/old/test");
  assert.equal(JSON.parse(calls[0].body).expectedRevision, "r1");
  get("storage-cancel").onclick();
  assert.equal(get("storage-provider").value, "local");
});

test("replacement uses the switch endpoint without a previous connection revision", async (t) => {
  const { get, ctx, calls } = fixture(t);
  get("storage-change").onclick();
  get("storage-endpoint").value = "https://new.example.com";
  await ctx.settings.storageAction(false);
  assert.equal(calls[0].path, "/admin/settings/storage");
  assert.equal(calls[0].method, "POST");
  assert.equal(JSON.parse(calls[0].body).expectedRevision, undefined);
});

test("NAS uses its own test and save actions without replacing managed storage", async (t) => {
  const { ctx, get, calls } = fixture(t);
  ctx.nas = {
    show(provider) { calls.push(provider); },
    submit(test) { calls.push(test ? "test" : "save"); },
  };
  const provider = get("storage-provider");
  for (const value of ["smb", "nfs", "webdav"]) {
    provider.value = value;
    provider.onchange();
    assert.equal(get("storage-operation").value, "nas");
    assert.equal(get("object-storage-fields").disabled, true);
    assert.equal(get("storage-migration-section").hidden, true);
    assert.equal(get("storage-save").textContent, "保存");
    await ctx.settings.storageAction(true);
    await ctx.settings.storageAction(false);
    assert.deepEqual(calls.splice(0), [value, "test", "save"]);
  }
  provider.value = "s3";
  provider.onchange();
  assert.equal(get("storage-operation").value, "update");
  assert.equal(get("storage-bucket").value, "ppt");
  assert.equal(get("object-storage-fields").disabled, false);
  assert.equal(get("storage-browser").hidden, false);
});
