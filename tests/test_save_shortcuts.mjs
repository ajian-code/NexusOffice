import assert from "node:assert/strict";
import test from "node:test";
import { bindSave } from "../static/workspace/bindings.js";

function fixture(t) {
  const previous = { document: globalThis.document, window: globalThis.window };
  t.after(() => {
    for (const [name, value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[name];
      else globalThis[name] = value;
    }
  });
  const events = [];
  const button = { disabled: false, hidden: false, click() { this.onclick(); } };
  const editor = {};
  const ui = { modal: false };
  let keydown;
  globalThis.document = {
    getElementById: (id) => id === "editor" ? editor : button,
    querySelector: () => ui.modal,
  };
  globalThis.window = { addEventListener: (_, handler) => { keydown = handler; } };
  const ctx = {
    state: { current: { id: "test" }, loaded: true },
    saving: { saveFile: async () => { events.push("save"); } },
    transport: { post: (command) => events.push(command) },
    view: { notice: (message) => events.push(message) },
  };
  bindSave(ctx);
  const press = (overrides = {}) => {
    let prevented = false;
    keydown({
      key: "s", metaKey: true, target: { closest: () => false },
      preventDefault() { prevented = true; }, ...overrides,
    });
    return prevented;
  };
  return { ctx, button, editor, ui, events, press };
}

test("clicking save preserves the focused editor and its selection", (t) => {
  const h = fixture(t);
  document.activeElement = h.editor;
  const prevented = [];
  for (const button of [0, 1, 2])
    h.button.onmousedown({ button, preventDefault: () => prevented.push(button) });
  assert.deepEqual(prevented, [0]);
  h.button.click();
  assert.deepEqual(h.events, ["save"]);
});

test("host save hands input back immediately without waiting for network", async (t) => {
  const h = fixture(t);
  let reject;
  h.ctx.saving.saveFile = () => new Promise((_, fail) => { reject = fail; });
  h.button.click();
  assert.deepEqual(h.events, ["Nexus_Focus"]);
  reject(new Error("save rejected"));
  await Promise.resolve();
  assert.deepEqual(h.events, ["Nexus_Focus", "save rejected"]);
});

for (const modifiers of [{ metaKey: true }, { metaKey: false, ctrlKey: true }]) {
  test(`host save shortcut ${JSON.stringify(modifiers)} uses the existing save path`, (t) => {
    const h = fixture(t);
    assert.equal(h.press(modifiers), true);
    assert.deepEqual(h.events, ["Nexus_Focus", "save"]);
  });
}

test("read-only, pending and repeated save keys do not start another save", (t) => {
  const h = fixture(t);
  h.button.disabled = true;
  assert.equal(h.press(), true);
  h.button.disabled = false;
  h.button.hidden = true;
  assert.equal(h.press(), true);
  h.button.hidden = false;
  assert.equal(h.press({ repeat: true }), true);
  assert.deepEqual(h.events, []);
});

test("typing, dialogs, composition and unrelated keys retain their native behavior", (t) => {
  const h = fixture(t);
  for (const event of [
    { key: "Delete" }, { key: "Backspace" }, { key: "z" },
    { shiftKey: true }, { altKey: true }, { isComposing: true },
    { defaultPrevented: true }, { metaKey: false },
    { target: { closest: () => true } },
  ]) assert.equal(h.press(event), false);
  h.ui.modal = true;
  assert.equal(h.press(), false);
  h.ui.modal = false;
  h.ctx.state.current = null;
  assert.equal(h.press(), false);
  assert.deepEqual(h.events, []);
});
