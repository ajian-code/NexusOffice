import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const origin = "https://office.example";
const script = readFileSync(new URL("../static/nexus-office.js", import.meta.url), "utf8");

function fixture(browserCrypto = crypto) {
  const emitted = [], received = [];
  let listener, removed = false;
  const window = {
    addEventListener: (_, cb) => { listener = cb; },
    removeEventListener: (_, cb) => { if (listener === cb) listener = null; },
  };
  vm.runInNewContext(script, {
    document: { currentScript: { src: origin + "/static/nexus-office.js" } },
    window, URL, crypto: browserCrypto, setTimeout, clearTimeout, Error,
  });
  const frame = {
    contentWindow: { postMessage: (data, dest) => { assert.equal(dest, origin); emitted.push(data); } },
    remove() { removed = true; },
  };
  const grant = { id: "one", url: origin + "/embed/one#ticket=test", fileId: "test", mode: "edit" };
  const open = g => window.NexusOffice.open(frame, g, msg => received.push(msg));
  const editor = open(grant);
  const event = (type, data = {}, overrides = {}) => listener({
    origin, source: frame.contentWindow, ...overrides,
    data: { source: "presentation-service", grantId: grant.id, fileId: grant.fileId,
      requestId: emitted.at(-1)?.requestId, type, ...data },
  });
  return { editor, emitted, received, event, open, grant, removed: () => removed };
}

test("LAN HTTP can send a save request without randomUUID", async () => {
  const { editor, emitted, event } = fixture({ getRandomValues: crypto.getRandomValues.bind(crypto) });
  event("ready");
  const receipt = editor.save();
  assert.match(emitted[0].requestId, /^[0-9a-f]{32}$/);
  event("saved");
  await receipt;
});

test("the SDK verifies the frame, origin, document, grant and matching receipt", async () => {
  const { editor, emitted, received, event, open, grant } = fixture();
  assert.throws(() => open({ ...grant, url: "https://other.example/embed/one" }));
  event("ready", {}, { source: {} });
  event("ready", {}, { origin: "https://other.example" });
  event("ready", { fileId: "two" });
  event("ready", { grantId: "two" });
  assert.equal(received.length, 0);
  await assert.rejects(editor.save());
  event("ready");
  const pending = editor.setMode("view");
  event("saved", { requestId: "old" });
  await assert.rejects(editor.close());
  assert.equal(emitted.length, 1);
  event("saved");
  await Promise.resolve();
  assert.equal(emitted.at(-1).type, "viewMode");
  event("viewModeChanged", { success: true, mode: "view" });
  await pending;
});

test("close keeps the iframe until the matching successful close", async () => {
  const { editor, event, removed } = fixture();
  event("ready");
  const first = editor.close();
  event("closed", { requestId: "stale" });
  event("error", { stage: "close", message: "retry" });
  await assert.rejects(first, /retry/);
  assert.equal(removed(), false);
  const second = editor.close();
  event("saved");
  assert.equal(removed(), false);
  event("closed");
  await second;
  assert.equal(removed(), true);
});
