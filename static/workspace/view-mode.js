import { $, randomId } from "../ui.js";

export async function switchWorkspaceMode(ctx, mode) {
  const grant = ctx.state.context?.grantId;
  if (mode === "view" && (ctx.state.dirty || ctx.state.unconfirmed || ctx.state.pendingSave))
    await ctx.saving.saveBeforeLeaving();
  if (ctx.state.context?.grantId !== grant) return;
  requestViewMode(ctx, { mode, requestId: randomId(), hostModeSwitch: false });
}

export function requestViewMode(ctx, command) {
  const { requestId, mode, hostModeSwitch } = command;
  if (!["view", "edit"].includes(mode) ||
      typeof requestId !== "string" || typeof hostModeSwitch !== "boolean") return;
  const state = ctx.state;
  if (!state.loaded || state.editorDisconnected || state.busy || state.viewModeRequest || state.pendingSave ||
      state.unconfirmed || state.dirty || (mode === "edit" && state.mode !== "edit")) {
    notify(ctx, command, false);
    return;
  }
  const timer = setTimeout(() => receiveViewMode(ctx, { requestId, mode, success: false }), 4000);
  state.viewModeRequest = { mode, requestId, hostModeSwitch, timer };
  $("editor").inert = true;
  ctx.view.controls();
  ctx.transport.post("Nexus_ViewMode", { requestId, mode });
}

export function receiveViewMode(ctx, values) {
  const state = ctx.state;
  const request = state.viewModeRequest;
  if (!request || request.requestId !== values.requestId || request.mode !== values.mode) return;
  clearTimeout(request.timer);
  state.viewModeRequest = null;
  $("editor").inert = state.editorDisconnected === true;
  const success = state.loaded && values.success === true;
  if (success) {
    state.viewMode = request.mode;
    state.hostModeSwitch = request.hostModeSwitch;
    state.editorWritable = request.mode === "edit";
  }
  ctx.view.controls();
  ctx.view.participants();
  notify(ctx, request, success);
}

function notify(ctx, { requestId, mode }, success) {
  if (!success && !ctx.state.embedded)
    ctx.view.notice(ctx.label("Could not switch modes. Check saving and try again.",
      "未能切换视图，请确认保存状态后重试。"));
  ctx.transport.notifyParent("viewModeChanged", { requestId, mode, success });
}
