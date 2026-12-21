import test from "node:test";
import assert from "node:assert/strict";
import { checkpoints, download, protect, serialize } from "../onlyoffice/recovery.js";
import { createController } from "../static/workspace/messages.js";

test("late encryption and old save receipts cannot overwrite or clear the latest copy", async () => {
  const writes = [], pending = [];
  const storage = {
    write: (value, valid) => new Promise(resolve => pending.push(() => {
      if (valid()) writes.push(value);
      resolve();
    })),
    async clear() { writes.push("saved"); },
  };
  let revision = 0;
  const state = checkpoints(() => ++revision, storage, assert.fail);
  state.changed();
  const first = state.finish();
  state.flushed("a");
  state.changed();
  const second = state.finish();
  await state.persisted("a");
  pending[1]();
  await second;
  pending[0]();
  await first;
  assert.equal(state.pending, true);
  assert.deepEqual(writes, [2]);
  state.flushed("b");
  await state.persisted("foreign");
  await state.persisted("b");
  assert.equal(state.pending, false);
  assert.deepEqual(writes, [2, "saved"]);
});

test("a confirmed revision cannot be recreated by an outstanding encryption", async () => {
  let complete;
  const state = checkpoints(() => 1, {
    write: (_, valid) => new Promise(resolve => { complete = () => { resolve(); return valid(); }; }),
    async clear() {},
  }, assert.fail);
  state.changed();
  const done = state.finish();
  state.flushed("ok");
  await state.persisted("ok");
  assert.equal(complete(), false);
  assert.equal(await done, true);
});

test("blocked storage leaves a pending edit and reports the failure", async () => {
  let warned = 0;
  const state = checkpoints(() => 1, {
    async write() { throw new Error("Quota exceeded"); },
  }, () => warned++);
  state.changed();
  assert.equal(await state.finish(), false);
  assert.equal(state.pending, true);
  assert.equal(warned, 1);
});

test("snapshot and conversion failures leave original editor settings and writers intact", () => {
  const win = { PE: {}, IsEmbedImagesInInternalFormat: false, Asc: {
    c_oAscFileType: { PPTX: 1 }, asc_CDownloadOptions: class {},
  } };
  const api = {
    va: { YVh() {
      assert.equal(win.IsEmbedImagesInInternalFormat, true);
      throw new Error("Unavailable");
    } },
    n3f() {},
    asc_DownloadAs() { this.n3f(null, null, { c: "unexpected" }); },
  };
  const original = api.n3f;
  assert.throws(() => serialize({ win, api }), /Unavailable/);
  assert.equal(win.IsEmbedImagesInInternalFormat, false);
  assert.throws(() => download({ win, api }, Buffer.from("XLSY;v10;")), /Incompatible/);
  assert.throws(() => download({ win, api }, Buffer.from("PPTY;v10;")), /Unexpected/);
  assert.equal(api.n3f, original);
});

test("no recovery capability without an export grant", () => {
  globalThis.window = { fileInfo: { NexusDraftKey: "secret", DisableExport: true } };
  assert.equal(protect({ win: { SSE: {} } }, assert.fail), undefined);
});

test("download rechecks current access, document and session", async () => {
  const nodes = {}, sent = [];
  globalThis.Option = class { constructor(_, value) { this.value = value; } };
  globalThis.document = { getElementById: id => nodes[id] ??= {
    replaceChildren(...choices) { this.value = choices[0]?.value; },
  } };
  const context = { editorActive: true, mode: "edit", allowDownload: true, grantId: "grant", file: { id: "f" } };
  let fresh = context;
  const state = { auth: "auth", current: context.file, context };
  const messages = createController({
    state, label: a => a, view: { notice() {} },
    transport: { api: async () => fresh, post: (...args) => sent.push(args) },
  });
  messages.handleCopies({ copies: [{ id: "older", time: 100 }, { id: "latest", time: 200 }] });
  const click = nodes["local-copy-download"].onclick;
  for (const change of [{ editorActive: false }, { allowDownload: false }, { mode: "view" },
    { grantId: "other" }, { file: { id: "g" } }]) {
    fresh = { ...context, ...change };
    await click();
  }
  fresh = context;
  await click();
  const navigating = click();
  state.auth = "changed";
  await navigating;
  assert.deepEqual(sent, [["Nexus_Copy", { id: "latest", operation: "download" }]]);
});
