import assert from "node:assert/strict";
import test from "node:test";
import { trackDraft } from "../onlyoffice/draft.js";
import { collaborativeRedo } from "../onlyoffice/history.js";

function sheet() {
  const log = { OF: [{}], nPa: [{ jf: 0, uda: 1 }], dDi() {} };
  const callbacks = {};
  let next = "";
  const api = {
    asc_registerCallback(name, fn) { callbacks[name] = fn; },
    isDocumentModified: () => false,
    asc_isDocumentCanSave: () => false,
    asc_getActiveWorksheetIndex: () => 0,
    asc_getWorksheetName: () => "工作表",
    za: { lc: () => ({
      JN: () => ({ Jha: () => next }),
      model: { Xd: { yj: () => ({ ka: 0, sa: 0, r1: 0, r2: 0 }) } },
    }) },
    asc_Undo() {},
  };
  const win = {
    SSE: {}, AscCommon: { Be: { Xta: log }, History: { rVa: () => false } }, addEventListener() {},
    document: { getElementById: () => ({ value: "A1" }) },
  };
  function invert() {
    callbacks.asc_onBeforeUndoRedoInCollaboration();
    if (log.nPa.pop().uda) log.OF.push({});
    callbacks.asc_onUndoRedoInCollaboration();
  }
  function enter(value) {
    callbacks.asc_onEditCell(1);
    next = value;
    callbacks.asc_onEditCell(0);
  }
  return { win, api, callbacks, log, enter, invert, main: { appOptions: { isEdit: true } } };
}

test("shared redo restores undo ownership only for the new inverse range", () => {
  const editor = sheet();
  const redo = collaborativeRedo(editor);
  editor.invert();
  assert.equal(redo(), true);
  editor.invert();
  assert.deepEqual(editor.log.nPa, [{ jf: 2, uda: 1 }]);
  assert.equal(redo(), false);
});

test("two consecutive collaborative undos replay only their own ranges", () => {
  const editor = sheet();
  const redo = collaborativeRedo(editor);
  editor.log.OF.push({});
  editor.log.nPa.push({ jf: 1, uda: 1 });
  editor.invert();
  editor.invert();
  for (const index of [3, 2]) {
    assert.equal(redo(), true);
    assert.equal(editor.log.nPa.at(-1).jf, index);
    editor.invert();
  }
  assert.deepEqual(editor.log.nPa, [{ jf: 4, uda: 1 }, { jf: 5, uda: 1 }]);
  assert.equal(redo(), false);
});

test("a peer change before or during the undo lock invalidates redo", () => {
  for (const pending of [true, false]) {
    const editor = sheet();
    const redo = collaborativeRedo(editor);
    editor.invert();
    if (pending) assert.equal(redo(), true);
    editor.callbacks.asc_onBeforeApplyChanges();
    editor.log.OF.push({});
    if (pending) editor.invert();
    assert.equal(redo(), false);
    assert.equal(editor.log.OF.length, 3);
    assert.deepEqual(editor.log.nPa, []);
  }
});

test("a save receipt cannot clear a newer draft or another request", t => {
  const previous = globalThis.window;
  globalThis.window = { fileInfo: { DisableExport: true } };
  t.after(() => { globalThis.window = previous; });
  const editor = sheet();
  const draft = trackDraft(editor);
  editor.enter("first");
  draft.flushed("old");
  editor.enter("second");
  draft.persisted("old");
  assert.equal(draft.pending.after, "second");
  draft.flushed("new");
  draft.persisted("other");
  assert.equal(draft.pending.after, "second");
  draft.persisted("new");
  assert.equal(draft.pending, null);
  editor.enter("third");
  editor.callbacks.asc_onUndoRedoInCollaboration();
  assert.equal(draft.pending, null);
});
