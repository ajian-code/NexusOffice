import test from "node:test";
import assert from "node:assert/strict";
import { trackDraft, draftKey } from "../onlyoffice/draft.js";
import { gcm } from "../onlyoffice/gcm.js";

test("synchronous journal entries remain readable by Web Crypto and reject alteration", async () => {
  const { raw, key } = await draftKey(btoa("2".repeat(32)));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = new globalThis.TextEncoder().encode("预算\t=SUM(A1:B5)");
  const encrypted = gcm(raw, iv).encrypt(data);
  const read = () => crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, encrypted);
  assert.deepEqual(new Uint8Array(await read()), data);
  encrypted[0] ^= 1;
  await assert.rejects(read());
});

function session(t, initial = {}) {
  const saved = [], notices = [], cells = { ...initial }, events = {};
  let reviewed;
  const result = new Promise(resolve => { reviewed = resolve; });
  function element() {
    return { style: {}, append() {}, remove() {}, focus() {}, showModal() { notices.push(this); reviewed(); } };
  }
  const mocks = {
    document: { createElement: element, body: element() },
    window: { fileInfo: { DisableExport: false, NexusDraftKey: btoa("1".repeat(32)) }, localStorage: {} },
    location: { search: "" },
  };
  for (const [key, value] of Object.entries(mocks)) {
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value, configurable: true });
    t.after(() => {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    });
  }
  const api = {
    asc_registerCallback(name, fn) { events[name] = fn; },
    asc_getActiveWorksheetIndex: () => 0,
    asc_getWorksheetName: () => "预算",
    asc_getCellInfo: () => ({ asc_getMerge: () => -1 }),
    asc_findCell() {},
    isDocumentModified: () => false,
    za: { lc: () => ({
      model: { Xd: { yj: () => ({ ka: 0, sa: 0, r1: 0, r2: 0 }) } },
      JN: (x, y) => ({ Jha: () => cells[x + "," + y] ?? "" }),
    }) },
    aCb(_, text) {
      for (const [y, row] of text.split("\n").entries()) {
        for (const [x, value] of row.split("\t").entries()) {
          cells[x + "," + y] = value;
          if (x === 0 && y === 0) events.asc_onDocumentModifiedChanged();
        }
      }
    },
  };
  const win = { SSE: {}, AscCommon: { Rr: { Text: 1 } }, addEventListener() {},
    document: { getElementById: () => ({ value: "A1" }) } };
  const editor = { api, win, main: { appOptions: { isEdit: true } } };
  return { api, cells, saved, notices, result,
    start: draft => trackDraft(editor, m => { saved.push(m); reviewed(); }, draft) };
}

const block = { id: "a", committed: true, name: "预算", sheet: 0, row: 0, col: 0, address: "A1",
  range: { rows: 2, cols: 2 }, before: "\t\n\t", after: "4\t5\n6\t=A1+B1" };

test("a native paste is captured after the last formula even when modified fires at the first cell", async t => {
  const { api, start } = session(t);
  const draft = start();
  api.isDocumentModified = () => true;
  api.aCb(1, block.after);
  await Promise.resolve();
  assert.equal(draft.pending.after, block.after);
  assert.equal(draft.pending.before, block.before);
});

test("rejoin restores exactly once and waits for its own receipt", async t => {
  const { result, start, cells, saved, notices } = session(t);
  const draft = start(block);
  await result;
  assert.equal(cells["1,1"], "=A1+B1");
  assert.deepEqual(saved, ["UI_Save"]);
  assert.equal(notices.length, 0);
  draft.flushed("mine");
  draft.persisted("peer");
  assert.equal(draft.pending, block);
  draft.persisted("mine");
  assert.equal(draft.pending, null);
});

test("a change to the last destination cell blocks the entire replay and keeps the draft", async t => {
  const { result, start, cells, saved, notices } = session(t, { "1,1": "peer" });
  const draft = start(block);
  await result;
  assert.deepEqual(cells, { "1,1": "peer" });
  assert.deepEqual(saved, []);
  assert.equal(notices.length, 1);
  draft.flushed("unrelated");
  draft.persisted("unrelated");
  assert.equal(draft.pending, block);
});

test("an uncommitted input requires confirmation", async t => {
  const { result, start, cells, notices } = session(t);
  start({ ...block, range: null, before: "", after: "typing", committed: false });
  await result;
  assert.deepEqual(cells, {});
  assert.equal(notices.length, 1);
});
