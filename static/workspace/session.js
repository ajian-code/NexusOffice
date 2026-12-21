import { $, json, randomId } from "../ui.js";
function disposeEditor(ctx, preserveIdle = false) {
  ctx.opening?.stop();
  if (!preserveIdle) ctx.idle.stop();
  clearTimeout(ctx.state.openTimer);
  ctx.state.loaded = false;
  ctx.state.editorDisconnected = false;
  ctx.state.opening = false;
  ctx.state.ownsSession = false;
  ctx.state.loadId = null;
  clearTimeout(ctx.state.viewModeRequest?.timer);
  ctx.state.viewModeRequest = null;
  ctx.state.viewMode = null;
  ctx.state.changedAfter = null;
  ctx.state.hostModeSwitch = null;
  ctx.state.editorWritable = null;
  ctx.state.editorOrigin = "";
  ctx.state.views = [];
  clearTimeout(ctx.state.redoTimer);
  $("redo-tip").hidden = true;
  $("local-copies").hidden = true;
  $("local-copy-choice").textContent = "";
  $("local-copy-download").onclick = $("local-copy-remove").onclick = null;
  ctx.view.participants();
  ctx.state.editorForm?.remove();
  ctx.state.editorForm = null;
  // Replace the browsing context so old cross-site navigation/messages cannot win.
  const previous = $("editor");
  const editor = previous.cloneNode(false);
  editor.inert = false;
  editor.src = "about:blank";
  editor.hidden = true;
  editor.name = `presentation-editor-${randomId()}`;
  ctx.state.editorReset = new Promise((resolve) => {
    editor.addEventListener("load", resolve, { once: true });
  });
  editor.addEventListener("load", () => ctx.transport.post("Host_PostmessageReady"));
  previous.replaceWith(editor);
}

function terminate(ctx, message) {
  disposeEditor(ctx);
  cancelSave(ctx, message);
  ctx.state.dirty = false;
  if (ctx.state.embedded) sessionStorage.removeItem(ctx.state.storageKey);
  ctx.state.auth = "";
  $("loading-overlay").hidden = false;
  $("spinner").hidden = true;
  $("retry").hidden = true;
  $("loading-text").textContent = message;
  ctx.view.controls();
  ctx.transport.notifyParent("expired", { message });
}

function cancelSave(ctx, message) {
  if (ctx.state.pendingSave) {
    clearTimeout(ctx.state.pendingSave.timer);
    ctx.state.pendingSave.reject(new Error(message));
    ctx.state.pendingSave = null;
  }
}

function clearDocument(ctx) {
  disposeEditor(ctx);
  ctx.state.current = null;
  ctx.state.context = null;
  ctx.state.auth = ctx.state.workspaceAuth;
  ctx.state.dirty = ctx.state.unconfirmed = false;
}

function documentDeleted(ctx) {
  cancelSave(ctx, "文稿已移入回收站。");
  clearDocument(ctx);
}

async function openFile(ctx, file, nextMode, initialContext) {
  if (!ctx.state.embedded && file.source === "external" && nextMode === "edit")
    throw new Error("请从所属业务系统授权后编辑此文稿。");
  return transition(ctx, async () => {
    resetView(ctx, file, nextMode);
    try {
      await launchView(ctx, file, initialContext);
    } catch (error) {
      if (error.code === "SESSION_EXPIRED") terminate(ctx, error.message);
      else if (ctx.opening) ctx.opening.failed(error.code, error.message);
      else openFailed(ctx, error.message, error.code);
    }
  });
}

async function close(ctx, requestId) {
  return transition(ctx, async () => {
    if (ctx.state.embedded && requestId) {
      sessionStorage.removeItem(ctx.state.storageKey);
      ctx.transport.notifyParent("closed", { requestId });
    }
    clearDocument(ctx);
  });
}

function leaveChoice(file) {
  const dialog = $("leave-dialog");
  $("leave-file").textContent = file.name;
  dialog.returnValue = "cancel";
  return new Promise(resolve => {
    dialog.onclose = () => resolve(dialog.returnValue);
    dialog.showModal();
  });
}

async function transition(ctx, operation) {
  if (ctx.state.opening || ctx.state.busy || ctx.state.pendingSave || ctx.state.viewModeRequest)
    return false;
  ctx.state.busy = true;
  const editor = $("editor");
  if (ctx.state.loaded) editor.inert = true;
  ctx.view.controls();
  try {
    const state = ctx.state;
    const interactive = !state.embedded && state.current && state.mode === "edit";
    let ask = interactive && (state.dirty || state.unconfirmed || state.context?.saveError);
    // The server may see a pending write before the editor reports it.
    if (!ask) {
      try {
        await ctx.saving.saveBeforeLeaving();
        await releaseSession(ctx);
      } catch (error) {
        if (!interactive || !["SAVE_UNCONFIRMED", "EDITOR_LOCK_MISMATCH"].includes(error.code))
          throw error;
        ask = true;
      }
    }
    if (ask) {
      const choice = await leaveChoice(state.current);
      if (choice === "save") await ctx.saving.saveBeforeLeaving();
      else if (choice !== "discard") return false;
      await releaseSession(ctx, choice === "discard");
    }
    await operation();
    return true;
  } finally {
    ctx.state.busy = false;
    if (ctx.state.loaded) editor.inert = false;
    ctx.view.controls();
  }
}

function openFailed(ctx, message, code) {
  const ownsSession = ctx.state.ownsSession;
  disposeEditor(ctx);
  ctx.state.ownsSession = ownsSession;
  $("loading-overlay").hidden = false;
  $("spinner").hidden = true;
  $("loading-text").textContent = message;
  $("retry").hidden = code === "EDITOR_ALREADY_OPEN";
  ctx.view.controls();
  ctx.transport.notifyParent("error", { message, code, stage: "open" });
}

async function releaseSession(ctx, discard = false) {
  const query = discard ? "?discardPending=true" : "";
  if (
    !ctx.state.embedded && !ctx.state.nasOnly &&
    ctx.state.context?.grantId &&
    ctx.state.current
  )
    await ctx.transport.api(
      `/files/${ctx.state.current.id}/grants/${ctx.state.context.grantId}${query}`,
      { method: "DELETE" },
      ctx.state.workspaceAuth,
    );
  else if (ctx.state.auth && ctx.state.ownsSession) {
    const token = ctx.state.auth;
    for (let attempt = 0; ; attempt++) {
      try {
        await ctx.transport.api("/embed/session" + query, { method: "DELETE" });
        break;
      } catch (error) {
        if (!ctx.state.nasOnly || error.code !== "SAVE_IN_PROGRESS" || attempt >= 5) throw error;
        await new Promise(resolve => setTimeout(resolve, 80 * (attempt + 1)));
        if (ctx.state.auth !== token || !ctx.state.ownsSession) throw error;
      }
    }
  }
  ctx.state.ownsSession = false;
}

function resetView(ctx, file, nextMode) {
  disposeEditor(ctx);
  ctx.opening?.reset();
  ctx.state.everLoaded = false;
  ctx.state.current = file;
  if (!ctx.state.embedded) {
    ctx.state.context = null;
    ctx.state.auth = ctx.state.workspaceAuth;
  }
  ctx.state.confirmedVersion = file.version;
  ctx.state.unconfirmed = false;
  ctx.state.modification = 0;
  ctx.state.lastSaveErrorAt = 0;
  ctx.state.mode = nextMode;
  ctx.state.dirty = false;
  ctx.state.opening = true;
  $("workspace").classList.remove("library-visible");
  ctx.view.notice();
  $("loading-overlay").hidden = false;
  $("spinner").hidden = false;
  $("retry").hidden = true;
  $("loading-text").textContent = "正在打开…";
  ctx.view.controls();
  ctx.library.renderFiles();
}

async function launchView(ctx, file, initialContext) {
  if (ctx.state.nasOnly) {
    const opened = file.access ? file : await ctx.personalOpen(ctx.state.mode);
    ctx.state.auth = opened.access.token;
    ctx.state.mode = opened.access.mode;
    delete opened.access;
    ctx.state.current = opened;
  } else if (!ctx.state.embedded) {
    const grant = await ctx.transport.api(
      `/files/${file.id}/grants`,
      json({
        mode: ctx.state.mode,
        userId: "workspace-owner",
        displayName: $("tenant-name").textContent || "文稿主人",
        parentOrigin: location.origin,
        allowDownload: true,
      }),
      ctx.state.workspaceAuth,
    );
    ctx.state.context = { grantId: grant.id };
    const ticket = new URLSearchParams(
      new URL(grant.url).hash.slice(1),
    ).get("ticket");
    ctx.state.auth = (
      await ctx.transport.api(
        "/embed/exchange",
        json({ grantId: grant.id, ticket }),
        "",
      )
    ).token;
  }
  ctx.state.context = initialContext ?? await ctx.transport.api("/embed/context");
  ctx.state.lastSaveErrorAt = ctx.state.context.saveError?.at || 0;
  const session = await ctx.transport.api("/embed/session", {
    method: "POST",
  });
  ctx.state.ownsSession = true;
  ctx.state.loadId = session.loadId;
  ctx.state.editorOrigin = session.editorOrigin;
  $("editor").allow = ["fullscreen", "clipboard-read", "clipboard-write"]
    .map((feature) => `${feature} ${ctx.state.editorOrigin}`)
    .join("; ");
  ctx.state.credentialExpiresAt = session.accessTokenTtl;
  ctx.state.warnedExpiry = 0;
  await ctx.state.editorReset;
  submitEditorForm(ctx, session);
  ctx.state.openTimer = setTimeout(
    () => openFailed(ctx, "打开超时，请检查连接后重试。"),
    90000,
  );
  ctx.opening?.start(session.loadId);
}

function submitEditorForm(ctx, session) {
  const form = document.createElement("form");
  form.method = "POST";
  const editorUrl = new URL(session.editorUrl);
  editorUrl.searchParams.set(
    "lang",
    ctx.state.language === "en" ? "en-US" : "zh-CN",
  );
  form.action = editorUrl.href;
  form.target = $("editor").name;
  form.hidden = true;
  const fields = {
    access_token: session.accessToken,
    access_token_ttl: session.accessTokenTtl,
    docs_api_config: JSON.stringify({
      editorConfig: {
        customization: {
          forcesave: true,
          logo: { visible: false },
        },
        coEditing: { mode: "fast", change: false },
      },
    }),
  };
  Object.entries(fields).forEach(([name, value]) => {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    form.append(input);
  });
  $("editor").hidden = false;
  document.body.append(form);
  ctx.state.editorForm = form;
  $("editor").addEventListener("load", () => {
    form.remove();
    if (ctx.state.editorForm === form) ctx.state.editorForm = null;
  }, { once: true });
  form.submit();
}

export function createController(ctx) {
  return {
    disposeEditor: disposeEditor.bind(null, ctx),
    terminate: terminate.bind(null, ctx),
    openFile: openFile.bind(null, ctx),
    close: close.bind(null, ctx),
    documentDeleted: documentDeleted.bind(null, ctx),
    openFailed: openFailed.bind(null, ctx),
    releaseSession: releaseSession.bind(null, ctx),
  };
}
