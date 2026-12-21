import { switchWorkspaceMode } from "./view-mode.js";
import { downloadBlob } from "../ui.js";
import { $, readJson } from "../ui.js";

export function bindModeSwitch(ctx) {
  for (const nextMode of ["view", "edit"]) {
    $(nextMode).onclick = () => {
      if (nextMode === (ctx.state.viewMode ?? ctx.state.mode) || $(nextMode).disabled) return;
      if (ctx.state.embedded) {
        if (ctx.state.hostModeSwitch ?? ctx.state.embedOptions.get("hostModeSwitch") === "1")
          ctx.transport.notifyParent("modeRequested", { requestedMode: nextMode });
        return;
      }
      const change = ctx.state.mode === "edit" && !ctx.state.dirty && !ctx.state.unconfirmed
        ? switchWorkspaceMode(ctx, nextMode)
        : ctx.session.openFile(ctx.state.current, nextMode);
      change.catch((error) => ctx.view.notice(error.message));
    };
  }
}

export function bindRetry(ctx) {
  $("retry").onclick = () =>
    ctx.session
      .openFile(ctx.state.current, ctx.state.mode)
      .catch((error) => ctx.view.notice(error.message));
}

export function bindSave(ctx) {
  const save = $("save");
  // Keep the native selection and keyboard focus inside the nested editor.
  save.onmousedown = (event) => {
    if (event.button === 0 && document.activeElement === $("editor")) event.preventDefault();
  };
  save.onclick = () => {
    if (ctx.state.loaded && document.activeElement !== $("editor")) ctx.transport.post("Nexus_Focus");
    void ctx.saving.saveFile().catch((error) => ctx.view.notice(error.message));
  };
  window.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey ||
        !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "s") return;
    if (!ctx.state.current || document.querySelector("dialog[open]") ||
        event.target.closest?.("input, textarea, select, [contenteditable], [role='textbox']")) return;
    event.preventDefault();
    if (!event.repeat && !save.disabled && !save.hidden) save.click();
  });
}

export function bindBack(ctx) {
  $("back").onclick = () => {
    $("workspace").classList.add("library-visible");
  };
}

export function initializeActionLabels(ctx) {
  $("mode-switch").setAttribute("aria-label", ctx.label("Document mode", "文稿模式"));
  for (const [id, en, zh] of [
    ["download", "Download", "下载"],
    ["save", "Save", "保存"],
    ["view", "Preview", "预览"],
    ["edit", "Edit", "编辑"],
  ]) {
    const button = $(id);
    const text = document.createElement("span");
    text.className = "action-label";
    text.textContent = ctx.label(en, zh);
    button.replaceChildren(button.querySelector("svg"));
    if (id === "view" || id === "edit") button.append(text);
    button.setAttribute("aria-label", ctx.label(en, zh));
    button.title = ctx.label(en, zh);
  }
}

export function bindDownload(ctx) {
  if (!ctx.state.embedded) {
    const menu = $("file-menu").querySelector(".menu");
    menu.prepend($("download"));
    $("download").className = "";
    menu.insertBefore($("back"), $("delete"));
    $("back").className = "";
    $("back").textContent = $("back").title = "切换文档";
    $("back").setAttribute("aria-label", "切换文档");
    menu.addEventListener("click", () => { $("file-menu").open = false; });
  }
  $("download").onclick = () => ctx.library.download();
}

export function bindOriginal(ctx) {
  $("original").onclick = () => ctx.library.download(true);
}

export function bindRecoveryDownload(ctx) {
  $("recovery-text").textContent = ctx.label(
    "Unconfirmed recovery copies are kept for 7 days. Reopening loads the last saved version. Download the copy and compare it with the original before merging; charts and formulas may be incomplete.",
    "有尚未确认的恢复副本，保留 7 天。重新打开会加载最近已保存版本。副本的图表或公式可能不完整，请下载后与原件核对合并。",
  );
  $("recovery-download").textContent = ctx.label("Download recovery copy", "下载恢复副本");
  $("recovery-download").onclick = async () => {
    try {
      const version = $("recovery-version")?.value;
      const query = version ? "?version=" + encodeURIComponent(version) : "";
      const response = await fetch("/api/v1/embed/recovery/download" + query, {
        headers: { Authorization: `Bearer ${ctx.state.auth}` },
      });
      if (!response.ok) {
        const result = await readJson(response);
        throw new Error(
          ctx.state.errors[result.error] ||
            "Recovery download failed. Try again.",
        );
      }
      downloadBlob(
        await response.blob(),
        `recovered-${ctx.state.current.name}`,
      );
    } catch (error) {
      ctx.view.notice(error.message);
    }
  };
}

export function bindDelete(ctx) {
  $("delete").onclick = () => {
    $("file-menu").open = false;
    $("delete-description").textContent =
      `「${ctx.state.current.name}」${ctx.state.dirty ? "存在未保存的修改。" : ""}`;
    $("delete-effect").textContent =
      ctx.state.current.source === "external"
        ? "记录移入回收站，原文件保留；授权撤销。"
        : "移入回收站后，已有授权将撤销。";
    $("delete-dialog").returnValue = "cancel";
    $("delete-dialog").showModal();
  };
}

export function bindDeleteDialog(ctx) {
  $("delete-dialog").addEventListener("close", async () => {
    if ($("delete-dialog").returnValue !== "delete" || ctx.state.busy) return;
    const file = ctx.state.current;
    try {
      if (ctx.state.mode === "edit" && !(await ctx.session.close())) return;
      ctx.state.busy = true;
      ctx.view.controls();
      await ctx.transport.api(
        `/files/${file.id}`,
        { method: "DELETE" },
        ctx.state.workspaceAuth,
      );
      if (ctx.state.current) ctx.session.documentDeleted();
      $("loading-overlay").hidden = true;
      await ctx.library.refreshFiles();
    } catch (error) {
      ctx.view.notice(error.message);
    } finally {
      ctx.state.busy = false;
      ctx.view.controls();
    }
  });
}

export function bindActivityTracking(ctx) {
  for (const type of ["pointerdown", "keydown", "wheel"])
    document.addEventListener(
      type,
      (event) => {
        if (event.isTrusted && !event.target.closest("#idle-notice"))
          ctx.idle.active();
      },
      { capture: true, passive: true },
    );
}

export function bindDialogClose(ctx) {
  document
    .querySelectorAll(".close-dialog")
    .forEach(
      (button) =>
        (button.onclick = () => button.closest("dialog").close()),
    );
}

export function startContextPolling(ctx) {
  setInterval(ctx.polling.refreshEditorContext, 5000);
}

export function startWorkspace(ctx) {
  ctx.startup.start();
}

export function startIdleTimer(ctx) {
  setInterval(() => ctx.idle.tick(), 1000);
}
