import assert from "node:assert/strict";
import test from "node:test";
import { bindStorageSelectAll } from "../static/storage-browser/bindings.js";
import { createController as navigation } from "../static/storage-browser/navigation.js";
import { createController as deletion } from "../static/storage-browser/deletion.js";

function setup(t) {
  const previous = globalThis.document;
  const nodes = new Map();
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, { value: "all" });
    return nodes.get(id);
  };
  globalThis.document = { getElementById: get };
  t.after(() => {
    if (previous === undefined) delete globalThis.document;
    else globalThis.document = previous;
  });
  const ctx = {
    state: { config: {}, marked: new Set(), page: 0, directory: "documents/alpha/",
      objects: [{ name: "original.pptx", protected: true }, { name: "custom.pptx" }] },
    listing: { render() {} },
  };
  ctx.navigation = navigation(ctx);
  return { ctx, get };
}

test("storage select-all excludes managed objects", (t) => {
  const { ctx, get } = setup(t);
  bindStorageSelectAll(ctx);
  get("storage-select-all").onchange({ target: { checked: true } });
  assert.deepEqual([...ctx.state.marked], ["custom.pptx"]);
  ctx.navigation.controls();
  assert.equal(get("storage-select-all").checked, true);
  assert.equal(get("storage-upload").disabled, true);
  ctx.state.objects.pop();
  ctx.state.marked.clear();
  ctx.navigation.controls();
  assert.equal(get("storage-select-all").disabled, true);
  assert.equal(get("storage-select-all").checked, false);
});

test("mixed managed deletion is rejected before confirmation", (t) => {
  const { ctx, get } = setup(t);
  deletion(ctx).confirmDelete(ctx.state.objects);
  assert.match(get("storage-browser-error").textContent, /系统文稿目录受保护/);
  assert.equal(ctx.state.deleteItems, undefined);
});
