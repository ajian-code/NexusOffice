// Docs 10.0 parses Excel LET but treats it as an unknown function. Use its own
// evaluator for arithmetic, references and functions. Never replace a saved formula
// with the temporary evaluation stack (the engine can save during a calculation).
export function installLet(win) {
  const parser = win.AscCommonExcel?.EF?.prototype;
  const calculate = parser?.Uh;
  if (![calculate, parser?.Xnb, parser?.nJ].every(fn => typeof fn === "function")) return;
  parser.Uh = function (...args) {
    if (this.ljb !== "LET" || !Array.isArray(this.ff)) return calculate.apply(this, args);
    const frame = letFrame(this);
    if (!frame) return calculate.apply(this, args);
    return calculate.apply(frame, args);
  };
}

// Locate each LET's declarations and scope in the native postfix stream.
// A name becomes visible only after its value, even when it shadows an outer name.
const localName = value => value.replace(/^_xlpm\./i, "").toUpperCase();

function letFrame(formula) {
  const source = formula.ff, starts = [], declarations = new Set(), calls = new Map();
  const bindings = new Map(), locals = new Set();
  for (const [i, t] of source.entries()) {
    if (t?.type === 10 && typeof t.value !== "string") return;
    if (typeof t === "number" || t.type === 16 || t.type === 17) continue;
    if (t.type !== 8 && t.type !== 9) {
      starts.push(i);
      continue;
    }
    const count = source[i - 1], size = typeof count === "number" ? Math.abs(count) : t.b3;
    if (!Number.isInteger(size) || size < 1 || size > starts.length) return;
    if (t.name === "LET") {
      if (count !== size || size < 3 || size > 253 || size % 2 === 0) return;
      const args = starts.slice(-size), seen = new Set();
      for (let j = 0; j < size - 1; j += 2) {
        const name = source[args[j]];
        if (name.type !== 10 || !/^(?:_xlpm\.)?[\p{L}_][\p{L}\d_.]*$/iu.test(name.value)) return;
        const key = localName(name.value);
        if (seen.has(key) || source.slice(args[j] + 1, args[j + 1]).some(v => v.type !== 16)) return;
        seen.add(key);
        declarations.add(args[j]);
        locals.add(name);
        let start = args[j + 2];
        while (source[start - 1]?.type === 16) start--;
        bindings.set(start, { key, end: i });
      }
      calls.set(i, seen.size + 1);
    }
    starts.length -= size - 1;
  }
  if (starts.length !== 1 || !calls.size) return;
  const tokens = [], active = [];
  const operator = (size, Ec) => ({ type: 9, b3: size, Jd: size, Ec, Tg: -1 });
  for (const [i, t] of source.entries()) {
    const bound = bindings.get(i);
    if (bound) {
      active.push(bound);
      tokens.push(operator(1, ([v]) => { bound.value = v; return v; }));
    }
    if (declarations.has(i) || calls.has(i + 1)) continue;
    if (calls.has(i)) {
      tokens.push(operator(calls.get(i), args => args[args.length - 1]));
      continue;
    }
    const ref = t.type === 10 && active.slice().reverse().find(b => i < b.end && b.key === localName(t.value));
    if (ref) locals.add(t);
    tokens.push(ref ? Object.assign(Object.create(t), { Ec: () => ref.value }) : t);
  }
  if ([...calls.keys()].some(i => !source[i].pk) && /\bLET\(/i.test(formula.Wj)) {
    for (const t of locals) if (!/^_xlpm\./i.test(t.value)) t.value = "_xlpm." + t.value;
    for (const i of calls.keys()) source[i].pk = true;
    formula.Wj = formula.nJ(true);
  }
  const frame = Object.create(formula);
  frame.ff = tokens;
  frame.Xnb = () => { formula.value = frame.value; formula.Xnb(); };
  return frame;
}

// Avoid creating an empty history point. Check the model, not the rendered
// text: a formula may display an empty string and must still be deletable.
export function emptyCell(api, types) {
  if (api.isCellEdited !== false || !types) return false;
  const view = api.za?.lc?.(), selection = view?.model?.Xd;
  const range = selection?.yj?.();
  if (!range || !selection.UAa?.() || !Number.isInteger(range.ka) ||
      range.ka !== range.sa || range.r1 !== range.r2 || view.n8) return false;
  const info = api.asc_getCellInfo?.();
  return info?.asc_getSelectionType() === types.RangeCells && info.asc_getMerge() === -1 &&
    !info.asc_getHyperlink() && view.JN?.(range.ka, range.r1)?.nX?.() === true;
}

// FileNotAssembled can precede the SDK's ready callback. Use Docs' localized
// message, leaving the original dialog and every recovery option intact.
const waiting = new WeakSet();
export function waitForRecovery(win, main, post, resume) {
  const heading = main.errorFileNotAssembled?.split("<br>")[0];
  if (!heading) return false;
  const dialog = Array.from(win.document.querySelectorAll(".asc-window.modal.alert"))
    .find(node => node.textContent.includes(heading) && node.getClientRects().length);
  if (!dialog) return false;
  if (waiting.has(dialog)) return true;
  waiting.add(dialog);
  post("App_LoadingStatus", { Status: "Recovery_Warning" });
  // Enter at the end of a typed value must not dismiss the alert and put
  // subsequent characters in the workbook's last selected cell.
  const guard = event => {
    if (event.key === "Tab" || dialog.contains(event.target)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  win.addEventListener("keydown", guard, true);
  const observer = new win.MutationObserver(() => {
    if (dialog.isConnected && dialog.getClientRects().length) return;
    observer.disconnect();
    win.removeEventListener("keydown", guard, true);
    waiting.delete(dialog);
    resume();
  });
  observer.observe(dialog.parentNode, { childList: true });
  observer.observe(dialog, { attributes: true, attributeFilter: ["style", "class"] });
  return true;
}

// Docs defers hiding its formula menu to the next task. After B → B2 the
// SDK already has no matches, but Enter can still select BASE from the old menu.
export function guardFormulaMenu(win, api) {
  let noMatches = false;
  api.asc_registerCallback("asc_onFormulaCompleteMenu", items => { noMatches = !items; });
  win.addEventListener("keydown", event => {
    if (!noMatches || !api.isCellEdited || event.isComposing ||
        !["Enter", "Tab"].includes(event.key) ||
        !["area_id", "ce-cell-content"].includes(event.target?.id)) return;
    const menu = win.document.getElementById("menu-formula-selection");
    if (!menu?.classList.contains("open")) return;
    const holder = win.SSE.getController("DocumentHolder");
    if (!holder?.argConstList?.length) holder?.documentHolder?.funcMenu?.hide?.();
  }, true);
}
