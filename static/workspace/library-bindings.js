import { $ } from "../ui.js";
export function bindHomeLink(ctx) {
  $("group-back").onclick = () => ctx.library.goHome();
  if (ctx.state.embedded && window.parent !== window) {
    $("editor-home").target = "_blank";
    return;
  }
  $("home-link").onclick = $("editor-home").onclick = async (event) => {
    if (!ctx.state.current || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    const home = event.currentTarget.href;
    try {
      if (await ctx.session.close()) location.assign(home);
    } catch (error) {
      ctx.view.notice(error.message);
    }
  };
}

export function bindWorkspaceNavigation() {
  $("workspace-navigation").onclick = () =>
    $("workspace").classList.add("library-visible");
  const dismiss = () => $("workspace").classList.remove("library-visible");
  $("dismiss-library").onclick = dismiss;
  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k" &&
        !event.altKey && !event.shiftKey && !event.isComposing && !$("document-browser").hidden &&
        !document.querySelector("dialog[open]")) {
      event.preventDefault();
      const field = $("nas-search") || $("document-search");
      field.focus();
      field.select();
    }
    if (event.key === "Escape") {
      dismiss();
      const menu = document.querySelector(".document-actions details[open]");
      if (menu) {
        menu.open = false;
        menu.querySelector("summary").focus();
      }
    }
  });
  document.addEventListener("click", (event) => {
    const menu = document.querySelector(".document-actions details[open]");
    if (menu && !menu.contains(event.target)) menu.open = false;
  });
}

export function bindRename(ctx) {
  const title = $("filename");
  title.onclick = () => {
    if (!$("rename").hidden && !$("rename").disabled && !ctx.state.embedded)
      $("rename").click();
  };
  title.onkeydown = event => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      title.click();
    }
  };
  $("rename").onclick = () => {
    $("file-menu").open = false;
    ctx.documents.rename(ctx.state.current);
  };
}

export function bindHistory(ctx) {
  $("history").onclick = () => {
    $("file-menu").open = false;
    ctx.documents.showHistory(ctx.state.current);
  };
}

export function bindLogout(ctx) {
  $("logout").onclick = async () => {
    try {
      if (!(await ctx.session.close())) return;
      await ctx.transport.api(
        "/auth/logout",
        { method: "DELETE" },
        ctx.state.workspaceAuth,
      );
      ctx.state.auth = ctx.state.workspaceAuth = "";
      sessionStorage.removeItem(ctx.state.storageKey);
      sessionStorage.removeItem("office:nas:directory");
      location.replace("/");
    } catch (error) {
      ctx.view.notice(error.message);
    }
  };
}

export function bindUpload() {
  $("upload").onclick = () => $("file-input").click();
}

export function bindFileInput(ctx) {
  $("file-input").onchange = (event) => {
    const file = event.target.files[0];
    if (!file) return;
    const ext = ctx.state.format;
    if (!/\.(docx|xlsx|pptx)$/i.test(file.name) ||
        (ext && !file.name.toLowerCase().endsWith("." + ext))) {
      ctx.view.notice(ext ? "请上传 ." + ext + " 文件。" : ctx.state.errors.UNSUPPORTED_FORMAT);
      event.target.value = "";
      return;
    }
    return upload(ctx, file);
  };
  for (const button of document.querySelectorAll("[data-create]"))
    button.onclick = () => upload(ctx, null, button.dataset);
}

async function upload(ctx, file, template) {
  if (ctx.state.busy || ctx.state.current) return;
  ctx.state.busy = true;
  ctx.view.controls();
  ctx.view.notice();
  try {
    let name = file?.name;
    if (template) {
      const { create, title } = template;
      name = title + "." + create;
      let index = 1;
      while (ctx.state.files.some((item) => item.name === name))
        name = title + " (" + ++index + ")." + create;
      const response = await fetch("/static/blank/empty." + create);
      if (!response.ok) throw new Error("无法加载空白模板，请重试。");
      file = await response.blob();
    } else {
      await ctx.library.refreshUploadLimit();
    }
    if (file.size > ctx.state.maxUploadBytes)
      throw new Error(ctx.state.errors.FILE_TOO_LARGE);
    const form = new FormData();
    form.append("file", file, name);
    const result = await ctx.transport.api(
      "/files",
      { method: "POST", body: form },
      ctx.state.workspaceAuth,
    );
    $("caller-search").value = "";
    ctx.documents.reset(false, ctx.state.section === "home" ? "" : result.clientId);
    await ctx.library.refreshFiles();
    ctx.state.busy = false;
    await ctx.session.openFile(result, result.canEdit === false ? "view" : "edit");
  } catch (error) {
    ctx.view.notice(error.message);
  } finally {
    ctx.state.busy = false;
    ctx.view.controls();
    $("file-input").value = "";
  }
}
