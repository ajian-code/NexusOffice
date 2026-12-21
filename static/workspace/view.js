import { $ } from "../ui.js";
function notice(ctx, message = "", kind = "error") {
  $("notice").dataset.kind = kind;
  $("notice").textContent = message;
  $("notice").hidden = !message;
  if (message) $("workspace").classList.remove("library-visible");
}

function recoveryControls(ctx) {
  $("recovery-notice").hidden =
    !ctx.state.context?.recovery || ctx.state.mode !== "edit";
  $("recovery-download").hidden = !ctx.state.context?.allowDownload;
  const select = $("recovery-version");
  const copies = ctx.state.context?.recoveryVersions || [];
  if (select) {
    select.hidden = copies.length < 2;
    const previous = select.value;
    select.replaceChildren(...copies.map((copy, i) =>
      new Option(`#${copies.length - i} · ${new Date(copy.createdAt * 1000).toLocaleString()}`, copy.id)));
    if (copies.some(copy => copy.id === previous)) select.value = previous;
  }
}

function controls(ctx) {
  const viewMode = ctx.state.viewMode ?? ctx.state.mode;
  businessAccess(ctx);
  $("workspace-navigation").hidden = ctx.state.embedded || !!ctx.state.current;
  $("toolbar").hidden = !ctx.state.current;
  $("document-browser").hidden = ctx.state.embedded || !!ctx.state.current;
  if (!ctx.state.embedded && ctx.state.current) {
    const ext = ctx.state.current.name.split(".").pop().toLowerCase();
    $("editor-app").textContent = { docx: "W", xlsx: "X", pptx: "P" }[ext];
    $("toolbar").dataset.format = ext;
  }
  $("history").hidden = ctx.state.current?.source !== "managed";
  $("filename").textContent = ctx.state.current?.name || "";
  $("filename").title = ctx.state.current?.name || "";
  saveStatus(ctx, viewMode);
  recoveryControls(ctx);
  $("view").setAttribute("aria-pressed", String(viewMode === "view"));
  $("edit").setAttribute("aria-pressed", String(viewMode === "edit"));
  $("save").hidden = viewMode !== "edit" || ctx.idle.state === "paused";
  const hostModeSwitch = ctx.state.embedded &&
    (ctx.state.hostModeSwitch ?? ctx.state.embedOptions.get("hostModeSwitch") === "1");
  $("mode-switch").hidden = ctx.state.embedded && !hostModeSwitch;
  $("mode-switch").classList.toggle("host-mode-switch", hostModeSwitch);
  $("share").hidden = ctx.state.embedded || !["managed", "nas"].includes(ctx.state.current?.source);
  $("invite").hidden = ctx.state.nasOnly || ctx.state.embedded || ctx.state.current?.source === "external";
  $("file-menu").hidden = ctx.state.embedded || (ctx.state.current?.source === "nas" && ctx.idle.state === "paused");
  $("download").hidden =
    ctx.idle.state === "paused" ||
    (ctx.state.embedded && !ctx.state.context?.allowDownload);
  ["view", "edit", "save", "invite", "share", "download"].forEach(
    (id) =>
      ($(id).disabled =
        !ctx.state.loaded ||
        ctx.state.opening ||
        ctx.state.busy ||
        !!ctx.state.pendingSave || !!ctx.state.viewModeRequest),
  );
  // The host owns mode changes; switching the view cannot elevate this grant.
  if (!hostModeSwitch && ctx.state.current?.canEdit === false) $("edit").disabled = true;
  if (ctx.state.editorWritable === false) $("save").disabled = true;
  const localCopy = ctx.state.editorDisconnected && ctx.state.unconfirmed && ctx.state.context?.allowDownload;
  if (localCopy) $("download").disabled = false;
  const download = localCopy ? ctx.label("Download local copy", "下载本地副本") : ctx.label("Download", "下载");
  $("download").title = download;
  $("download").setAttribute("aria-label", download);
  if (!ctx.state.embedded) workspaceActions(ctx, download);
  $("invite-mode").querySelector("option[value=edit]").disabled =
    ctx.state.current?.canEdit === false || ctx.state.current?.source === "external";
  [
    "group-back",
    "upload",
    "logout",
    "delete",
    "original",
    "rename",
  ].forEach(
    (id) =>
      ($(id).disabled =
        ctx.state.opening || ctx.state.busy || !!ctx.state.pendingSave || !!ctx.state.viewModeRequest),
  );
  $("document-browser").inert = ctx.state.busy || ctx.state.opening;
  $("library").inert = ctx.state.busy || ctx.state.opening || !!ctx.state.pendingSave;
  $("history").disabled = !ctx.state.workspaceAuth || !!ctx.state.pendingSave;
  $("files")
    .querySelectorAll("button")
    .forEach(
      (button) =>
        (button.disabled =
          ctx.state.opening ||
          ctx.state.busy ||
          !!ctx.state.pendingSave ||
          !!button.dataset.deleted),
    );
}

function workspaceActions(ctx, download) {
  const file = ctx.state.current;
  const nas = file?.source === "nas";
  $("download").textContent = download;
  $("back").hidden = ctx.state.section === "nas" || !(ctx.state.files?.length > 1);
  $("original").hidden = nas || file?.source === "external";
  $("rename").hidden = $("delete").hidden = nas;
  const title = $("filename");
  title.tabIndex = nas ? -1 : 0;
  title.title = nas ? file.name : (file?.name || "") + " · 重命名";
  title.setAttribute("role", nas ? "heading" : "button");
}

function savedText(ctx) {
  const target = ctx.state.context?.savedTo;
  const where = { nas: " NAS", local: "本地", object: "对象存储", external: "业务系统" }[target];
  const time = new Date(ctx.state.current.savedAt * 1000).toLocaleTimeString();
  return ctx.label("Saved · " + time, (where ? "已保存到" + where : "已保存") + " · " + time);
}

function saveStatus(ctx, viewMode) {
  $("save-status").textContent =
    ctx.idle.state === "paused"
      ? ctx.label("Paused", "已暂停")
      : ctx.state.editorDisconnected
        ? ctx.label("Disconnected", "连接中断")
        : viewMode === "edit" && ctx.state.editorWritable === false
          ? ctx.label("Editing unavailable", "编辑暂不可用")
          : ctx.state.pendingSave
            ? ctx.label("Saving…", "保存中…")
            : ctx.state.dirty || ctx.state.unconfirmed
              ? ctx.label("Unsaved", "未保存")
              : viewMode === "view"
                ? ctx.label("View only", "只读预览")
                : ctx.state.current?.saveCount
                  ? savedText(ctx)
                  : globalThis.crypto?.subtle ? "" : ctx.label("Online save only", "仅在线保存");
  $("save-status").hidden = !$("save-status").textContent || (!!ctx.state.context?.shared && !ctx.state.auth);
}

function businessAccess(ctx) {
  const externalWorkspace = !ctx.state.embedded && ctx.state.current?.source === "external";
  $("business-notice").hidden = !externalWorkspace;
  $("business-link").hidden = !externalWorkspace || !ctx.state.current?.businessUrl;
  if (ctx.state.current?.businessUrl) $("business-link").href = ctx.state.current.businessUrl;
  $("edit").hidden = externalWorkspace;
}

function participants(ctx) {
  // Views are editor connections. Merge tabs by identity, preserving edit access.
  const unique = new Map();
  for (const view of ctx.state.views) {
    const readOnly =
      view.IsCurrentView && ctx.state.editorWritable !== null
        ? !ctx.state.editorWritable
        : view.ReadOnly;
    const person = unique.get(view.UserId);
    unique.set(view.UserId, {
      ...view,
      ReadOnly: person
        ? person.ReadOnly === false || readOnly === false
          ? false
          : person.ReadOnly === true && readOnly === true
            ? true
            : null
        : readOnly,
    });
  }
  const people = [...unique.values()].sort((a, b) =>
    a.UserId.localeCompare(b.UserId),
  );
  const signature = JSON.stringify(
    people.map(({ UserId, UserName, ReadOnly, Away }) => [
      UserId,
      UserName,
      ReadOnly,
      Away,
    ]),
  );
  if (signature === ctx.state.participantsSignature) return;
  ctx.state.participantsSignature = signature;
  const trigger = $("participants");
  trigger.replaceChildren();
  trigger.hidden = people.length === 0;
  if (!people.length) $("participants-panel").hidePopover();
  const title = ctx.label(
    `${people.length} people online`,
    `在线成员 · ${people.length}`,
  );
  trigger.setAttribute("aria-label", title);
  $("participants-title").textContent = title;
  $("participants-list").replaceChildren();

  people.slice(0, 3).forEach((person) => trigger.append(avatar(person)));
  if (people.length > 3) {
    const extra = document.createElement("span");
    extra.className = "avatar";
    extra.textContent = `+${people.length - 3}`;
    trigger.append(extra);
  }
  for (const person of people) {
    const row = document.createElement("li");
    const name = document.createElement("span");
    name.className = "participant-name";
    name.textContent = person.UserName;
    const role = document.createElement("small");
    role.textContent = person.Away
      ? ctx.label("Away", "暂离")
      : person.ReadOnly === true
        ? ctx.label("Viewing", "正在查看")
        : person.ReadOnly === false
          ? ctx.label("Editing", "正在编辑")
          : ctx.label("Online", "在线");
    row.append(avatar(person), name, role);
    $("participants-list").append(row);
  }
}

export function createController(ctx) {
  return {
    notice: notice.bind(null, ctx),
    controls: controls.bind(null, ctx),
    participants: participants.bind(null, ctx),
  };
}

function avatar(person) {
  const element = document.createElement("span");
  element.className = "avatar";
  element.setAttribute("aria-hidden", "true");
  const name = person.UserName.trim();
  const words = name.split(/\s+/u);
  element.textContent = (
    words.length > 1
      ? Array.from(words[0])[0] + Array.from(words.at(-1))[0]
      : Array.from(name).slice(0, 1).join("")
  ).toLocaleUpperCase();
  let hash = 0;
  for (const char of person.UserId)
    hash = (hash * 31 + char.codePointAt(0)) | 0;
  element.dataset.color = Math.abs(hash) % 4;
  return element;
}
