import { joinShare } from "./share-links.js";
import { $, json } from "../ui.js";
async function guestName() {
  const dialog = $("guest-dialog");
  const closed = new Promise(resolve => dialog.addEventListener("close", resolve, { once: true }));
  dialog.showModal();
  await closed;
  if (dialog.returnValue !== "join") throw new Error("已取消加入。请重新打开邀请链接。");
  return $("guest-name").value.trim() || "访客";
}

async function start(ctx) {
  if (ctx.state.embedded) {
    if (ctx.state.grantId === "share") return joinShare(ctx);
    document.body.classList.add("embed");
    const hosted = ctx.state.embedOptions.get("hosted") === "1" && window.parent !== window;
    document.body.classList.toggle("hosted", hosted);
    document.documentElement.lang =
      ctx.state.language === "en" ? "en" : "zh-CN";
    if (new URLSearchParams(location.search).has("storagePreview"))
      document.body.classList.add("storage-preview");
    $("library").hidden = true;
    $("workspace").hidden = false;
    $("loading-overlay").hidden = false;
    try {
      const params = new URLSearchParams(location.hash.slice(1));
      const ticket = params.get("ticket");
      // A parent reload may supply the already-consumed ticket again. Restore a
      // valid tab session before attempting an exchange, while always clearing history.
      if (ticket)
        history.replaceState(null, "", location.pathname + location.search);
      if (ctx.state.auth) {
        try {
          ctx.state.context = await ctx.transport.api("/embed/context");
        } catch {
          ctx.state.auth = "";
          ctx.state.context = null;
          sessionStorage.removeItem(ctx.state.storageKey);
        }
      }
      if (!ctx.state.auth && ticket) {
        ctx.state.auth = (
          await ctx.transport.api(
            "/embed/exchange",
            json({ ticket, grantId: ctx.state.grantId,
              displayName: params.get("guest") === "1" ? await guestName() : undefined }),
            "",
          )
        ).token;
        sessionStorage.setItem(ctx.state.storageKey, ctx.state.auth);
      }
      if (!ctx.state.auth) throw new Error("请使用有效访问链接。");
      ctx.state.context ??= await ctx.transport.api("/embed/context");
      if (ctx.state.context.grantId !== ctx.state.grantId)
        throw new Error("授权与文稿不符，请重新获取链接。");
      if (ctx.state.context.presence?.state === "paused") {
        ctx.state.current = ctx.state.context.file;
        ctx.state.mode = ctx.state.context.mode;
        ctx.idle.paused();
      } else
        await ctx.session.openFile(
          ctx.state.context.file,
          ctx.state.context.mode,
          ctx.state.context,
        );
    } catch (error) {
      ctx.session.terminate(error.message);
    }
  } else {
    await ctx.library.refreshUploadLimit().catch(() => {});
    if (ctx.state.workspaceAuth) {
      try {
        await ctx.library.startWorkspace();
        return;
      } catch (error) {
        if (
          error.code !== "AUTH_REQUIRED" &&
          error.code !== "SESSION_EXPIRED"
        ) {
          $("workspace").hidden = false;
          ctx.view.notice(error.message);
          return;
        }
        sessionStorage.removeItem(ctx.state.storageKey);
        ctx.state.workspaceAuth = ctx.state.auth = "";
      }
    }
    const section = $("workspace").dataset.section;
    location.replace(section === "home" ? "/" : "/?section=" + section);
  }
}

export function createController(ctx) {
  return { start: start.bind(null, ctx) };
}
