import { json } from "../ui.js";
async function refreshEditorContext(ctx) {
  if (
    !ctx.state.current ||
    ctx.state.opening ||
    (ctx.state.openError && !ctx.state.everLoaded) ||
    ctx.state.polling ||
    !ctx.state.auth ||
    ctx.idle.state === "paused" ||
    ctx.idle.state === "disconnecting"
  )
    return;
  const session = ctx.state.auth;
  const fileId = ctx.state.current.id;
  ctx.state.polling = true;
  try {
    const data = await ctx.transport.api("/embed/context", {}, session);
    if (ctx.state.auth !== session || ctx.state.current?.id !== fileId) return;
    if (ctx.state.openError && !ctx.state.everLoaded) return;
    if (ctx.state.nasOnly && data.mode === "view") data.file.canEdit = ctx.state.current.canEdit;
    ctx.state.current = data.file;
    ctx.state.context = data;
    if (data.saveError) ctx.saving.handleSaveError(data.saveError);
    if (data.presence?.state === "paused") {
      if (ctx.idle.state !== "paused") ctx.idle.paused();
      return;
    }
    if (ctx.idle.state === "disconnecting" || ctx.idle.state === "paused")
      return;
    if (ctx.state.loaded && !data.editorActive) {
      ctx.session.terminate("编辑连接已过期，请重新打开文稿。");
      return;
    }
    // A peer changing the shared version cannot acknowledge this editor’s local changes.
    ctx.transport.notifyParent("capacity", data.capacity);
    ctx.view.participants();
    ctx.view.controls();
    if (ctx.state.connectionFailed && !ctx.state.editorDisconnected) {
      ctx.view.notice();
      ctx.state.connectionFailed = false;
    }
    await refreshCredential(ctx, data, session, fileId);
    if (ctx.state.auth !== session || ctx.state.current?.id !== fileId) return;
    await handleExpiry(ctx, data, fileId);
    if (ctx.state.loaded && data.views) ctx.messages.handleViews({ Values: data.views });
  } catch (error) {
    if (ctx.state.auth !== session || ctx.state.current?.id !== fileId) return;
    if (ctx.state.openError && !ctx.state.everLoaded) return;
    if (error.code === "SESSION_EXPIRED" || error.code === "FILE_NOT_FOUND")
      ctx.session.terminate(ctx.state.context?.shared
        ? "本次分享访问已结束。请重新打开原链接，或联系分享者。"
        : error.message);
    else {
      ctx.state.connectionFailed = [
        "NETWORK_ERROR",
        "INVALID_RESPONSE",
      ].includes(error.code);
      if (!ctx.state.editorDisconnected || !ctx.state.unconfirmed)
        ctx.view.notice(error.message);
    }
  } finally {
    ctx.state.polling = false;
  }
}

export function createController(ctx) {
  return { refreshEditorContext: refreshEditorContext.bind(null, ctx) };
}

async function refreshCredential(ctx, data, session, fileId) {
  if (
    ctx.state.loaded &&
    Math.trunc(data.expiresAt * 1000) > ctx.state.credentialExpiresAt
  ) {
    const refreshed = await ctx.transport.api(
      "/embed/session/refresh",
      { method: "POST" },
      session,
    );
    if (ctx.state.auth !== session || ctx.state.current?.id !== fileId) return;
    ctx.transport.post("Reset_Access_Token", {
      token: refreshed.accessToken,
      ttl: 0,
    });
    ctx.state.credentialExpiresAt = refreshed.accessTokenTtl;
    ctx.state.warnedExpiry = 0;
    ctx.view.notice();
    ctx.transport.notifyParent("renewed");
  }
}
async function handleExpiry(ctx, data, fileId) {
  const remaining = data.expiresAt - Date.now() / 1000;
  if (remaining <= 120 && ctx.state.warnedExpiry !== data.expiresAt) {
    ctx.state.warnedExpiry = data.expiresAt;
    ctx.transport.notifyParent("expiring", {
      remainingSeconds: Math.max(0, Math.ceil(remaining)),
    });
    ctx.view.notice("授权即将到期，请续期或重新获取链接。");
    if (ctx.state.loaded && ctx.state.dirty) await ctx.saving.saveFile();
  }
  if (
    remaining <= 120 &&
    !ctx.state.embedded && !ctx.state.nasOnly &&
    Date.now() - ctx.state.renewAttemptAt > 30000
  ) {
    ctx.state.renewAttemptAt = Date.now();
    await ctx.transport.api(
      `/files/${fileId}/grants/${data.grantId}/renew`,
      json({}),
      ctx.state.workspaceAuth,
    );
  }
  if (
    remaining <= 30 &&
    ctx.state.loaded &&
    ctx.state.dirty &&
    !ctx.state.pendingSave
  )
    await ctx.saving.saveFile();
}
