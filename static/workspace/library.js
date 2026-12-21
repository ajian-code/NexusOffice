import { downloadBlob } from "../ui.js";
import { $, documentSymbol, formatBytes, formatDateTime, readJson } from "../ui.js";

function renderFiles(ctx) {
  $("files").replaceChildren();
  $("file-count").textContent = ctx.state.fileTotal;
  ctx.state.files.forEach((file) => {
    const button = document.createElement("button");
    button.className = "file";
    button.dataset.deleted = file.deletedAt ? "true" : "";
    button.setAttribute(
      "aria-current",
      String(ctx.state.current?.id === file.id),
    );
    const icon = document.createElement("span");
    icon.className = "file-symbol";
    icon.setAttribute("aria-hidden", "true");
    documentSymbol(icon, file.name);
    const info = document.createElement("span");
    info.className = "file-info";
    const name = document.createElement("strong");
    name.textContent = file.name;
    name.title = file.name;
    const meta = document.createElement("small");
    meta.textContent = `${file.nas ? "NAS" : file.clientName || file.clientId} · ${formatBytes(file.size)}`;
    meta.title = `Client ID: ${file.clientId}`;
    const updated = document.createElement("small");
    updated.textContent = formatDateTime(file.savedAt * 1000);
    info.append(name, meta, updated);
    button.append(icon, info);
    button.onclick = () => {
      const mode = file.source !== "external" && file.canEdit ? "edit" : "view";
      const open = file.nas ? ctx.openNas(file.nas, mode) : ctx.session.openFile(file, mode);
      open.catch((error) => ctx.view.notice(error.message));
    };
    $("files").append(button);
  });
  ctx.view.controls();
}

async function refreshFiles(ctx) {
  if (ctx.loadNas) return ctx.state.current ? undefined : ctx.loadNas();
  await ctx.documents.load();
}

async function startWorkspace(ctx) {
  ctx.state.auth = ctx.state.workspaceAuth;
  const session = await ctx.transport.api(
    "/auth/session",
    {},
    ctx.state.workspaceAuth,
  );
  if (!session.isAdmin && !session.nasOnly) throw new Error("请重新登录。");
  ctx.state.nasOnly = !!session.nasOnly;
  if (session.nasOnly) {
    if (ctx.state.section !== "nas") {
      location.replace("/workspace/nas");
      return;
    }
    $("workspace").classList.add("nas-only");
    $("home-link").href = "/workspace/nas";
    $("home-link").onclick = null;
    $("logout").title = "退出 NAS 登录";
  } else {
    $("admin-link").hidden = false;
    await ctx.documents.clients();
  }
  if (ctx.state.section === "files" && ctx.state.embedOptions.has("source"))
    history.replaceState(null, "", location.pathname);
  $("workspace").hidden = false;
  if (!session.nasOnly) ctx.state.recentKey = "office:recent:" + session.username;
  ctx.view.controls();
  await ctx.library.refreshFiles();
  $("tenant-name").textContent = session.username;
  $("tenant-name").title = session.username;
  $("account-avatar").textContent = Array.from(
    session.username,
  )[0].toUpperCase();
}

async function goHome(ctx, trash = false, clientId) {
  if (ctx.state.opening || ctx.state.busy || ctx.state.pendingSave) return;
  try {
    if (!(await ctx.session.close())) return;
    if (clientId !== undefined) ctx.documents.reset(trash, clientId);
    ctx.view.notice();
    $("loading-overlay").hidden = true;
    ctx.view.controls();
    await ctx.library.refreshFiles();
    $("workspace").classList.remove("library-visible");
    ctx.view.controls();
  } catch (error) {
    ctx.view.notice(error.message);
  }
}

async function download(ctx, original = false) {
  if (ctx.state.busy || ctx.state.opening) return;
  if (!ctx.state.loaded) {
    if (!original && ctx.state.editorDisconnected && ctx.state.unconfirmed && ctx.state.context?.allowDownload) {
      try {
        const data = await ctx.transport.api("/embed/context");
        if (data.editorActive && data.allowDownload && data.grantId === ctx.state.context?.grantId &&
            ctx.state.editorDisconnected) {
          ctx.transport.post("Nexus_LocalCopy");
          ctx.view.notice("请确认下载的副本包含本地修改，再关闭页面。副本可能缺少其他人的更新。");
        }
      } catch (error) {
        ctx.view.notice(error.message);
      }
    }
    return;
  }
  ctx.state.busy = true;
  ctx.view.controls();
  ctx.view.notice();
  try {
    if (
      !original &&
      ctx.state.mode === "edit" &&
      ctx.state.editorWritable !== false
    )
      await ctx.saving.saveFile();
    const path = ctx.state.embedded || ctx.state.nasOnly
      ? "/embed/download"
      : `/files/${ctx.state.current.id}/download${original ? "?original=true" : ""}`;
    const response = await fetch(`/api/v1${path}`, {
      headers: {
        Authorization: `Bearer ${ctx.state.embedded || ctx.state.nasOnly ? ctx.state.auth : ctx.state.workspaceAuth}`,
      },
    });
    if (!response.ok) {
      const error = await readJson(response);
      throw new Error(ctx.state.errors[error.error] || "下载失败，请重试。");
    }
    downloadBlob(await response.blob(), ctx.state.current.name);
  } catch (error) {
    ctx.view.notice(error.message);
  } finally {
    ctx.state.busy = false;
    ctx.view.controls();
  }
}

async function refreshUploadLimit(ctx) {
  const config = await ctx.transport.api("/config", {}, "");
  ctx.state.maxUploadBytes = config.maxUploadBytes;
  const formats = ctx.state.format?.toUpperCase() || "DOCX / XLSX / PPTX";
  const limit = formats + " · 最大 " + ctx.state.maxUploadBytes / 1024 / 1024 + " MB";
  $("upload").title = limit;
  if ($("upload-limit")) $("upload-limit").textContent = limit;
}

export function createController(ctx) {
  return {
    renderFiles: renderFiles.bind(null, ctx),
    refreshFiles: refreshFiles.bind(null, ctx),
    startWorkspace: startWorkspace.bind(null, ctx),
    goHome: goHome.bind(null, ctx),
    download: download.bind(null, ctx),
    refreshUploadLimit: refreshUploadLimit.bind(null, ctx),
  };
}
