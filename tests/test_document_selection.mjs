import assert from "node:assert/strict";
import test from "node:test";
import { createController } from "../static/document-browser/bulk.js";

function harness(t) {
  const nodes = new Map();
  const node = () => ({
    disabled: false, hidden: false, checked: false, dataset: {}, children: [],
    setAttribute() {}, replaceChildren(...items) { this.children = items; },
    classList: { toggle() {} },
  });
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, { ...node(), id });
    return nodes.get(id);
  };
  const previous = globalThis.document;
  globalThis.document = {
    getElementById: get, createElement: node, querySelectorAll: () => [...nodes.values()],
  };
  t.after(() => { globalThis.document = previous; });
  const files = ["a", "b"].map((id) => ({ id, name: id, clientId: "test" }));
  const calls = [];
  const ctx = {
    state: { items: files, deleted: false, generation: 1, trashRetentionDays: 30 },
    deps: { notice() {}, api: async (path) => { calls.push(path); } },
    listing: { confirm: async () => true, load: async () => {} },
  };
  const controller = createController(ctx);
  const boxes = files.map((file) => controller.checkbox(file));
  return { ctx, controller, get, boxes, calls };
}

test("select all, partial selection and scope reset keep checkboxes consistent", (t) => {
  const { controller, get, boxes } = harness(t);
  get("document-select-all").checked = true;
  get("document-select-all").onchange();
  assert.ok(boxes.every((box) => box.checked));
  boxes[0].checked = false;
  boxes[0].onchange();
  assert.equal(get("document-select-all").indeterminate, true);
  assert.equal(get("document-selected").textContent, "已选 1 份（仅当前页）");
  controller.clear();
  assert.ok(boxes.every((box) => !box.checked));
  assert.equal(get("document-bulk-trash").disabled, true);
});

test("cancelled confirmation never writes and restores selection controls", async (t) => {
  const { ctx, controller, get, boxes, calls } = harness(t);
  ctx.listing.confirm = async () => false;
  boxes[0].checked = true;
  boxes[0].onchange();
  await controller.run("trash");
  assert.deepEqual(calls, []);
  assert.equal(boxes[0].checked, true);
  assert.equal(get("document-bulk-trash").disabled, false);
});

test("double clicks are ignored; a completed operation remains successful after refresh failure", async (t) => {
  const { ctx, controller, get, boxes, calls } = harness(t);
  let confirm;
  ctx.listing.confirm = () => new Promise((resolve) => { confirm = resolve; });
  ctx.listing.load = async () => { throw Error("offline"); };
  boxes[0].checked = true;
  boxes[0].onchange();
  const first = controller.run("trash");
  await controller.run("trash");
  confirm(true);
  await first;
  assert.deepEqual(calls, ["/files/a"]);
  assert.match(get("document-operation-status").textContent, /成功 1 份.*列表刷新失败/);
  assert.equal(get("document-operation-refresh").hidden, false);
  assert.equal(get("document-operation-undo").hidden, false);
});

test("scope changes while confirming invalidate a stale operation", async (t) => {
  const { ctx, controller, boxes, calls } = harness(t);
  ctx.listing.confirm = async () => { ctx.state.generation++; return true; };
  boxes[0].checked = true;
  boxes[0].onchange();
  await controller.run("trash");
  assert.deepEqual(calls, []);
});


test("bulk actions appear only after selection and empty scopes hide the toolbar", (t) => {
  const { ctx, controller, get, boxes } = harness(t);
  controller.update();
  assert.equal(get("document-bulk-trash").hidden, true);
  assert.equal(get("document-selection-hint").hidden, true);
  boxes[0].checked = true;
  boxes[0].onchange();
  assert.equal(get("document-bulk-trash").hidden, false);
  ctx.state.deleted = true;
  controller.update();
  assert.equal(get("document-bulk-trash").hidden, true);
  assert.equal(get("document-bulk-restore").hidden, false);
  controller.clear();
  ctx.state.items = [];
  controller.update();
  assert.equal(get("document-bulk-bar").hidden, true);
});


test("restore result links back to the original source, or all documents for mixed sources", async (t) => {
  const { ctx, controller, get } = harness(t);
  const destinations = [];
  ctx.deps.onNavigate = (...args) => destinations.push(args);
  await controller.run("restore", ctx.state.items);
  assert.equal(get("document-operation-view").hidden, false);
  assert.equal(get("document-operation-view").textContent, "返回来源文稿");
  get("document-operation-view").onclick();
  await controller.run("restore", [{ ...ctx.state.items[0], clientId: "other" }, ctx.state.items[1]]);
  assert.equal(get("document-operation-view").textContent, "查看全部文档");
  get("document-operation-view").onclick();
  assert.deepEqual(destinations, [["test", false], ["", false]]);
});
