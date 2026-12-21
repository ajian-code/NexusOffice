// Docs 10.0 appends an inverse operation to the shared log on collaborative
// undo, but omits it from the local author's undo stack. Track only consecutive inverses.
// Let Docs request its usual undo lock, invert and broadcast it itself.
function history(win) {
  const sdk = win.AscCommon;
  if (win.SSE) return [sdk?.Be?.Xta, "OF", "nPa", "jf", "uda", "dDi", "rVa"];
  if (win.PE) return [sdk?.Xc?.Hka, "bC", "Z_a", "Xd", "JL", "X5h", "kjb"];
  return [sdk?.Mc?.r8, "Eu", "F6a", "Wd", "Uaa", "nbi", "Pxa"];
}

export function collaborativeRedo({ win, api, main }) {
  const [log, changes, stack, start, size, invert, localUndo] = history(win);
  const undo = api.asc_Undo || api.Undo;
  if (!Array.isArray(log?.[changes]) || !Array.isArray(log[stack]) ||
      typeof log[invert] !== "function" || typeof undo !== "function" ||
      typeof win.AscCommon.History?.[localUndo] !== "function") return;
  const ranges = [];
  let before, redo, pending;
  function clear() {
    if (pending) {
      const index = pending.stack.indexOf(pending.entry);
      if (index >= 0) pending.stack.splice(index, 1);
      clearTimeout(pending.timer);
    }
    ranges.length = 0;
    before = redo = pending = null;
  }
  function valid() {
    return redo && main.appOptions.isEdit && !api.isCellEdited &&
      !win.AscCommon.History?.[localUndo]?.() && history(win)[0] === log &&
      redo.list === log[changes] && redo.end === redo.list.length &&
      redo.last === redo.list.at(-1);
  }
  api.asc_registerCallback("asc_onBeforeUndoRedoInCollaboration", () => {
    const own = log[stack], list = log[changes], last = own.at(-1);
    if (pending && last === pending.entry && valid()) {
      last[size] = ranges.at(-1).count;
    } else if (!valid()) ranges.length = 0;
    before = Number.isInteger(last?.[start]) && last[size] > 0 &&
      last[start] >= 0 && last[start] + last[size] <= list.length
      ? { list, index: list.length, last, own, count: own.length } : null;
    redo = null;
  });
  api.asc_registerCallback("asc_onUndoRedoInCollaboration", () => {
    const op = before, replay = pending?.entry === op?.last && !!pending;
    if (!op || op.own !== log[stack] || op.own.length !== op.count - 1 ||
        op.list !== log[changes] || op.list.length <= op.index || (pending && !replay)) return clear();
    clearTimeout(pending?.timer);
    pending = before = null;
    const end = op.list.length;
    if (replay) {
      op.own.push({ [start]: op.index, [size]: end - op.index });
      ranges.pop();
    } else ranges.push({ index: op.index, count: end - op.index });
    if (ranges.length) redo = { list: op.list, end, last: op.list.at(-1) };
  });
  api.asc_registerCallback("asc_onBeforeApplyChanges", () => { redo = before = null; ranges.length = 0; });
  api.asc_registerCallback("asc_onCoAuthoringDisconnect", clear);
  win.addEventListener("offline", clear);
  return () => {
    if (pending) return true;
    if (!valid() || api.isDocumentModified() || api.asc_isDocumentCanSave()) return false;
    // The placeholder must be inert if a peer writes while the lock is pending.
    const entry = { [start]: ranges.at(-1).index, [size]: 0 };
    pending = { entry, stack: log[stack], timer: setTimeout(clear, 4000) };
    pending.stack.push(entry);
    undo.call(api);
    return true;
  };
}
