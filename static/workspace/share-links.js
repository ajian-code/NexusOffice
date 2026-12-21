import { $, formatDateTime, json, textElement } from "../ui.js";

function message(id, text = "") {
  $(id).textContent = text;
  $(id).hidden = !text;
}

function explain(ctx) {
  const nas = $("share-audience").value === "nas";
  const limited = !nas && ctx.state.nasOnly;
  const duration = $("share-duration");
  for (const option of duration.options) {
    if (option.value === "") option.hidden = !$("share-audience").disabled;
    else option.hidden = limited && !["3600", "0"].includes(option.value);
    if (option.value === "0") option.textContent = limited ? "本次登录期间" : "永久有效";
  }
  if (duration.selectedOptions[0]?.hidden) duration.value = limited ? "0" : "604800";
  const audience = nas ? "仅 NAS 用户" : "无需登录";
  $("share-summary").textContent = audience + " · " + duration.selectedOptions[0].textContent;
  message("share-hint", nas
    ? (ctx.state.current.source === "nas"
      ? "接收者需登录 NAS，实际权限还受本人对原文件的权限限制。"
      : "接收者须用有效的 NAS 账号登录。")
    : (limited ? "访客使用你的权限访问此文件。你退出 NAS 或登录到期后，链接失效。"
      : "无需登录即可访问。请仅将链接发给可信任的人。"));
}

function edit(ctx, link) {
  $("share-form").reset();
  $("share-options").open = false;
  $("share-form").dataset.id = link?.id || "";
  $("share-audience").disabled = !!link;
  $("share-audience").value = link?.audience || ($("share-audience").options[0].disabled ? "anyone" : "nas");
  $("share-duration").value = link ? "" : "604800";
  $("share-form").elements.mode.value = link?.mode || "view";
  $("share-download").checked = !!link?.allowDownload;
  $("share-copy").checked = !!link?.allowCopy;
  $("share-protect").checked = !!link?.requiresPassword;
  $("share-password").placeholder = link?.requiresPassword ? "留空保留原提取码" : "输入提取码";
  $("share-protect").onchange = () => {
    $("share-password").hidden = !$("share-protect").checked;
    $("share-password").required = $("share-protect").checked && !link?.requiresPassword;
  };
  $("share-protect").onchange();
  $("share-warning").hidden = $("share-cancel").hidden = !link;
  $("share-create").textContent = link ? "保存修改" : "复制链接";
  $("share-url").hidden = true;
  message("share-error");
  message("share-status");
  explain(ctx);
}

async function copy(link) {
  $("share-url").hidden = true;
  try {
    await navigator.clipboard.writeText(link.url);
    message("share-status", link.mode === "edit" ? "可编辑链接已复制" : "只读链接已复制");
  } catch {
    $("share-url").value = link.url;
    $("share-url").hidden = false;
    $("share-url").select();
    message("share-status", "请手动复制下方链接");
  }
}

function render(ctx, links, remove) {
  const list = $("share-list");
  list.replaceChildren();
  $("share-management").hidden = !links.length;
  for (const link of links) {
    const row = textElement("div", "", "share-item");
    const title = [
      link.audience === "nas" ? "仅 NAS 用户" : "任何人",
      link.mode === "view" ? "仅查看" : "可编辑",
      link.requiresPassword && "有提取码",
    ];
    const details = [
      link.expiresAt ? formatDateTime(link.expiresAt * 1000) + " 到期" : "永久有效",
      link.allowDownload && "可下载", link.allowCopy && "可复制",
    ];
    const info = textElement("div", "");
    info.append(textElement("strong", title.filter(Boolean).join(" · ")),
      textElement("small", details.filter(Boolean).join(" · ")));
    row.append(info);
    for (const [label, action] of [
      ["复制", () => copy(link)],
      ["修改", () => { edit(ctx, link); $("share-form").querySelector(":checked").focus(); }],
      ["撤销", () => remove(link)],
    ]) {
      const button = textElement("button", label, label === "撤销" ? "text-button danger" : "text-button");
      button.onclick = action;
      row.append(button);
    }
    list.append(row);
  }
}

export function bindShares(ctx) {
  const dialog = $("share-dialog");
  const form = $("share-form");
  $("share-audience").onchange = () => {
    $("share-duration").value = "604800";
    explain(ctx);
  };
  $("share-duration").onchange = () => explain(ctx);
  $("share-password").oninvalid = () => { $("share-options").open = true; };
  $("share-cancel").onclick = () => edit(ctx);
  dialog.onclose = () => {
    $("share-management").open = false;
    form.reset();
    $("share-url").value = "";
    $("share-list").replaceChildren();
  };
  $("share").onclick = async () => {
    const file = ctx.state.current;
    const path = "/files/" + file.id + "/shares";
    const api = (url, options) => ctx.transport.api(path + url, options, ctx.state.workspaceAuth);
    const refresh = async () => {
      const data = await api("");
      $("share-edit").disabled = !data.canEdit;
      $("share-audience").options[0].disabled = !data.nasEnabled;
      edit(ctx);
      render(ctx, data.links, remove);
      form.hidden = false;
    };
    const run = async action => {
      form.inert = $("share-list").inert = true;
      message("share-error");
      try { await action(); }
      catch (error) { message("share-status"); message("share-error", error.message); }
      finally { form.inert = $("share-list").inert = false; }
    };
    const remove = link => {
      if (!window.confirm("撤销后，通过此链接加入的成员将失去访问权限。确定撤销？")) return;
      run(async () => {
        await api("/" + link.id, { method: "DELETE" });
        await refresh();
        message("share-status", "链接已撤销");
      });
    };
    form.onsubmit = event => {
      event.preventDefault();
      run(async () => {
        const id = form.dataset.id;
        const policy = {
          audience: $("share-audience").value, mode: form.elements.mode.value,
          duration: $("share-duration").value === "" ? null : Number($("share-duration").value),
          allowDownload: $("share-download").checked, allowCopy: $("share-copy").checked,
          password: $("share-protect").checked ? $("share-password").value || null : "",
        };
        const link = await api(id ? "/" + id : "", json(policy, id ? "PUT" : "POST"));
        await refresh();
        if (id) message("share-status", "权限已更新，链接地址不变");
        else await copy(link);
      });
    };
    form.hidden = true;
    $("share-management").hidden = true;
    $("share-url").hidden = true;
    message("share-status", "正在加载…");
    message("share-file", file.name);
    dialog.showModal();
    await run(refresh);
  };
}

export async function joinShare(ctx) {
  const token = location.hash.slice(1);
  const api = ctx.transport.api;
  $("join-dialog").oncancel = event => event.preventDefault();
  $("join-dialog").showModal();
  try {
    if (!/^[\w-]{43}$/.test(token)) throw new Error("分享链接不完整，请重新复制。");
    const info = await api("/shares/info", json({ token }), "");
    const nas = info.audience === "nas";
    let auth = nas && sessionStorage.getItem("presentation:workspace");
    const account = auth && await api("/auth/session", {}, auth).catch(() => null);
    if (!account?.nasOnly) auth = "";
    $("join-guest").hidden = nas;
    $("join-nas").hidden = !nas || !!auth;
    $("join-account").required = $("join-password").required = !$("join-nas").hidden;
    $("join-protected").hidden = !info.requiresPassword;
    $("join-code").required = info.requiresPassword;
    $("join-form").hidden = false;
    const access = nas ? (auth ? "以 " + account.username + " 的身份访问" : "请使用 NAS 账号登录") : "访客访问";
    const mode = info.mode === "view" ? "仅查看" : nas ? "可编辑，受本人权限限制" : "可编辑";
    message("join-hint", access + " · " + mode);
    $("join-form").onsubmit = async event => {
      event.preventDefault();
      $("join-open").disabled = true;
      message("join-error");
      try {
        if (nas && !auth) {
          const login = await api("/auth/nas", json({
            username: $("join-account").value, password: $("join-password").value,
          }), "");
          auth = login.token;
          $("join-password").value = "";
          $("join-nas").hidden = true;
          $("join-account").required = $("join-password").required = false;
          message("join-hint", "以 " + $("join-account").value + " 的身份访问 · " + mode);
        }
        const result = await api("/shares/open", json({
          token, password: $("join-code").value, displayName: $("join-name").value.trim(),
        }), auth);
        location.replace("/embed/" + result.grantId + "#ticket=" + result.ticket);
      } catch (error) {
        message("join-error", error.message);
        $("join-open").disabled = false;
      }
    };
  } catch (error) {
    message("join-hint");
    message("join-error", error.message);
  }
}
