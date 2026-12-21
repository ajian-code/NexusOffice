import { bindNasShortcuts } from "./nas-shortcuts.js";
import { createNasList } from "./nas-list.js";
import { bindNasActions } from "./nas-actions.js";
import { $, json } from "./ui.js";

const endpoint = "/admin/nas";
const errors = {
  NAS_EXISTS: "已有同名文件，请换个名称。",
  NAS_PERSONAL_ONLY: "请退出管理员账号，使用 NAS 登录。",
  NAS_AUTH_UNSUPPORTED: "此存储不支持个人账号登录。",
  NAS_UPGRADE: "请运行 ./deploy.sh 更新服务后再连接。",
  TEMP_FOLDER_INVALID: "请填写单个文件夹名，不能包含路径或特殊字符。",
  TEMP_FOLDER_EXISTS: "文件夹已被占用，请改用新名称。",
  TEMP_FOLDER_MISSING: "临时文件夹已移动，请重新保存存储配置。",
  TEMP_FOLDER_DENIED: "无法创建临时文件夹，请检查写入权限或留空。",
  NAS_ADDRESS: "请检查服务器地址和端口。",
  NAS_SHARE: "请选择文件夹或填写导出路径。",
  NAS_LOGIN: "登录失败，请检查 NAS 账号和密码。",
  NAS_REFUSED: "NAS 拒绝连接，请检查 SMB 服务是否开启、端口是否正确。",
  NAS_TIMEOUT: "连接 NAS 超时，请检查网络和防火墙。",
  NAS_DNS: "找不到 NAS，请检查主机名或改用局域网 IP。",
  NAS_UNREACHABLE: "部署机器无法到达 NAS，请检查网络。",
  NAS_ENUMERATION: "无法列出共享文件夹，请检查 NAS 的共享浏览权限。",
  NAS_USERNAME: "请输入 NAS 账号。",
  NAS_PASSWORD: "请输入 NAS 密码。",
  NAS_PATH: "请检查目录和文件名。",
  NAS_SETUP: "请先在文件存储中配置 NAS 网络存储。",
  NAS_CERTIFICATE: "证书验证失败，请使用证书对应的域名及可信证书。",
  NAS_DENIED: "请检查账号和共享目录权限。NFS 还需授权部署机器的 IP。",
  NAS_MISSING: "文件或目录不存在，请刷新。",
  NAS_UNAVAILABLE: "无法访问 NAS，请检查服务器地址、端口和共享服务。",
  NAS_DIRECTORY_LIMIT: "目录过大，请直接配置子目录。",
  NAS_CHANGED: "NAS 连接已更换，请重新打开目录。",
  NAS_NO_ETAG: "NAS 未返回可靠的文件版本，已停止写入。",
  NAS_VERIFY_FAILED: "临时文件校验失败，原文件未替换。请检查 NAS 空间和连接。",
  NAS_CONFLICT: "NAS 文件已改变或锁定，未确认保存。请保留恢复副本并核对原文件。",
  FILE_IN_USE: "文件正在编辑，请保存并关闭后重试。",
};

function showProtocol(protocol, data = {}) {
  const nfs = protocol === "nfs";
  const dav = protocol === "webdav";
  $("storage-temp").value = data.tempFolder ?? ".nexus_office";
  $("nas-server").placeholder = dav ? "https://nas.example.com/dav/" : "192.168.1.100";
  $("nas-folder-label").hidden = !nfs;
  $("nas-folder").type = nfs ? "text" : "hidden";
  $("nas-folder").required = nfs;
  $("nas-password").required = !nfs && !data.share;
  for (const key of ["server", "username", "folder"])
    $("storage-form").elements.namedItem(key).value = data[key] || "";
  $("nas-password").value = "";
  $("nas-password").placeholder = data.share ? "留空沿用当前密码" : "";
  $("nas-picker").hidden = nfs || !data.folder;
  $("nas-selected").textContent = data.folder || "";
  $("nas-folders").replaceChildren();
  $("nas-parent").hidden = !data.folder || data.folder === "/";
  $("nas-result").textContent = "";
  $("nas-personal-label").hidden = nfs;
  $("nas-personal").checked = !nfs && (data.personalOnly ?? !data.share);
  personalFields(protocol);
}

function personalFields(protocol) {
  const own = $("nas-personal").checked;
  for (const id of ["nas-user", "nas-password"]) {
    const input = $(id);
    input.hidden = input.disabled = input.labels[0].hidden = own || protocol === "nfs";
  }
  $("storage-temp-label").hidden = $("storage-temp").hidden = $("storage-temp").disabled = own;
  $("storage-test").hidden = own;
  if (own) $("nas-picker").hidden = true;
  $("storage-save").disabled = !own && protocol !== "nfs" && !$("nas-folder").value;
}

function displayFolders(ctx, folder, names) {
  const list = $("nas-folders");
  $("nas-folder").value = folder;
  $("nas-picker").hidden = false;
  $("nas-selected").textContent = folder;
  $("nas-parent").hidden = !folder || folder === "/";
  list.replaceChildren(...names.map((name) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.setAttribute("aria-label", name);
    button.onclick = () => ctx.settings.storageAction(true,
      folder && folder !== "/" ? folder + "/" + name : name);
    return button;
  }));
  list.scrollTop = 0;
  if (!names.length)
    $("nas-result").textContent = folder ? "已到最后一级，可保存当前文件夹。" : "没有可访问的共享文件夹。";
}

export function bindNasSettings(ctx) {
  Object.assign(ctx.state.errors, errors);
  const fields = $("nas-fields");
  const result = $("nas-result");
  const api = ctx.session.api;
  let generation = 0;

  async function show(protocol) {
    const current = ++generation;
    fields.hidden = !protocol;
    fields.disabled = true;
    $("nas-password").value = "";
    if (!protocol) return;
    showProtocol(protocol);
    try {
      const saved = await api(endpoint);
      if (current !== generation) return;
      if (!saved.protocol && protocol !== "webdav") throw new Error(errors.NAS_UPGRADE);
      if (protocol === (saved.protocol || "webdav")) showProtocol(protocol, saved);
      fields.disabled = false;
    } catch (error) {
      if (current === generation) ctx.view.showError("storage-error", error);
    }
  }

  async function submit(test, folder) {
    if (fields.disabled) return;
    const protocol = $("storage-provider").value;
    const body = { protocol, ...Object.fromEntries(new FormData($("storage-form"))) };
    body.personalOnly = $("nas-personal").checked;
    body.tempFolder = body.tempFolder?.trim();
    result.textContent = "";
    if (test) {
      const checking = folder === undefined && !!body.folder;
      if (protocol !== "nfs" && !checking) body.folder = folder || "";
      if (checking) body.checkTemp = true;
      else delete body.tempFolder;
      result.textContent = "正在读取文件夹…";
      const names = await api(endpoint + "/test", json(body)).finally(() => {
        result.textContent = "";
      });
      if (protocol === "nfs") result.textContent = "目录可访问。";
      else displayFolders(ctx, body.folder || (protocol === "webdav" ? "/" : ""), names);
    } else {
      const saved = await api(endpoint, json(body, "PUT"));
      showProtocol(protocol, saved);
      $("storage-temp").value = saved.tempFolder || "";
      await ctx.settings.refreshStorageCounts();
      result.textContent = saved.personalOnly ? "已保存，请在首页使用 NAS 登录。" : "已保存，可从工作台打开原文件。";
    }
  }
  $("nas-parent").onclick = () => {
    const parent = $("nas-folder").value.split("/").slice(0, -1).join("/");
    ctx.settings.storageAction(true, parent);
  };
  fields.oninput = (event) => {
    if (event.target === $("nas-personal")) {
      $("nas-password").value = "";
      $("nas-password").required = !$("nas-personal").checked;
      $("nas-user").value = "";
    }
    result.textContent = "";
    $("storage-error").hidden = true;
    if ($("storage-provider").value !== "nfs") {
      $("nas-folder").value = "";
      $("nas-picker").hidden = true;
      personalFields($("storage-provider").value);
    }
  };
  return { show, submit, get needsFolder() { return !$("nas-personal").checked && !$("nas-folder").value; } };
}

function bindPath(load, directory) {
  const nav = $("nas-path"), field = $("nas-location"), back = $("nas-back"), forward = $("nas-forward");
  const trail = [];
  let cursor = -1, source;
  back.onclick = () => load(trail[cursor - 1], false, cursor - 1);
  forward.onclick = () => load(trail[cursor + 1], false, cursor + 1);
  $("nas-up").onclick = () => load(directory().path.split("/").slice(0, -1).join("/"));
  function edit() {
    field.value = "/" + directory().path;
    nav.hidden = true;
    field.hidden = false;
    field.focus();
    field.select();
  }
  nav.onclick = event => { if (event.target === nav) edit(); };
  field.onblur = () => { field.hidden = true; nav.hidden = false; };
  field.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === "Escape") field.blur();
    if (event.key === "Enter") {
      const next = field.value.trim().split(/[\\/]+/).filter(Boolean).join("/");
      field.blur();
      load(next);
    }
  };
  document.addEventListener("keydown", event => {
    if (event.altKey && event.code === "KeyD" && !$("document-browser").hidden &&
        !$("nas-browser").inert && !document.querySelector("dialog[open]")) {
      event.preventDefault();
      edit();
    }
  });

  return (root, position) => {
    const {path, share} = directory();
    if (source !== share) { source = share; trail.length = 0; cursor = -1; }
    if (position !== undefined) cursor = position;
    else if (trail[cursor] !== path) {
      trail.length = cursor + 1;
      cursor = trail.push(path) - 1;
    }
    back.disabled = cursor <= 0;
    forward.disabled = cursor >= trail.length - 1;
    const parts = path ? path.split("/") : [];
    const labels = [root === "NAS" && !path ? "NAS 文件" : root, ...parts];
    const more = document.createElement("select");
    more.setAttribute("aria-label", "选择上级目录");
    more.add(new Option("…", "", true, true));
    more.options[0].disabled = true;
    more.onchange = () => { load(more.value); more.selectedIndex = 0; };
    nav.replaceChildren();
    labels.forEach((name, index) => {
      const button = document.createElement("button");
      const target = parts.slice(0, index).join("/");
      button.textContent = name;
      button.title = target || name;
      if (index === parts.length) {
        button.setAttribute("aria-current", "page");
        button.title = "/" + path + " · 点击输入或复制路径";
        button.onclick = edit;
      } else {
        button.onclick = () => load(target);
        if (index) more.add(new Option(name, target));
      }
      nav.append(button);
      if (!index && parts.length > 1) nav.append(more);
    });
  };
}

export function bindNasBrowser(ctx) {
  Object.assign(ctx.state.errors, errors);
  if (ctx.state.embedded) return;
  const api = (suffix, options) => ctx.transport.api((ctx.state.nasOnly ? "/nas" : endpoint) + suffix, options, ctx.state.workspaceAuth);
  let opening = false;
  ctx.openNas = async ({ path, share }, mode) => {
    if (opening || ctx.state.busy || ctx.state.opening || ctx.state.pendingSave) return;
    opening = true;
    try {
      if (ctx.state.nasOnly)
        ctx.personalOpen = (nextMode) => api("/open", json({path, share, mode: nextMode || "edit"}));
      const file = ctx.state.nasOnly ? await ctx.personalOpen(mode) : await api("/open", json({ path, share }));
      if (ctx.state.nasOnly && ctx.state.section === "nas") {
        ctx.remember = id => { if (id === file.id) shortcuts.remember(path); };
      }
      await ctx.session.openFile(file, file.canEdit && mode !== "view" ? "edit" : "view");
    } finally { opening = false; }
  };
  if (ctx.state.section !== "nas") return;
  const search = $("nas-search"), list = $("nas-list"), message = $("nas-message");
  const browser = $("document-browser"), key = "office:nas:directory";
  let scroll = 0, generation = 0, manage = false, volumes = false;
  const directory = () => ({ path, share, manage, volumes });
  const showPath = bindPath(load, directory);
  const shortcuts = bindNasShortcuts(key, load, directory, open);
  let {path, share} = shortcuts;
  const actions = bindNasActions(ctx, api, directory, () => load(path));
  const render = createNasList(directory, actions, load, open);
  async function open(next, mode) {
    scroll = browser.scrollTop;
    $("nas-browser").inert = true;
    message.textContent = "正在打开…";
    try {
      await ctx.openNas({ path: next, share }, mode);
      message.textContent = "";
    } catch (error) {
      if (["NAS_MISSING", "NAS_DENIED"].includes(error.code)) shortcuts.forget(next);
      message.textContent = error.message;
    } finally { $("nas-browser").inert = false; }
  }
  async function load(next, returning = false, position) {
    const revision = ++generation;
    $("nas-create").inert = $("nas-table").inert = true;
    $("nas-up").disabled = search.disabled = list.inert = true;
    message.textContent = "正在读取文件夹…";
    try {
      const data = await api("/list?" + new URLSearchParams({ path: next, share }));
      if (revision !== generation) return;
      if (next !== path || share !== data.share) $("nas-dismiss").click();
      path = next;
      share = data.share;
      manage = !!data.manage;
      volumes = ctx.state.nasOnly && !path && !manage;
      $("nas-create").hidden = !manage;
      showPath(data.root, position);
      if (!returning) search.value = "";
      render(data.items, returning);
      shortcuts.render(ctx.state.nasOnly, data.items);
      browser.scrollTop = returning ? scroll : 0;
    } catch (error) {
      if (revision !== generation) return;
      if ((error.code === "NAS_CHANGED" && (share || next)) || (next && !$("nas-path").childElementCount)) {
        path = share = "";
        list.replaceChildren();
        return load("");
      }
      message.textContent = error.message;
    } finally {
      if (revision === generation) {
        $("nas-create").inert = $("nas-table").inert = false;
        search.disabled = list.inert = false;
        $("nas-up").disabled = !path;
      }
    }
  }
  $("nas-refresh").onclick = () => { scroll = browser.scrollTop; load(path, true); };
  ctx.loadNas = () => load(path,true);
}
