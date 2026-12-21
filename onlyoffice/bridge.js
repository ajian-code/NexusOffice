import { protect } from "./recovery.js";
import { trackDraft } from "./draft.js";
import { collaborativeRedo } from "./history.js";
import { installLet, emptyCell, guardFormulaMenu, waitForRecovery } from "./spreadsheet.js";

// Runs in the WOPI wrapper, with the origin supplied by CheckFileInfo.
let origin, grantEdit, editor, objects, syncing = false, changed = false;

function post(MessageId, Values = {}) {
  window.parent.postMessage({ MessageId, Values }, origin);
}

function modified() {
  return !!editor.pendingText || editor.interrupted || editor.api.isDocumentModified() || editor.api.asc_isDocumentCanSave();
}

function reportChange() {
  const next = !!modified();
  if (!next && editor.retrySave && !editor.saving && editor.main.appOptions.isEdit && !syncing) {
    editor.retrySave = false;
    post("UI_Save");
  }
  if (changed === next) return;
  changed = next;
  post("Doc_ModifiedStatus", { Modified: next });
}

function trackInput(win) {
  let active = false, lastReport = 0;
  const report = () => {
    const presenting = !!win.document.getElementById("pe-preview")?.offsetWidth;
    post("Nexus_Activity", { Active: active, Presenting: presenting });
    active = false;
    lastReport = Date.now();
  };
  for (const type of ["keydown", "pointerdown", "wheel", "input"]) {
    win.addEventListener(type, (event) => {
      if (!event.isTrusted) return;
      active = true;
      if (Date.now() - lastReport >= 1000) report();
    }, { capture: true, passive: true });
  }
  const timer = setInterval(report, 10000);
  win.addEventListener("pagehide", () => clearInterval(timer), { once: true });
  if (!grantEdit) return;
  // Give committed edits a chance to reach the room before the socket closes.
  // Never finish an in-progress cell or treat this as a storage receipt.
  function leaving() {
    if (editor.win !== win || !editor.main.appOptions.isEdit || editor.saving || syncing ||
        editor.api.isCellEdited || editor.pendingText || editor.interrupted) return;
    if (modified()) editor.api.asc_Save(true);
  }
  win.addEventListener("beforeunload", leaving);
  win.addEventListener("visibilitychange", () => { if (win.document.hidden) leaving(); });

  // Use the same flush and persisted-file receipt for the native and host actions.
  const save = (event) => {
    if (!editor.main.appOptions.isEdit || event.defaultPrevented || !event.isTrusted) return;
    if (event.type === "keydown") {
      if (!event.isComposing && !event.altKey && (event.metaKey || event.ctrlKey) &&
          (event.key.toLowerCase() === "y" || (event.shiftKey && event.key.toLowerCase() === "z")) &&
          editor.api.asc_getCanRedo?.() === false && !editor.api.isCellEdited &&
          event.target?.id === "area_id") {
        if (!syncing && editor.redo?.()) {
          event.preventDefault();
          event.stopImmediatePropagation();
          return;
        }
        post("Nexus_RedoUnavailable");
      }
      if (win.SSE && event.key === "Delete" && event.target?.id === "area_id" &&
          !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && !event.isComposing &&
          emptyCell(editor.api, win.Asc.c_oAscSelectionType)) {
        event.preventDefault();
        event.stopImmediatePropagation();
        return;
      }
      if (win.SSE && event.key === "F9" && event.ctrlKey && event.altKey &&
          !event.shiftKey && !event.isComposing && event.target?.id === "area_id" &&
          typeof editor.api.asc_calculate === "function" && win.Asc.c_oAscCalculateType?.Workbook) {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (!event.repeat && !syncing && editor.api.asc_closeCellEditor(false) !== false)
          editor.api.asc_calculate(win.Asc.c_oAscCalculateType.Workbook);
        return;
      }
      if (event.isComposing || event.altKey || event.shiftKey ||
          !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "s") return;
    } else if (!event.target.closest?.("#id-toolbar-btn-save, #slot-btn-dt-save")) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!event.repeat) post("UI_Save");
  };
  win.addEventListener("keydown", save, true);
  win.addEventListener("click", save, true);
}

// Docs 10.0 can ignore input while a formatting shortcut is waiting for a lock.
// Let the native editor read its textarea once, after the matching lock succeeds.
function guardFormatInput(current) {
  const { win, main } = current;
  const [co, locked, reply] = win.DE
    ? [win.AscCommon?.Mc, "kma", "Kle"]
    : [win.AscCommon?.Xc, "pya", "Nee"];
  const finish = co?.[reply];
  if (typeof finish !== "function" || typeof co[locked] !== "function") return;
  let formatting = false;
  win.addEventListener("keydown", (event) => {
    if (!event.isTrusted || !main.appOptions.isEdit) return;
    if (current.pendingText && /^(Arrow.*|Home|End|Tab|Escape|Enter)$/.test(event.key))
      settle(false);
    if (!co[locked]())
      formatting = !event.isComposing && (event.metaKey || event.ctrlKey) &&
        !event.altKey && /^[biu]$/i.test(event.key);
  }, true);
  win.addEventListener("input", (event) => {
    if (!formatting || !event.isTrusted || event.isComposing || event.inputType !== "insertText" ||
        !event.data || event.target.id !== "area_id" || !main.appOptions.isEdit || !co[locked]()) return;
    event.stopImmediatePropagation();
    current.pendingText ??= { area: event.target, text: "" };
    current.pendingText.text += event.data;
    reportChange();
  }, true);
  function settle(granted) {
    formatting = false;
    const pending = current.pendingText;
    if (!pending || editor !== current) return;
    current.pendingText = null;
    const { area, text } = pending;
    if (granted && main.appOptions.isEdit && area === win.document.activeElement &&
        area.value.endsWith(text)) {
      area.dispatchEvent(new win.Event("input", { bubbles: true }));
      pending.accepted = true;
    } else {
      if (area.value.endsWith(text)) area.value = area.value.slice(0, -text.length);
      showPendingText(text);
    }
    reportChange();
  }
  current.cancelInput = () => settle(false);
  win.addEventListener("pointerdown", current.cancelInput, true);
  co[reply] = function (answer) {
    const result = finish.apply(this, arguments);
    if (!co[locked]()) settle(!!answer?.lock);
    return result;
  };
}

function showPendingText(text) {
  const dialog = document.createElement("dialog");
  const english = new URLSearchParams(location.search).get("lang")?.startsWith("en");
  dialog.textContent = english ? "Not applied. Copy this text before closing." : "以下文字尚未写入，请复制保留。";
  const value = document.createElement("textarea");
  value.readOnly = true;
  value.value = text;
  const button = document.createElement("button");
  button.textContent = english ? "Close" : "关闭";
  button.onclick = () => dialog.remove();
  dialog.append(document.createElement("br"), value, button);
  document.body.append(dialog);
  dialog.showModal();
  value.select();
}

function connect(mode) {
  const win = document.querySelector("iframe")?.contentWindow;
  const main = (win?.PE || win?.DE || win?.SSE)?.getController("Main");
  if (!main?.api) return;
  const api = main.api;
  // WOPI can announce Document_Loaded while the editor is still connecting.
  if (!main._isDocReady) {
    api.asc_registerCallback("asc_onDocumentContentReady", () => connect(mode));
    return;
  }
  if (win.SSE && waitForRecovery(win, main, post, () => connect(mode))) return;
  if (api !== editor?.api) {
    const previous = editor?.rejoining && editor.draft?.pending;
    editor = { win, api, main };
    if (grantEdit) editor.draft = trackDraft(editor, post, previous);
    if (grantEdit) editor.copies = protect(editor, post);
    if (grantEdit) editor.redo = collaborativeRedo(editor);
    trackInput(win);
    if (win.SSE) { installLet(win); guardFormulaMenu(win, api); }
    if (grantEdit && (win.DE || win.PE)) guardFormatInput(editor);
    const { Disconnect, Save } = win.Asc.c_oAscAsyncAction;
    api.asc_registerCallback("asc_onStartAction", (_, action) => {
      if (editor.api !== api) return;
      if (action === Save) editor.saving = true;
      if (action === Disconnect) {
        // A socket can reconnect while Docs still holds an unfinished native save.
        editor.disconnected = true;
        editor.cancelInput?.();
        editor.interrupted = grantEdit && editor.saving;
        if (editor.interrupted) reportChange();
        post("App_LoadingStatus", { Status: "Document_Disconnected" });
      }
    });
    api.asc_registerCallback("asc_onEndAction", (_, action) => {
      if (editor.api !== api) return;
      if (action === Save) {
        editor.saving = false;
        if (!editor.interrupted && editor.retrySave) reportChange();
        if (!editor.interrupted) return;
        editor.interrupted = false;
        reportChange();
        if (!main.appOptions.isEdit) return;
      } else if (action !== Disconnect) return;
      post("App_LoadingStatus", { Status: "Document_Loaded" });
    });
    if (grantEdit) {
      api.asc_registerCallback("asc_onDocumentModifiedChanged", reportChange);
      api.asc_registerCallback("asc_onDocumentCanSaveChanged", reportChange);
      api.asc_registerCallback("asc_onCoAuthoringDisconnect", () => post("Session_Closed"));
      api.asc_registerCallback("asc_onError", code => {
        if (editor.api === api && code === win.Asc.c_oAscError.ID.SessionToken &&
            (editor.draft?.pending || editor.copies?.pending) && !main.appOptions.isEdit) {
          editor.rejoining = true;
          post("Nexus_Rejoin", { automatic: !!editor.copies });
        }
      });
    }
    if (win.PE) {
      const send = (values) => post("Nexus_ObjectLink", values);
      import("./objects.js").then(async ({ linkSlides }) => {
        objects = await linkSlides(editor, send);
        send({ kind: "available" });
      }).catch(() => send({ kind: "unavailable" }));
    }
  }
  if (grantEdit && mode === "view" && main.appOptions.isEdit && !applyMode("view")) {
    post("Session_Closed");
    return;
  }
  const writable = grantEdit && main.appOptions.isEdit && !editor.interrupted;
  post("Nexus_EditorState", { Writable: writable, resumed: !!editor.disconnected });
  if (writable) editor.disconnected = false;
  if (grantEdit) reportChange();
}
function applyMode(mode) {
  const view = mode === "view";
  if (!editor || syncing || (!view && (!grantEdit || mode !== "edit"))) return false;
  const { api, main, win } = editor;
  if (grantEdit && modified()) return false;
  if (!grantEdit || main.appOptions.isEdit === !view) return main.appOptions.isEdit === !view;
  // Only remove our own disable action. A disconnect or file lock takes precedence.
  if (!view && (!main.stackDisableActions.get({ type: "host" }) ||
      main.stackDisableActions.get({ type: "disconnect" }))) return false;
  if (win.SSE) api.asc_setViewMode(view);
  else {
    // In Word and slides asc_setViewMode also locks coauthoring after switching back.
    const flag = win.Asc.c_oAscRestrictionType.View;
    const restricted = () => !!(api.pluginMethod_GetRestrictions() & flag);
    if (view && restricted()) return false;
    if (view) api.asc_addRestriction(flag);
    else api.asc_removeRestriction(flag);
    if (restricted() !== view) return false;
  }
  main.disableEditing(view, "host");
  if (!view && main.appOptions.isEdit) api.asc_enableKeyEvents(true);
  return main.appOptions.isEdit === !view;
}

async function flush({ id }) {
  if (!editor || !grantEdit || syncing || !editor.main.appOptions.isEdit) {
    post("Nexus_Flush", { id, success: false });
    return;
  }
  syncing = true;
  const owner = editor;
  let success = false;
  try {
    const { api, pendingText, win } = owner;
    const deadline = performance.now() + (win.SSE || win.PE ? 1000 : 8000);
    while (owner === editor && owner.pendingText && performance.now() < deadline)
      await new Promise((resolve) => setTimeout(resolve, 20));
    if (owner !== editor || (pendingText && !pendingText.accepted) || !owner.main.appOptions.isEdit) return;
    if (api.asc_closeCellEditor?.(false) === false) return;
    // Submit to the coauthoring server first. Only the WOPI write confirms persistence.
    if (!editor.saving && modified()) api.asc_Save(true);
    while (owner === editor && editor.main.appOptions.isEdit && (editor.saving || modified()) && performance.now() < deadline)
      await new Promise((resolve) => setTimeout(resolve, 50));
    if (owner !== editor) return;
    reportChange();
    success = !editor.saving && !changed && editor.main.appOptions.isEdit;
    // A disconnected peer may still hold the native save lock. Let Docs finish
    // its request, then resume persistence once, without taking over the lock.
    owner.retrySave = !success && !!(win.SSE || win.PE) && owner.main.appOptions.isEdit;
  } finally {
    syncing = false;
    if (success) {
      editor.draft?.flushed(id);
      editor.copies?.flushed(id);
    }
    post("Nexus_Flush", { id, success, waiting: !!owner.retrySave });
  }
}

window.addEventListener("message", async (event) => {
  if (event.source !== window.parent) return;
  origin = window.fileInfo?.PostMessageOrigin;
  grantEdit = window.fileInfo?.UserCanWrite === true && location.pathname.endsWith("/edit");
  if (!origin || event.origin !== origin) return;
  let message;
  try {
    message = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
  } catch {
    return;
  }
  const values = message?.Values || {};
  if (message?.MessageId === "Nexus_Focus" && grantEdit && editor?.main.appOptions.isEdit) editor.win.focus();
  if (message?.MessageId === "Nexus_Ready") connect(values.mode);
  if (message?.MessageId === "Nexus_ViewMode" && typeof values.requestId === "string") {
    const { requestId, mode } = values;
    let success = false;
    try {
      success = applyMode(mode);
    } finally {
      post("Nexus_ViewMode", { requestId, mode, success });
    }
  }
  if (message?.MessageId === "Nexus_Persisted" && typeof values.id === "string") {
    editor?.draft?.persisted(values.id);
    await editor?.copies?.persisted(values.id);
  }
  if (message?.MessageId === "Nexus_Copy" && grantEdit && window.fileInfo.DisableExport === false)
    await editor?.copies?.action(values);
  if (message?.MessageId === "Nexus_Rejoin" && grantEdit && editor?.rejoining &&
      !editor.main.appOptions.isEdit && !editor.restarted && typeof window.connectEditor === "function") {
    const current = editor;
    current.restarted = true;
    if (current.copies?.pending && !await current.copies.finish()) {
      current.restarted = false;
      post("Nexus_Copies", { error: "storage" });
      return;
    }
    if (editor !== current || current.main.appOptions.isEdit) return;
    window.docEditor.destroyEditor();
    window.connectEditor();
  }
  if (message?.MessageId === "Nexus_LocalCopy" && grantEdit &&
      window.fileInfo.DisableExport === false && editor &&
      (editor.interrupted || !editor.main.appOptions.isEdit)) {
    // Convert this tab's local model, never upload it over a peer's newer version.
    const { win, api } = editor;
    const type = win.SSE ? "XLSX" : win.PE ? "PPTX" : "DOCX";
    api.asc_DownloadAs(new win.Asc.asc_CDownloadOptions(win.Asc.c_oAscFileType[type]));
  }
  if (message?.MessageId === "Nexus_ObjectLink") objects?.(values);
  if (message?.MessageId === "Nexus_Flush") void flush(values);
});
