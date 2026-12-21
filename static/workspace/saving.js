import { randomId } from "../ui.js";

async function saveFile(ctx, requestId) {
  const session = ctx.state.auth;
  // A host request must commit the active edit even if an earlier save is pending.
  while (requestId && ctx.state.pendingSave) await ctx.state.pendingSave.promise;
  if (session !== ctx.state.auth || ctx.state.viewModeRequest)
    throw saveError(ctx, "SAVE_UNCONFIRMED");
  if (ctx.state.pendingSave) return ctx.state.pendingSave.promise;
  if (!ctx.state.loaded || ctx.state.mode !== "edit") return;
  if (ctx.state.editorWritable === false || ctx.state.viewMode === "view")
    throw new Error(
      ctx.label(
        "Editing is unavailable. Reopen the document.",
        "编辑暂不可用，请重新打开文稿。",
      ),
    );
  ctx.view.notice();
  const promise = new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      ctx.state.pendingSave = null;
      ctx.state.unconfirmed = true;
      ctx.view.controls();
      ctx.transport.notifyParent("error", {
        stage: "save",
        code: "SAVE_UNCONFIRMED",
        message: "保存未确认，请重试；修改尚未保存。",
      });
      reject(new Error("保存未确认，请重试；修改尚未保存。"));
    }, 60000);
    ctx.state.pendingSave = {
      resolve,
      reject,
      timer,
      requestId,
      modification: ctx.state.modification,
    };
  });
  ctx.state.pendingSave.promise = promise;
  ctx.view.controls();
  ctx.transport.notifyParent("saving");
  const waiting = ctx.state.pendingSave;
  if (ctx.state.editorOrigin) {
    waiting.flushId = randomId();
    ctx.transport.post("Nexus_Flush", { id: waiting.flushId });
  } else void requestSave(ctx, waiting);
  return promise;
}

function flushed(ctx, { id, success, waiting: delayed }) {
  const waiting = ctx.state.pendingSave;
  if (!waiting?.flushId || waiting.flushId !== id) return;
  waiting.receipt = id;
  waiting.flushId = null;
  if (delayed && !success) rejectSave(ctx, waiting, Object.assign(new Error(ctx.label(
    "Waiting for collaborators. Keep this tab open. Saving resumes after sync.",
    "正在等待协同同步，请保留页面。同步完成后将自动保存。")), { code: "SAVE_UNCONFIRMED" }));
  else if (success !== true) rejectSave(ctx, waiting, saveError(ctx, "SAVE_UNCONFIRMED"));
  else void requestSave(ctx, waiting);
}

async function requestSave(ctx, waiting) {
  try {
    // The save endpoint revalidates the grant. Always read fresh state after the write.
    const data = ctx.state.context ?? await ctx.transport.api("/embed/context");
    if (ctx.state.pendingSave !== waiting) return;
    waiting.errorAt = data.saveError?.at || 0;
    // An edit may still be travelling from the iframe to the coauthoring service.
    // Query again after a quiet interval before treating "no changes" as final.
    const started = performance.now();
    let result = await ctx.transport.api("/embed/save", { method: "POST" });
    if (ctx.state.pendingSave !== waiting) return;
    if (result.unchanged) {
      const remaining = 900 - (performance.now() - started);
      if (remaining > 0) await new Promise((resolve) => setTimeout(resolve, remaining));
      if (ctx.state.pendingSave !== waiting) return;
      result = await ctx.transport.api("/embed/save", { method: "POST" });
    }
    while (ctx.state.pendingSave === waiting) {
      const updated = await readSaveContext(ctx, waiting);
      if (ctx.state.pendingSave !== waiting) return;
      const persisted = updated.file.savedAt > result.previousSave;
      const hasReceipts = "recentSaveIds" in updated || "saveRequestId" in updated;
      const receipt = result.receipt || (!result.unchanged && hasReceipts && waiting.receipt);
      if (persisted && receipt && updated.saveRequestId !== receipt &&
          !updated.recentSaveIds?.includes(receipt))
        throw saveError(ctx, "SAVE_UNCONFIRMED");
      if (!updated.fileBusy && (persisted || result.unchanged)) {
        if (updated.saveError) throw saveError(ctx, updated.saveError.code);
        if (!persisted && updated.file.savedAt <= (ctx.state.changedAfter ?? ctx.state.current.savedAt) &&
            (ctx.state.dirty || ctx.state.unconfirmed))
          throw saveError(ctx, "SAVE_UNCONFIRMED");
        completeSave(ctx, waiting, updated);
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 160));
    }
  } catch (error) {
    rejectSave(ctx, waiting, error);
  }
}

function completeSave(ctx, waiting, data) {
  clearTimeout(waiting.timer);
  ctx.state.current = data.file;
  ctx.state.context = data;
  if (ctx.state.modification === waiting.modification) {
    ctx.state.dirty = false;
    ctx.state.unconfirmed = false;
    ctx.state.changedAfter = null;
    ctx.state.confirmedVersion = ctx.state.current.version;
    if (ctx.state.editorOrigin) ctx.transport.post("Nexus_Persisted", { id: waiting.receipt });
  }
  ctx.state.pendingSave = null;
  ctx.view.controls();
  if (!ctx.state.dirty && !ctx.state.unconfirmed) {
    ctx.transport.notifyParent("modified", { modified: false });
  }
  ctx.transport.notifyParent("saved", {
    version: ctx.state.current.version,
    savedAt: ctx.state.current.savedAt,
    requestId: waiting.requestId,
  });
  waiting.resolve();
  if (!ctx.state.embedded)
    void ctx.library
      .refreshFiles()
      .catch((error) => ctx.view.notice(error.message));
}

async function readSaveContext(ctx, waiting) {
  const data = await ctx.transport.api("/embed/context");
  if (data.saveError && data.saveError.at > (waiting.errorAt || 0)) {
    if (ctx.state.pendingSave === waiting)
      ctx.state.lastSaveErrorAt = Math.max(ctx.state.lastSaveErrorAt || 0, data.saveError.at);
    throw saveError(ctx, data.saveError.code);
  }
  return data;
}

function rejectSave(ctx, waiting, error) {
  if (ctx.state.pendingSave !== waiting) return;
  clearTimeout(waiting.timer);
  ctx.state.pendingSave = null;
  ctx.state.unconfirmed = true;
  ctx.view.controls();
  ctx.transport.notifyParent("error", {
    stage: "save",
    code: error.code || "SAVE_UNCONFIRMED",
    message: error.message,
  });
  waiting.reject(error);
}

function saveError(ctx, code) {
  return Object.assign(new Error(ctx.state.errors?.[code] || "保存未完成，请重试。"), { code });
}

function handleSaveError(ctx, failure) {
  if (!failure || failure.at <= (ctx.state.lastSaveErrorAt || 0)) return;
  ctx.state.lastSaveErrorAt = failure.at;
  const error = saveError(ctx, failure.code);
  const waiting = ctx.state.pendingSave;
  if (waiting && failure.at > (waiting.errorAt ?? Infinity))
    rejectSave(ctx, waiting, error);
  if (waiting || ctx.state.dirty) ctx.state.unconfirmed = true;
  ctx.view.notice(error.message);
  if (!waiting) ctx.transport.notifyParent("error", {
    stage: "save", code: failure.code, message: error.message,
  });
}

async function saveBeforeLeaving(ctx) {
  // Check the server even if the editor has not sent an activity notification.
  const canCommit = ctx.state.loaded && ctx.state.mode === "edit" &&
    ctx.state.editorWritable !== false;
  if (!canCommit && !ctx.state.dirty && !ctx.state.unconfirmed && !ctx.state.pendingSave)
    return;
  if (!ctx.state.loaded)
    throw new Error("修改尚未确认保存，请恢复连接或下载恢复副本。");
  await saveFile(ctx);
  if (ctx.state.dirty || ctx.state.unconfirmed)
    throw new Error("保存期间有新的修改，请保存后再离开。");
}

export function createController(ctx) {
  return {
    flushed: flushed.bind(null, ctx),
    saveFile: saveFile.bind(null, ctx),
    saveBeforeLeaving: saveBeforeLeaving.bind(null, ctx),
    handleSaveError: handleSaveError.bind(null, ctx),
  };
}
