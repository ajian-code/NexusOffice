import { $, randomId } from "../ui.js";

function stop(_ctx, state) {
  state.generation++;
  clearTimeout(state.pollTimer);
  clearTimeout(state.refreshTimer);
  state.pending = null;
}

function reset(ctx, state) {
  stop(ctx, state);
  state.attempts = 0;
  state.activeLoad = null;
  ctx.state.openError = null;
  $("source-refresh").hidden = true;
  $("source-business-link").hidden = true;
}

function canRefresh(ctx) {
  return ctx.state.current?.source === "external" &&
    ctx.state.openError === "EXTERNAL_VERSION_CONFLICT" &&
    ctx.state.context?.versionPolicy !== "pinned" &&
    !ctx.state.everLoaded && !ctx.state.dirty && !ctx.state.unconfirmed &&
    !ctx.state.pendingSave && !ctx.state.context?.recovery;
}

function failed(ctx, state, code, fallback) {
  ctx.state.openError = code;
  const pinned = ctx.state.context?.versionPolicy === "pinned";
  const message = code === "EXTERNAL_VERSION_CONFLICT"
    ? pinned
      ? "所请求的历史版本不可用，请联系业务系统提供该版本，不能替换为最新内容。"
      : "业务文稿已更新，请从业务系统重新打开最新版本。"
    : ctx.state.errors[code] || fallback;
  ctx.session.openFailed(message, code);
  const button = $("source-refresh");
  button.hidden = !(canRefresh(ctx) && ctx.state.embedded && window.parent !== window);
  button.disabled = state.attempts >= 3;
  button.textContent = "请求刷新版本";
  const link = $("source-business-link");
  link.hidden = !ctx.state.current?.businessUrl;
  if (!link.hidden) link.href = ctx.state.current.businessUrl;
  if (code === "EXTERNAL_VERSION_CONFLICT") $("retry").hidden = true;
}

async function readFailure(ctx, state) {
  if (!state.activeLoad) return null;
  const { loadId, auth } = state.activeLoad;
  return (await ctx.transport.api(`/embed/load-status?loadId=${loadId}`, {}, auth)).error;
}

function start(ctx, state, loadId) {
  stop(ctx, state);
  if (!loadId) return;
  state.activeLoad = { loadId, auth: ctx.state.auth };
  const current = state.generation;
  async function poll() {
    if (current !== state.generation || ctx.state.everLoaded) return;
    try {
      const code = await readFailure(ctx, state);
      if (current !== state.generation || ctx.state.everLoaded) return;
      if (code) return failed(ctx, state, code, "文稿读取失败，请重试。");
    } catch (error) {
      if (current !== state.generation || ctx.state.everLoaded) return;
      if (["SESSION_EXPIRED", "EDITOR_NOT_OPEN"].includes(error.code))
        return failed(ctx, state, error.code, error.message);
    }
    state.pollTimer = setTimeout(poll, 4000);
  }
  state.pollTimer = setTimeout(poll, 1000);
}

async function connectionError(ctx, state) {
  const current = state.generation;
  const code = await readFailure(ctx, state).catch(() => null);
  if (current === state.generation && !ctx.state.everLoaded)
    failed(ctx, state, code || "EDITOR_OPEN_FAILED", "文稿打开失败，请检查存储或编辑器连接后重试。");
}

function refreshFailed(ctx, state, message) {
  clearTimeout(state.refreshTimer);
  state.pending = null;
  $("loading-text").textContent = message;
  $("source-refresh").disabled = state.attempts >= 3;
  $("source-refresh").textContent = state.attempts >= 3 ? "请返回业务系统处理" : "重试刷新版本";
}

async function requestRefresh(ctx, state) {
  if (!canRefresh(ctx) || state.pending || state.attempts >= 3 || !ctx.state.embedded || window.parent === window)
    return;
  const current = state.generation;
  const requestId = randomId();
  state.pending = requestId;
  state.attempts++;
  $("source-refresh").disabled = true;
  $("loading-text").textContent = "正在请求业务系统刷新版本…";
  state.refreshTimer = setTimeout(() => refreshFailed(ctx, state, "业务系统未确认刷新结果，请重试或返回业务系统。"), 30000);
  try {
    await ctx.session.releaseSession();
    if (current !== state.generation || state.pending !== requestId) return;
    ctx.transport.notifyParent("refreshRequested", {
      requestId,
      externalId: ctx.state.current.externalId,
      expectedVersion: ctx.state.current.version,
      reason: "EXTERNAL_VERSION_CONFLICT",
    });
  } catch (error) {
    if (current === state.generation && state.pending === requestId) refreshFailed(ctx, state, error.message);
  }
}

function receive(ctx, state, command) {
  if (!state.pending || command.requestId !== state.pending || !canRefresh(ctx)) return;
  if (command.status === "failed") {
    refreshFailed(ctx, state, ctx.state.errors[command.code] ||
      "业务系统未能刷新版本，请检查权限、其他编辑会话或待恢复副本后重试。");
    return;
  }
  try {
    const url = new URL(command.url);
    if (command.status !== "ready" || url.origin !== location.origin || url.username || url.password ||
        !/^\/embed\/[a-f0-9]{32}$/.test(url.pathname) ||
        url.pathname.endsWith(`/${ctx.state.context.grantId}`) ||
        !new URLSearchParams(url.hash.slice(1)).get("ticket"))
      throw new Error("Invalid refresh response");
    stop(ctx, state);
    location.replace(url.href);
  } catch {
    refreshFailed(ctx, state, "业务系统返回的访问链接无效，请返回业务系统重新打开。");
  }
}


export function createController(ctx) {
  const state = { generation: 0, pending: null, attempts: 0, activeLoad: null };
  const controller = {
    start: start.bind(null, ctx, state),
    stop: stop.bind(null, ctx, state),
    reset: reset.bind(null, ctx, state),
    failed: failed.bind(null, ctx, state),
    receive: receive.bind(null, ctx, state),
    requestRefresh: requestRefresh.bind(null, ctx, state),
    connectionError: connectionError.bind(null, ctx, state),
  };
  $("source-refresh").onclick = controller.requestRefresh;
  return controller;
}
