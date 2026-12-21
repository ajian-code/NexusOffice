import { receiveViewMode, requestViewMode } from "./view-mode.js";
import { $, json } from "../ui.js";
import { initializeParticipantsPopover } from "../participantsPopover.js";
import { createIdleSession } from "../idleSession.js";
export function bindParticipants(ctx) {
  initializeParticipantsPopover($("participants"), $("participants-panel"));
}

export function bindEditor(ctx) {
  window.addEventListener("message", async (event) => {
    if (
      ctx.state.embedded &&
      event.source === window.parent &&
      event.origin === ctx.state.context?.parentOrigin
    ) {
      const command = event.data;
      if (command?.source === "presentation-host" &&
          command.fileId === ctx.state.current?.id &&
          command.grantId === ctx.state.context?.grantId &&
          command.type === "refreshResult") {
        ctx.opening?.receive(command);
        return;
      }
      if (
        command?.source === "presentation-host" &&
        command.fileId === ctx.state.current?.id &&
        command.grantId === ctx.state.context?.grantId &&
        ["save", "objectLink", "viewMode", "close"].includes(command.type)
      ) {
        if (command.type === "close") {
          await closeEmbedded(ctx, command.requestId);
          return;
        }
        if (command.type === "viewMode") {
          requestViewMode(ctx, command);
          return;
        }
        if (command.type === "objectLink") {
          if (ctx.state.loaded) {
            if (["locate", "page"].includes(command.values?.action))
              ctx.idle.active();
            ctx.transport.post("Nexus_ObjectLink", command.values);
          }
          return;
        }
        if (
          !ctx.state.loaded ||
          ctx.state.mode !== "edit" || ctx.state.viewModeRequest ||
          ctx.state.editorWritable === false
        ) {
          const message = ctx.state.loaded
            ? "当前文稿只读，无法保存。"
            : "编辑器尚未就绪或授权已失效，请重新打开文稿。";
          ctx.transport.notifyParent("error", {
            stage: "save",
            code: ctx.state.loaded ? "EDITOR_READ_ONLY" : "EDITOR_NOT_READY",
            message,
          });
          return;
        }
        await ctx.saving
          .saveFile(command.requestId)
          .catch((error) => ctx.view.notice(error.message));
      }
      return;
    }
    if (
      event.origin !== ctx.state.editorOrigin ||
      event.source !== $("editor").contentWindow
    )
      return;
    let message;
    try {
      message =
        typeof event.data === "string" ? JSON.parse(event.data) : event.data;
    } catch {
      return;
    }
    if (!message || typeof message.MessageId !== "string") return;
    await dispatchEditorMessage(ctx, message);
  });
}

async function closeEmbedded(ctx, requestId) {
  if (!requestId || typeof requestId !== "string") return;
  try {
    if (ctx.state.loaded && !ctx.state.editorDisconnected && await ctx.session.close(requestId)) return;
    throw new Error("编辑器尚未就绪或正在保存，请稍后重试。");
  } catch (error) {
    ctx.transport.notifyParent("error", {
      stage: "close", code: error.code || "CLOSE_UNCONFIRMED", requestId, message: error.message,
    });
  }
}

export function bindIdleAction(ctx) {
  $("idle-action").onclick = () => {
    if (ctx.idle.state === "paused") {
      if (ctx.state.embedded) ctx.transport.notifyParent("resumeRequested");
      else void ctx.session.openFile(ctx.state.current, ctx.state.mode);
    } else if (ctx.idle.state === "blocked") void ctx.idle.retry();
    else ctx.idle.active();
  };
}

export function bindBeforeunload(ctx) {
  window.addEventListener("beforeunload", (event) => {
    if (ctx.state.dirty || ctx.state.unconfirmed || ctx.state.pendingSave) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
}

export function bindPagehide(ctx) {
  window.addEventListener("pagehide", (event) => {
    const s = ctx.state;
    if (event.persisted || !s.current || !s.context?.grantId) return;
    const editing = s.mode === "edit";
    if (editing) {
      // Leave unconfirmed edits to the native save and recovery path.
      if (!s.ownsSession || !s.loaded || !s.loadId || s.busy || s.dirty || s.unconfirmed ||
          s.pendingSave || s.editorDisconnected || s.current.source === "external") return;
    } else if (s.embedded || !s.workspaceAuth) return;
    const useGrant = editing || s.nasOnly;
    const path = useGrant ? "embed/session?loadId=" + s.loadId
      : `files/${s.current.id}/grants/${s.context.grantId}`;
    void fetch("/api/v1/" + path, {
      method: "DELETE", keepalive: true,
      headers: { Authorization: "Bearer " + (useGrant ? s.auth : s.workspaceAuth) },
    }).catch(() => {});
  });
}

export function initializeViews(ctx) {
  window.addEventListener("offline", () => {
    ctx.state.views = [];
    ctx.view.participants();
  });
}

export function bindOnline(ctx) {
  window.addEventListener("online", () => {
    if (ctx.state.loaded) void ctx.polling.refreshEditorContext();
  });
}

export function bindIdleNotice(ctx) {
  ctx.idle = createIdleSession({
    report: (activity) =>
      ctx.transport.api(
        "/embed/activity",
        json({
          ...activity,
          dirty:
            ctx.state.dirty ||
            ctx.state.unconfirmed ||
            !!ctx.state.pendingSave ||
            ctx.idle.state === "blocked",
        }),
      ),
    save: async () => {
      if (!ctx.state.loaded)
        throw new Error(
          ctx.label(
            "Connection lost. Reconnect before saving.",
            "连接中断，请恢复连接后保存。",
          ),
        );
      if ((ctx.state.viewMode ?? ctx.state.mode) === "edit") await ctx.saving.saveFile();
      if (ctx.state.dirty || ctx.state.unconfirmed)
        throw new Error(
          ctx.label("Changes are not yet saved.", "修改尚未确认保存。"),
        );
    },
    disconnect: async () => {
      await ctx.transport.api("/embed/session", { method: "DELETE" });
    },
    changed: (update) => renderIdleNotice(ctx, update),
  });
}

function rejoin(ctx, automatic) {
  const { auth, context } = ctx.state;
  const button = document.createElement("button");
  button.textContent = ctx.label("Reconnect and review input", "重新连接并核对输入");
  ctx.view.notice(context?.allowDownload
    ? ctx.label("Unconfirmed edits will be checked against the shared file. ",
      "有未确认的修改，重连后将与共享版本核对。")
    : ctx.label("Review the last input after reconnecting. ", "重连后请核对最后一次输入。"));
  $("notice").append(button);
  button.onclick = async () => {
    button.disabled = true;
    const fresh = await ctx.transport.api("/embed/context").catch(() => null);
    if (fresh?.editorActive && fresh.mode === "edit" && fresh.grantId === context?.grantId &&
        fresh.file.id === ctx.state.current?.id && auth === ctx.state.auth &&
        (!automatic || fresh.allowDownload) && ctx.state.editorDisconnected) ctx.transport.post("Nexus_Rejoin");
    else button.disabled = false;
  };
  if (automatic && context?.allowDownload) {
    button.textContent = ctx.label("Reconnecting…", "正在自动重连…");
    void button.onclick().finally(() => {
      button.textContent = ctx.label("Reconnect and review input", "重新连接并核对输入");
    });
  }
}

async function dispatchEditorMessage(ctx, message) {
  const values = message.Values || {};
  if (message.MessageId === "Nexus_Rejoin" && ctx.state.editorDisconnected) return rejoin(ctx, values.automatic === true);
  if (message.MessageId === "Nexus_Copies") return ctx.messages.handleCopies(values);
  if (message.MessageId === "Nexus_RedoUnavailable") showRedoHint(ctx);
  if (message.MessageId === "Nexus_Flush") {
    ctx.saving.flushed(values);
    return;
  }
  if (message.MessageId === "Nexus_ViewMode") {
    receiveViewMode(ctx, values);
    return;
  }
  if (message.MessageId === "UI_FileVersions" && !ctx.state.embedded &&
      ctx.state.workspaceAuth && ctx.state.current?.source === "managed") {
    await ctx.documents.showHistory(ctx.state.current);
    return;
  }
  if (message.MessageId === "Nexus_ObjectLink")
    ctx.transport.notifyParent("objectLink", { values });
  if (
    message.MessageId === "Nexus_Activity" &&
    typeof values.Active === "boolean" &&
    typeof values.Presenting === "boolean"
  )
    void ctx.idle.observe(values.Active, values.Presenting);
  if (message.MessageId === "Nexus_EditorState") {
    const resume = values.resumed && ctx.state.editorDisconnected && ctx.state.unconfirmed;
    ctx.messages.handleLoading({ Status: "Editor_Ready", Writable: values.Writable });
    if (resume && values.Writable && ctx.state.loaded && !ctx.state.pendingSave)
      void ctx.saving.saveFile().catch(error => ctx.view.notice(error.message));
  }
  if (message.MessageId === "App_LoadingStatus") {
    ctx.messages.handleLoading(values);
  }
  if (
    message.MessageId === "Views_List" ||
    message.MessageId === "Get_Views_Resp"
  ) {
    ctx.messages.handleViews(message);
  }
  const edit = message.MessageId === "Edit_Notification";
  if (edit || message.MessageId === "Doc_ModifiedStatus") {
    ctx.state.dirty = ctx.state.mode === "edit" && (edit || values.Modified === true);
    if (ctx.state.dirty) {
      ctx.idle.active();
      ctx.state.changedAfter = ctx.state.current.savedAt;
      ctx.state.modification += 1;
      ctx.state.unconfirmed = true;
    }
    ctx.view.controls();
    ctx.transport.notifyParent("modified", { modified: ctx.state.dirty });
  }
  if (message.MessageId === "UI_Save" && !$("save").hidden) {
    // A second shortcut may include edits made while the first write was pending.
    const { pendingSave, auth, current } = ctx.state;
    if (pendingSave) {
      try {
        await pendingSave.promise;
      } catch {
        return; // The original request reports the failure.
      }
      if (auth !== ctx.state.auth || current?.id !== ctx.state.current?.id ||
          pendingSave.modification === ctx.state.modification) return;
    }
    if (!$("save").hidden && !$("save").disabled)
      await ctx.saving.saveFile().catch((error) => ctx.view.notice(error.message));
  }
  if (message.MessageId === "UI_Close") {
    if (ctx.state.embedded) ctx.transport.notifyParent("closeRequested");
    else await ctx.library.goHome();
  }
  if (
    message.MessageId === "Session_Closed" ||
    message.MessageId === "App_Error"
  ) {
    ctx.messages.handleConnectionError();
  }

}

function showRedoHint(ctx) {
  const tip = $("redo-tip");
  const shared = ctx.state.views.filter(person => person.ReadOnly === false).length > 1;
  tip.textContent = shared
    ? ctx.label("No safe redo available. The document may have changed.", "没有可安全重做的操作，文稿可能已有新修改。")
    : ctx.label("Nothing to redo.", "当前没有可重做的操作。");
  tip.hidden = false;
  clearTimeout(ctx.state.redoTimer);
  ctx.state.redoTimer = setTimeout(() => { tip.hidden = true; }, 3600);
}

function renderIdleNotice(ctx, { state, remaining, error }) {
  const paused = state === "paused";
  const pending = state === "saving" || state === "disconnecting";
  const blocked = state === "blocked";
  const show = paused || pending || blocked || state === "warning";
  $("idle-notice").hidden = !show;
  $("idle-notice").classList.toggle("idle-cover", paused || pending);
  $("editor").inert = pending;
  $("idle-action").disabled = state === "disconnecting";
  $("idle-action").textContent = paused
    ? ctx.label("Continue editing", "继续编辑")
    : blocked
      ? ctx.label("Retry save", "重试保存")
      : ctx.label("Keep editing", "继续编辑");
  const minutes = Math.max(1, Math.ceil(remaining / 60));
  $("idle-text").textContent = paused
    ? ctx.label(
        "Connection paused to free capacity. Your saved document is safe.",
        "连接已暂停并释放，已保存的文稿仍然保留。",
      )
    : blocked
      ? ctx.label(
          "Could not confirm saving. Your editor stays open. ",
          "保存未确认，已保留编辑器。",
        ) + error
      : pending
        ? ctx.label(
            "Saving before pausing the connection…",
            "正在保存并暂停连接…",
          )
        : ctx.label(
            `Connection will pause in ${minutes} min due to inactivity.`,
            `长时间未操作，连接将在 ${minutes} 分钟后暂停。`,
          );
  if (pending) $("idle-action").focus({ preventScroll: true });
  if (paused) {
    if (ctx.state.pendingSave) {
      clearTimeout(ctx.state.pendingSave.timer);
      ctx.state.pendingSave.resolve();
      ctx.state.pendingSave = null;
    }
    ctx.session.disposeEditor(true);
    $("loading-overlay").hidden = true;
    ctx.state.dirty = ctx.state.unconfirmed = false;
    ctx.view.controls();
    ctx.transport.notifyParent("paused");
  }
}
