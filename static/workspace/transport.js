import { $, requestJson } from "../ui.js";

function api(ctx, path, options = {}, token = ctx.state.auth) {
  return requestJson(path, options, token, ctx.state.errors);
}

function post(ctx, MessageId, Values = {}) {
  if (ctx.state.editorOrigin)
    $("editor").contentWindow.postMessage(
      JSON.stringify({ MessageId, SendTime: Date.now(), Values }),
      ctx.state.editorOrigin,
    );
}

function notifyParent(ctx, type, extra = {}) {
  if (
    ctx.state.embedded &&
    ctx.state.context?.parentOrigin &&
    window.parent !== window
  ) {
    window.parent.postMessage(
      {
        source: "presentation-service",
        type,
        fileId: ctx.state.current?.id,
        grantId: ctx.state.context?.grantId,
        expiresAt: ctx.state.context?.expiresAt,
        mode: ctx.state.mode,
        ...extra,
      },
      ctx.state.context.parentOrigin,
    );
  }
}

export function createController(ctx) {
  return {
    api: api.bind(null, ctx),
    post: post.bind(null, ctx),
    notifyParent: notifyParent.bind(null, ctx),
  };
}
