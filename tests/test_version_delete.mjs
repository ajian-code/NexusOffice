import assert from "node:assert/strict";
import test from "node:test";
import { createController } from "../static/document-browser/history.js";
import { createController as createListing } from "../static/document-browser/listing.js";

class Element {
  children = [];
  listeners = new Map();
  open = false;
  hidden = true;
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  remove() { this.removed = true; }
  addEventListener(name, handler) { this.listeners.set(name, handler); }
  showModal() { this.open = true; }
  close(value) {
    this.returnValue = value;
    this.open = false;
    this.listeners.get("close")?.();
  }
}

function harness(t, failure, batch = false) {
  const previous = globalThis.document;
  const nodes = new Map();
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  globalThis.document = { getElementById: get, createElement: () => new Element() };
  t.after(() => {
    if (previous === undefined) delete globalThis.document;
    else globalThis.document = previous;
  });
  const deleted = new Set();
  const calls = [];
  const versions = [
    { id: "current", current: true, canDelete: false, source: "save" },
    { id: "old", canDelete: true, source: "save" },
    { id: "original", canDelete: false, source: "original" },
  ].map((v) => ({ ...v, savedAt: 1, size: 20 }));
  if (batch) versions.splice(2, 0, { ...versions[1], id: "older" });
  const ctx = {
    state: {},
    deps: {
      notice: (message) => calls.push(message),
      api: async (path, options) => {
        if (["DELETE", "POST"].includes(options?.method)) {
          const ids = options.method === "POST" ? JSON.parse(options.body).versionIds : [path.split("/").at(-1)];
          calls.push(options.method === "POST" ? [path, "POST", ids] : [path, "DELETE"]);
          if (failure === "delete") throw Error("删除失败");
          for (const id of ids) deleted.add(id);
        } else {
          if (deleted.size && failure === "refresh") throw Error("刷新失败");
          return versions.filter((v) => !deleted.has(v.id));
        }
      },
    },
  };
  ctx.listing = createListing(ctx);
  return { ctx, get, calls, controller: createController(ctx) };
}

test("batch selection excludes protected rows and updates select-all state", async (t) => {
  const h = harness(t, null, true);
  await h.controller.showHistory({ id: "file", name: "test.pptx" });
  const rows = h.get("history-list").children;
  assert.equal(rows[0].children[0].children[0].type, undefined);
  assert.equal(rows[3].children[0].children[0].type, undefined);
  const checkboxes = [rows[1], rows[2]].map((row) => row.children[0].children[0].children[0]);
  const all = h.get("history-select-all");
  const button = h.get("history-delete-selected");
  assert.equal(button.disabled, true);
  checkboxes[0].checked = true;
  checkboxes[0].onchange();
  assert.equal(all.indeterminate, true);
  assert.equal(all.checked, false);
  assert.equal(button.textContent, "删除所选（1）");
  all.checked = true;
  all.onchange();
  assert.equal(all.indeterminate, false);
  assert.equal(button.textContent, "删除所选（2）");
  assert.ok(checkboxes.every((box) => box.checked));
  all.checked = false;
  all.onchange();
  await button.onclick();
  assert.equal(button.disabled, true);
  assert.deepEqual(h.calls, []);
  assert.equal(h.get("file-action-dialog").open, false);
});

for (const failure of [null, "delete", "refresh"]) {
  test(`batch deletion handles ${failure || "success"}`, async (t) => {
    const h = harness(t, failure, true);
    await h.controller.showHistory({ id: "file", name: "test.pptx" });
    const rows = h.get("history-list").children;
    const all = h.get("history-select-all");
    const button = h.get("history-delete-selected");
    all.checked = true;
    all.onchange();
    const deleting = button.onclick();
    assert.equal(h.get("history-controls").disabled, true);
    assert.match(h.get("file-action-description").textContent, /2 条历史记录/);
    await button.onclick();
    assert.deepEqual(h.calls, []);
    h.get("file-action-dialog").close("confirm");
    await deleting;
    assert.deepEqual(h.calls, [["/files/file/versions/delete", "POST", ["old", "older"]]]);
    assert.equal(h.get("history-controls").disabled, false);
    assert.equal(Boolean(rows[1].removed), failure !== "delete");
    assert.equal(Boolean(rows[2].removed), failure !== "delete");
    assert.equal(button.textContent, failure === "delete" ? "删除所选（2）" : "删除所选（0）");
    if (failure) assert.match(h.get("history-error").textContent, failure === "delete" ? /删除失败/ : /已删除.*刷新失败/);
    else {
      assert.equal(h.get("history-list").children.length, 2);
      assert.equal(h.get("history-selection").hidden, true);
    }
  });
}

for (const reason of ["cancel", "switch", "close", "reopen"]) {
  test(`no batch deletion after ${reason}`, async (t) => {
    const h = harness(t, null, true);
    const file = { id: "file", name: "test.pptx" };
    await h.controller.showHistory(file);
    h.get("history-select-all").checked = true;
    h.get("history-select-all").onchange();
    const deleting = h.get("history-delete-selected").onclick();
    if (reason === "switch") await h.controller.showHistory({ id: "other" });
    if (reason === "close") h.get("history-dialog").close();
    if (reason === "reopen") await h.controller.showHistory(file);
    h.get("file-action-dialog").close(reason === "cancel" ? "cancel" : "confirm");
    await deleting;
    assert.deepEqual(h.calls, []);
    assert.equal(h.get("history-controls").disabled, false);
  });
}

for (const failure of [null, "delete", "refresh"]) {
  test(`history deletion handles ${failure || "success"}`, async (t) => {
    const h = harness(t, failure);
    await h.controller.showHistory({ id: "file", name: "test.pptx" });
    const rows = h.get("history-list").children;
    const labels = (row) => row.children[1].children.map((b) => b.textContent);
    assert.deepEqual(labels(rows[0]), ["下载"]);
    assert.deepEqual(labels(rows[2]), ["下载", "恢复"]);
    assert.deepEqual(labels(rows[1]), ["下载", "恢复", "删除"]);
    const button = rows[1].children[1].children[2];
    const deleting = button.onclick();
    assert.equal(button.disabled, true);
    assert.equal(h.get("file-action-dialog").open, true);
    assert.match(h.get("file-action-description").textContent, /无法撤销/);
    h.get("file-action-dialog").close("confirm");
    await deleting;
    assert.deepEqual(h.calls, [["/files/file/versions/old", "DELETE"]]);
    assert.equal(h.get("history-dialog").open, true);
    assert.equal(button.disabled, false);
    if (failure) {
      assert.equal(h.get("history-error").hidden, false);
      assert.match(h.get("history-error").textContent, failure === "delete" ? /删除失败/ : /已删除.*刷新失败/);
    } else assert.equal(h.get("history-list").children.length, 2);
    assert.equal(Boolean(rows[1].removed), failure !== "delete");
  });
}

for (const reason of ["cancel", "switch", "close"]) {
  test(`no deletion after ${reason}`, async (t) => {
    const h = harness(t);
    await h.controller.showHistory({ id: "file", name: "test.pptx" });
    const deleting = h.get("history-list").children[1].children[1].children[2].onclick();
    if (reason === "switch") h.ctx.state.historyFile = { id: "other" };
    if (reason === "close") h.get("history-dialog").close();
    h.get("file-action-dialog").close(reason === "cancel" ? "cancel" : "confirm");
    await deleting;
    assert.deepEqual(h.calls, []);
  });
}
