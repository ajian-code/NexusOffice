import { gcm } from "./gcm.js";

// Persist only the most recent local operation. Full snapshots use recovery.js.
export async function draftKey(secret) {
  const bytes = Uint8Array.from(atob(secret), c => c.charCodeAt(0));
  const key = await crypto.subtle.importKey("raw", bytes, "AES-GCM", false, ["encrypt", "decrypt"]);
  const id = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return { key, raw: bytes, scope: id.slice(0, 16).join("-") };
}

// A second tab can see an input still being edited by its author.
async function ownsDraft(win, prefix) {
  if (!win.navigator?.locks) return null;
  return new Promise(resolve => {
    win.navigator.locks.request(prefix, { ifAvailable: true }, lock => {
      resolve(!!lock);
      if (lock) return new Promise(release => win.addEventListener("pagehide", release, { once: true }));
    }).catch(() => resolve(null));
  });
}

async function storage(secret, offer, win) {
  const { key, raw, scope } = await draftKey(secret);
  const prefix = "office:input:" + scope + ":";
  const owner = await ownsDraft(win, prefix);
  const store = window.localStorage;
  const unique = Object.keys(store).filter(name => name.startsWith(prefix)).length === 1;
  for (const name of Object.keys(store).filter(s => s.startsWith("office:input:"))) {
    try {
      const { time, iv, data } = JSON.parse(store.getItem(name));
      if (time < Date.now() - 86400000) store.removeItem(name);
      else if (owner !== false && name.startsWith(prefix)) {
        const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: new Uint8Array(iv) },
          key, new Uint8Array(data));
        offer(JSON.parse(new window.TextDecoder().decode(plain)), name, owner && unique);
      }
    } catch { /* Browser storage may be unavailable or corrupt. */ }
  }
  // A renderer can die before the Web Crypto promise resolves. Write this
  // bounded journal entry in the input callback with the same AES-GCM format.
  return draft => {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const bytes = new window.TextEncoder().encode(JSON.stringify(draft));
    const data = gcm(raw, iv).encrypt(bytes);
    const name = prefix + draft.id;
    store.setItem(name, JSON.stringify({ time: Date.now(), iv: [...iv], data: [...data] }));
    return name;
  };
}

function cell(api, draft) {
  const sheet = api.asc_getActiveWorksheetIndex();
  if (sheet !== draft.sheet || api.asc_getWorksheetName(sheet) !== draft.name) return;
  const model = api.za.lc();
  if (!draft.range) return model.JN(draft.col, draft.row)?.Jha(true);
  const rows = [];
  for (let r = 0; r < draft.range.rows; r++) {
    const line = [];
    for (let c = 0; c < draft.range.cols; c++) {
      const value = model.JN(draft.col + c, draft.row + r)?.Jha(true);
      if (typeof value !== "string" || /[\t\r\n]/.test(value)) return;
      line.push(value);
    }
    rows.push(line.join("\t"));
  }
  return rows.join("\n");
}

// Only replay a plain rectangular paste into an originally empty range.
// Rich clipboard data and partial matches stay in the full recovery copy.
function pastes({ api, win }, record) {
  const paste = api.aCb;
  if (typeof paste !== "function" || !win.AscCommon?.Rr) return;
  let pending;
  function remember(text) {
    if (api.isCellEdited || typeof text !== "string" || text.length > 65536) return;
    const lines = text.replace(/\r\n/g, "\n").replace(/\n$/, "").split("\n");
    const cols = lines[0].split("\t").length;
    const total = lines.length * cols;
    if (total < 2 || total > 4096 || lines.some(row => row.split("\t").length !== cols)) return;
    const r = api.za.lc().model.Xd.yj();
    const address = win.document.getElementById("ce-cell-name")?.value;
    if (!r || !/^[A-Z]{1,3}[1-9]\d*$/.test(address) || r.ka !== r.sa || r.r1 !== r.r2) return;
    const sheet = api.asc_getActiveWorksheetIndex();
    const draft = { sheet, name: api.asc_getWorksheetName(sheet), address, row: r.r1, col: r.ka,
      range: { rows: lines.length, cols }, after: lines.join("\n") };
    draft.before = cell(api, draft);
    if (draft.before !== undefined && !/[^\t\n]/.test(draft.before)) pending = draft;
  }
  api.aCb = function (format, text, ...args) {
    pending = null;
    if (format === win.AscCommon.Rr.Text) {
      try { remember(text); } catch { /* Native paste must continue. */ }
    }
    return paste.call(this, format, text, ...args);
  };
  api.asc_registerCallback("asc_onDocumentModifiedChanged", () => {
    if (!pending || !api.isDocumentModified()) return;
    const draft = pending;
    pending = null;
    // Docs signals the first accepted cell before it fills the remaining rows.
    const first = draft.after.split(/[\t\n]/, 1)[0];
    const started = first && api.za.lc().JN(draft.col, draft.row)?.Jha(true) === first;
    if (started) record(draft);
    Promise.resolve().then(() => {
      if (win.closed) return;
      const complete = cell(api, draft) === draft.after;
      if (!started && complete) record(draft);
      if (started && !complete) record({ ...draft, typing: true });
    });
  });
}

function cells({ api, win }, record, clear) {
  let target, typing;
  // Preserve the native cell buffer even when the tab closes before Enter.
  const remember = () => {
    if (!target || !api.isCellEdited) return;
    const after = api.za.Ah?.UO?.();
    if (typeof after === "string" && after && after !== target.before && after !== typing) {
      typing = after;
      record({ ...target, after, typing: true });
    }
  };
  api.asc_registerCallback("asc_onEditorSelectionChanged", remember);
  api.asc_registerCallback("asc_onDocumentModifiedChanged", () => {
    if (target && typing && cell(api, target) === typing) {
      record({ ...target, after: typing });
      target = null;
    }
  });
  win.addEventListener("input", remember);
  api.asc_registerCallback("asc_onEditCell", (state) => {
    if (state === 1) {
      const range = api.za?.lc?.()?.model?.Xd?.yj?.();
      const address = win.document.getElementById("ce-cell-name")?.value;
      const sheet = api.asc_getActiveWorksheetIndex();
      target = typing = null;
      if (!range || range.ka !== range.sa || range.r1 !== range.r2 ||
          !/^[A-Z]{1,3}[1-9]\d*$/.test(address) || !api.asc_getWorksheetName) return;
      target = { address, sheet, name: api.asc_getWorksheetName(sheet), col: range.ka, row: range.r1 };
      target.before = cell(api, target);
    } else if (state === 0 && target) {
      const after = cell(api, target);
      if (typing && after === target.before) clear();
      else if (after !== target.before) record({ ...target, after });
      target = null;
    }
  });
}

function paragraph(shape) {
  const lines = shape?.yc?.content?.aa;
  if (lines?.length === 1) return lines[0].asc_getText?.()?.replace(/\r?\n$/, "");
}

function shapeAt(api, draft) {
  if (api.getCurrentPage() !== draft.page) return;
  const items = api.va?.Pa?.Lk?.()?.Ac?.laj?.().filter(s => s.name === draft.name);
  if (items?.length === 1) return items[0].object;
}

function position(shape) {
  if (!shape || shape.group) return;
  const box = [shape.x, shape.y, shape.Ya, shape.$a];
  if (box.every(Number.isFinite)) return box.map(v => v.toFixed(4)).join(", ");
}

// Replay a single native nudge only on a uniquely named object at its old position.
function moves({ api, win }, record) {
  let pending;
  win.addEventListener("keydown", e => {
    pending = null;
    if (!e.isTrusted || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey ||
        !["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const selected = api.va.Pa.Lk().Ac.laj().filter(item => item.object.selected);
    if (selected.length !== 1 || !selected[0].name) return;
    const { object, name } = selected[0], before = position(object);
    if (before) pending = { page: api.getCurrentPage(), name, before, move: e.key, code: e.keyCode };
  }, true);
  api.asc_registerCallback("asc_onDocumentModifiedChanged", () => {
    if (!pending || !api.isDocumentModified()) return;
    const draft = pending;
    pending = null;
    const after = position(shapeAt(api, draft));
    if (after && after !== draft.before) record({ ...draft, after });
  });
}

function slides({ api, win }, record) {
  let pending;
  api.asc_registerCallback("asc_onDocumentModifiedChanged", () => {
    if (!pending || paragraph(pending.object) !== pending.after) return;
    const { name, page, before, after } = pending;
    pending = null;
    record({ name, page, before, after });
  });
  win.addEventListener("input", event => {
    if (!event.isTrusted || event.target.id !== "area_id" || !event.data || event.isComposing) return;
    const selected = api.va?.Pa?.Lk?.()?.Ac?.laj?.().filter(s => s.object.selected);
    if (selected?.length !== 1 || !selected[0].name) return;
    const { object, name } = selected[0], before = paragraph(object);
    if (typeof before !== "string") return;
    const page = api.getCurrentPage();
    pending = { object, name, page, before, after: before + event.data };
  }, true);
}

// Match the original target and its value again after selection. Use the
// native paste action so protected ranges, object locks and history apply.
function apply({ api, win }, draft) {
  if (draft.address) {
    if (api.isCellEdited || !api.aCb || !win.AscCommon.Rr) return;
    api.asc_findCell(draft.address);
    const r = api.za.lc().model.Xd.yj();
    if (r.ka !== draft.col || r.r1 !== draft.row || r.ka !== r.sa || r.r1 !== r.r2 ||
        api.asc_getCellInfo().asc_getMerge() !== -1 || cell(api, draft) !== draft.before) return;
    api.aCb(win.AscCommon.Rr.Text, draft.after);
    return;
  }
  const shape = shapeAt(api, draft), slide = api.va.Pa.Lk();
  const area = win.document.getElementById("area_id");
  if (!area || !api.Dnb || !win.AscCommon.kq || !shape?.select || shape.group ||
      slide.Rh?.Ke?.length !== 0 || (draft.move ? position(shape) : paragraph(shape)) !== draft.before) return;
  shape.select(slide.Rh, draft.page);
  api.asc_enableKeyEvents(true);
  area.focus();
  const keys = draft.move ? [[draft.move, draft.code]] : [["Enter", 13], ["End", 35]];
  for (const [key, code] of keys) {
    for (const type of ["keydown", "keyup"])
      area.dispatchEvent(new win.KeyboardEvent(type, { key, keyCode: code, which: code,
        bubbles: true, cancelable: true }));
  }
  if (!draft.move && shape.selected && !api.asc_GetSelectedText() && paragraph(shape) === draft.before)
    api.Dnb(win.AscCommon.kq.Text, draft.after.slice(draft.before.length));
}

function review(editor, draft, discard, restore, automatic) {
  const { api, main } = editor;
  const read = () => draft.address ? cell(api, draft) :
    draft.move ? position(shapeAt(api, draft)) : paragraph(shapeAt(api, draft));
  if (read() === draft.after) return automatic ? restore() : discard();
  const dialog = document.createElement("dialog");
  const en = new URLSearchParams(location.search).get("lang")?.startsWith("en");
  const locationName = draft.address ? draft.name + " · " + draft.address : (draft.page + 1) + " · " + draft.name;
  const label = draft.range ? locationName + " (" + draft.range.rows + " × " + draft.range.cols + ")" : locationName;
  const title = document.createElement("strong"), hint = document.createElement("p");
  const value = document.createElement("textarea");
  const cancel = document.createElement("button"), accept = document.createElement("button");
  dialog.style.cssText = "border:1px solid #ccd3db;border-radius:12px;padding:24px;max-width:85vw";
  title.textContent = (en ? "Recover input · " : "恢复未确认的输入 · ") + label;
  value.readOnly = true;
  value.value = window.fileInfo.DisableExport && !draft.address && !draft.move
    ? draft.after.slice(draft.before.length) : draft.after;
  value.style.cssText = "display:block;width:100%;min-height:64px;margin:12px 0";
  cancel.textContent = en ? "Discard draft" : "放弃草稿";
  accept.textContent = en ? "Restore and save" : "恢复并保存";
  accept.style.cssText = "margin-left:16px;background:#175acd;color:white;border:0;border-radius:6px;padding:8px";
  function check() {
    accept.disabled = !main.appOptions.isEdit || read() !== draft.before;
    hint.textContent = accept.disabled
      ? (en ? "Target changed or unavailable. Copy the text to reconcile." : "原位置已变化或无法定位，请复制后手动核对。")
      : (en ? "Original value matches. Confirm the target before restoring." : "原位置内容一致，请核对后恢复。");
    return !accept.disabled;
  }
  cancel.onclick = () => { discard(); dialog.remove(); };
  accept.onclick = async () => {
    if (!check()) return;
    accept.disabled = cancel.disabled = true;
    try { apply(editor, draft); } catch { /* Keep the draft for manual recovery. */ }
    for (let i = 0; i < 40 && read() !== draft.after; i++)
      await new Promise(resolve => setTimeout(resolve, 50));
    if (read() === draft.after) {
      dialog.remove();
      restore();
    } else {
      cancel.disabled = false;
      hint.textContent = en ? "Could not verify. Copy the text." : "未确认恢复，请复制保留并核对。";
    }
  };
  check();
  dialog.append(title, hint, value, cancel, accept);
  document.body.append(dialog);
  if (automatic && !api.isCellEdited && !api.isDocumentModified() && check()) {
    void accept.onclick().then(() => {
      if (dialog.isConnected && !editor.win.closed) dialog.showModal();
    });
  } else {
    dialog.showModal();
    value.focus();
  }
}

export function trackDraft(editor, post, previous) {
  const { api, win } = editor;
  if (!win.SSE && !win.PE) return;
  let current, lastFlush, stored, reviewing, write;
  function clear() {
    if (stored) {
      try { window.localStorage.removeItem(stored); } catch { /* Storage disabled. */ }
    }
    current = stored = lastFlush = null;
    reviewing = false;
  }
  function offer(draft, name, automatic) {
    if (!win.document || win.closed || current || (previous && draft.id !== previous.id)) return;
    current = previous || draft;
    stored = name;
    reviewing = true;
    review(editor, current, clear, () => {
      reviewing = false;
      post("UI_Save");
    }, automatic && current.committed);
  }
  const secret = window.fileInfo?.DisableExport === false && window.fileInfo.NexusDraftKey;
  const ready = secret && crypto.subtle ? storage(secret, offer, win).catch(() => null) : null;
  function persist() {
    if (!write || !current || reviewing) return;
    try { stored = write(current); } catch { post?.("Nexus_Copies", { error: "storage" }); }
  }
  Promise.resolve(ready).then(save => {
    write = save;
    if (!current && previous) offer(previous, null, !!secret);
    else if (!stored) persist();
  });
  function record(draft) {
    if (reviewing) return;
    if (!draft.range && (typeof draft.before !== "string" || typeof draft.after !== "string" ||
        !draft.after || draft.after.length > 8192 || draft.before.length > 8192 ||
        /[\t\r\n]/.test(draft.after))) return;
    if (!draft.move && !draft.range && current && current.name === draft.name && current.address === draft.address &&
        current.page === draft.page && current.after === draft.before) draft.before = current.before;
    draft.committed = !draft.typing;
    draft.id = current?.id ?? crypto.getRandomValues(new Uint32Array(4)).join("-");
    current = draft;
    persist();
  }
  if (win.SSE) { cells(editor, record, clear); pastes(editor, record); }
  else { slides(editor, record); moves(editor, record); }
  api.asc_registerCallback("asc_onUndoRedoInCollaboration", clear);
  api.asc_registerCallback("asc_onUndoRedo", clear);
  return {
    get pending() { return current; },
    flushed(id) { if (!reviewing) lastFlush = { id, draft: current }; },
    persisted(id) { if (lastFlush?.id === id && lastFlush?.draft === current) clear(); },
  };
}
