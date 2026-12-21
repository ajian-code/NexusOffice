import { $ } from "../ui.js";
function handleLoading(ctx, values) {
  if (values.Status === "Recovery_Warning") {
    ctx.opening?.stop();
    clearTimeout(ctx.state.openTimer);
    $("loading-overlay").hidden = true;
    ctx.state.unconfirmed = ctx.state.mode === "edit";
    ctx.view.controls();
    return;
  }
  if (values.Status === "Document_Disconnected") handleConnectionError(ctx);
  if (values.Status === "Frame_Ready")
    ctx.transport.post("Host_PostmessageReady");
  const mode = ctx.state.viewMode ?? ctx.state.mode;
  if (values.Status === "Document_Loaded") ctx.transport.post("Nexus_Ready", { mode });
  if (values.Status === "Editor_Ready" && typeof values.Writable === "boolean") {
    // Docs temporarily enters view mode while replaying missed changes.
    if (ctx.state.editorDisconnected && mode === "edit" && !values.Writable) return;
    ctx.state.editorWritable = values.Writable;
    ctx.view.participants();
    if (ctx.state.loaded) {
      ctx.view.controls();
      return;
    }
    ctx.opening?.stop();
    ctx.state.everLoaded = true;
    clearTimeout(ctx.state.openTimer);
    ctx.state.loaded = true;
    if (!ctx.state.embedded && ctx.state.current?.id) ctx.remember?.(ctx.state.current.id);
    if (ctx.state.editorDisconnected) {
      $("editor").inert = false;
      ctx.view.notice();
    }
    ctx.state.editorDisconnected = false;
    ctx.state.opening = false;
    ctx.idle.start(ctx.state.context.idlePolicy);
    $("loading-overlay").hidden = true;
    if (ctx.state.context.views) handleViews(ctx, { Values: ctx.state.context.views });
    ctx.view.controls();
    if (mode === "edit" && !values.Writable) {
      ctx.view.notice(ctx.label("Editing is unavailable. Reopen the document.",
        "编辑暂不可用，请重新打开文稿。"));
      ctx.transport.notifyParent("error", {
        stage: "open",
        code: "EDITOR_READ_ONLY",
      });
    } else ctx.transport.notifyParent("ready");
  }
}

function handleViews(ctx, message) {
  const list = Array.isArray(message.Values)
    ? message.Values
    : message.Values?.Views;
  if (Array.isArray(list)) {
    ctx.state.views = list
      .filter(
        (p) =>
          typeof p.UserName === "string" &&
          p.UserName.trim() &&
          typeof p.UserId === "string" &&
          p.UserId.length > 0,
      )
      .map((person) => ({
        ...person,
        // The pinned engine emits WOPI flags as "0" / "1"; the SDK also specifies booleans.
        Away: ctx.state.context?.members?.[person.UserId] === "away",
        ReadOnly: person.Mode ? person.Mode === "view" :
          person.ReadOnly === "0" || person.ReadOnly === false
            ? false
            : person.ReadOnly === "1" || person.ReadOnly === true
              ? true
              : null,
      }));
    ctx.view.participants();
  }
}

function handleConnectionError(ctx) {
  if (ctx.state.opening) {
    if (ctx.opening) {
      void ctx.opening.connectionError();
      return;
    }
    ctx.session.openFailed("文稿打开失败，请检查存储或编辑器连接后重试。", "EDITOR_OPEN_FAILED");
    return;
  }
  if (ctx.state.editorDisconnected) return;
  ctx.state.loaded = false;
  ctx.state.editorDisconnected = true;
  $("editor").inert = true;
  ctx.state.views = [];
  ctx.view.participants();
  if (ctx.state.pendingSave || ctx.state.dirty) ctx.state.unconfirmed = true;
  const error = new Error(ctx.state.unconfirmed
    ? "连接中断，修改尚未确认，请保留此页面。" +
      (ctx.state.context?.allowDownload ? "网络恢复后若仍无法编辑，可点下载保留本地副本，需与协作版本核对。" : "")
    : "编辑器连接异常，修改可能未保存。");
  ctx.view.notice(error.message);
  ctx.transport.notifyParent("error", {
    message: error.message,
    stage: "connection",
  });
  if (ctx.state.pendingSave) {
    const p = ctx.state.pendingSave;
    clearTimeout(p.timer);
    ctx.state.pendingSave = null;
    p.reject(error);
  }
  ctx.view.controls();
}

function handleCopies(ctx, { copies, error }) {
  const { auth, context } = ctx.state;
  if (!context?.allowDownload || context.mode !== "edit") return;
  if (error) {
    ctx.view.notice(error === "storage"
      ? ctx.label("Local backup unavailable. Keep this page open and save online.",
        "无法备份完整文稿，请保留页面并在线保存。")
      : ctx.label("Recovery copy unavailable. Check your access and connection.",
        "恢复副本暂不可用，请核对权限和网络。"));
    return;
  }
  if (!Array.isArray(copies)) return;
  const choice = $("local-copy-choice");
  const valid = copies.filter(c => typeof c?.id === "string" && Number.isFinite(c.time));
  choice.replaceChildren(...valid.sort((a, b) => b.time - a.time)
    .map(c => new Option(new Date(c.time).toLocaleString(), c.id)));
  $("local-copies").hidden = !valid.length;
  if (!valid.length) return;
  $("local-copy-text").textContent = ctx.label(
    "Local copy available for 24 hours. Check edits that could not be restored automatically.",
    "本地副本保留 24 小时，可下载核对未自动恢复的修改。");
  $("local-copy-download").textContent = ctx.label("Download a separate copy", "下载独立副本");
  $("local-copy-remove").textContent = ctx.label("Discard", "放弃副本");
  async function act(operation) {
    const id = choice.value;
    const fresh = await ctx.transport.api("/embed/context").catch(() => null);
    if (auth !== ctx.state.auth || context.grantId !== ctx.state.context?.grantId) return;
    if (!fresh?.editorActive || !fresh.allowDownload || fresh.mode !== "edit" ||
        fresh.grantId !== context.grantId || fresh.file.id !== ctx.state.current?.id) {
      ctx.view.notice(ctx.label("Check your access and connection.", "请核对权限和网络。"));
      return;
    }
    ctx.transport.post("Nexus_Copy", { id, operation });
  }
  $("local-copy-download").onclick = () => act("download");
  $("local-copy-remove").onclick = () => {
    if (window.confirm(ctx.label("Discard this local copy? This cannot be undone.",
      "确定放弃这份本地副本？删除后无法恢复。"))) void act("remove");
  };
}

export function createController(ctx) {
  return {
    handleCopies: handleCopies.bind(null, ctx),
    handleLoading: handleLoading.bind(null, ctx),
    handleViews: handleViews.bind(null, ctx),
    handleConnectionError: handleConnectionError.bind(null, ctx),
  };
}
