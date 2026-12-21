import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import { readFileSync } from "node:fs";

const script = readFileSync(new URL("../onlyoffice/bridge.js", import.meta.url), "utf8")
    .replace(/^import .*\.js";/gm, "")
    .concat("\nfunction installLet() {} function collaborativeRedo() {} function trackDraft() {} function protect() {}");

function fixture() {
  const handlers = {}, inputs = [], copies = [];
  let locked = false;
  const co = {
    kma: () => locked,
    Kle() { locked = false; },
  };
  const area = {
    id: "area_id", value: "prior",
    dispatchEvent() { inputs.push(this.value); },
  };
  const win = {
    DE: {}, AscCommon: { Mc: co }, document: { activeElement: area },
    addEventListener(name, listener) { handlers[name] = listener; },
    Event: class {},
  };
  const current = { win, main: { appOptions: { isEdit: true } } };
  vm.runInNewContext(script + `
    editor = current;
    reportChange = () => {};
    showPendingText = (text) => copies.push(text);
    guardFormatInput(current);`, { current, copies, window: { addEventListener() {} } });
  handlers.keydown({ key: "b", isTrusted: true, ctrlKey: true });
  locked = true;
  function type(data, extra = {}) {
    area.value += data;
    let held = false;
    handlers.input({
      target: area, data, isTrusted: true, inputType: "insertText",
      stopImmediatePropagation() { held = true; }, ...extra,
    });
    return held;
  }
  return { co, area, inputs, copies, type, current };
}

test("typed text is consumed once after a formatting lock is granted", () => {
  const { co, inputs, type } = fixture();
  assert.ok(type("O"));
  assert.ok(type("K"));
  assert.deepEqual(inputs, []);
  co.Kle({ lock: true });
  co.Kle({ lock: true });
  assert.deepEqual(inputs, ["priorOK"]);
});

test("a refused or interrupted lock does not insert pending text at another cursor", () => {
  for (const denied of [true, false]) {
    const { co, copies, inputs, type, current, area } = fixture();
    type("保留");
    if (!denied) current.cancelInput();
    co.Kle(denied ? { error: true } : { lock: true });
    assert.deepEqual(copies, ["保留"]);
    assert.deepEqual(inputs, []);
    assert.equal(area.value, "prior");
  }
});

test("leave IME, paste and synthetic input with the native editor", () => {
  for (const extra of [{ isComposing: true }, { inputType: "insertFromPaste" }, { isTrusted: false }])
    assert.equal(fixture().type("字", extra), false);
});
