import { $, json, formatDateTime } from "../ui.js";

function renderClients(ctx) {
  $("client-count").textContent = ctx.state.clients.length;
  $("client-list").replaceChildren();
  const query = $("client-filter").value.trim().toLowerCase();
  const state = $("client-state").value;
  const clients = ctx.state.clients.filter(client =>
    (!state || client.enabled === (state === "on")) &&
    [client.id, client.name, ...client.origins].some(value => value.toLowerCase().includes(query)));
  $("client-empty").hidden = clients.length > 0;
  clients.forEach((client) => {
    const row = document.createElement("article");
    row.className = "client-row";
    const mark = document.createElement("span");
    mark.className = "client-mark";
    mark.textContent = Array.from(client.name)[0].toUpperCase();
    mark.setAttribute("aria-hidden", "true");
    const identity = document.createElement("div");
    identity.className = "client-identity";
    const name = document.createElement("strong");
    name.textContent = client.name;
    if (client.isAdmin && client.name !== "服务工作台") {
      const badge = document.createElement("span");
      badge.className = "admin-badge";
      badge.textContent = "服务工作台";
      name.append(badge);
    }
    const id = document.createElement("code");
    id.textContent = client.id;
    identity.append(name, id);
    if (!client.isAdmin) {
      const link = document.createElement("a");
      link.href = "/docs?client=" + encodeURIComponent(client.id) + "#quickstart";
      link.textContent = "接入示例 ↗";
      identity.append(link);
    }
    const origins = document.createElement("div");
    origins.className = "client-origins";
    (client.origins.length ? client.origins : ["仅服务工作台"]).forEach(
      (value) => {
        const item = document.createElement("span");
        item.className = "client-origin";
        item.textContent = value;
        origins.append(item);
      },
    );
    const status = document.createElement("div");
    status.className = "client-status";
    const badge = document.createElement("span");
    badge.className = `status-badge${client.enabled ? "" : " disabled"}`;
    badge.textContent = client.enabled ? "已启用" : "已停用";
    const date = document.createElement("small");
    date.textContent = formatDateTime(client.keyUpdatedAt * 1000);
    status.append(badge, date);
    const actions = document.createElement("div");
    actions.className = "client-actions";
    actions.append(
      ctx.view.button("设置", () => ctx.clients.openSettings(client)),
      ctx.view.button("轮换 Key", () => confirmAction(ctx, client, "rotate")),
    );
    if (!client.isAdmin)
      actions.append(
        ctx.view.button(
          client.enabled ? "停用" : "启用",
          () =>
            client.enabled
              ? confirmAction(ctx, client, "disable")
              : enableClient(ctx, client),
          client.enabled,
        ),
      );
    row.append(mark, identity, origins, status, actions);
    $("client-list").append(row);
  });
}

async function refreshClients(ctx) {
  const data = await ctx.session.api("/admin/clients");
  ctx.state.clients = data.clients;
  renderClients(ctx);
  ctx.operations.clients(ctx.state.clients);
}

function openSettings(ctx, client = null) {
  ctx.state.editing = client;
  $("client-form").reset();
  $("client-form-error").hidden = true;
  $("client-dialog-title").textContent = client
    ? "API Key 设置"
    : "创建 API Key";
  $("new-client-name").value = client?.name || "";
  $("new-client-id").value = client?.id || "";
  $("new-client-id").readOnly = !!client;
  $("client-id-help").hidden = !!client;
  $("client-origins").value = client?.origins.join("\n") || "";
  $("client-file-origins").value = client?.fileOrigins.join("\n") || "";
  $("client-access-warning").hidden = !client;
  $("client-max-files").value = client?.maxFiles ?? 0;
  $("client-max-storage").value = client?.maxStorageMB ?? 0;
  $("client-max-sessions").value = client?.maxSessions ?? 0;
  $("client-rate").value = client?.requestsPerMinute ?? 600;
  $("client-submit").textContent = client ? "保存设置" : "创建并生成 Key";
  $("client-dialog").showModal();
  $("new-client-name").focus();
}

function showKey(ctx, result) {
  $("client-filter").value = $("client-state").value = "";
  $("issued-name").textContent = result.client.name;
  $("issued-client").textContent = result.client.id;
  $("issued-key").value = result.apiKey;
  $("copy-key").textContent = "复制凭据";
  $("key-dialog").showModal();
}

function confirmAction(ctx, client, action) {
  ctx.state.pendingAction = { client, action };
  $("client-confirm-error").hidden = true;
  $("client-confirm-title").textContent =
    action === "rotate" ? "轮换 Key？" : "停用来源应用？";
  $("client-confirm-description").textContent =
    action === "rotate"
      ? `「${client.name}」：旧 Key 与授权将失效。先保存修改，再更新后端 Key。`
      : `「${client.name}」：授权将撤销，文件保留。请先保存修改。`;
  $("client-confirm-submit").textContent =
    action === "rotate" ? "轮换 Key" : "停用来源应用";
  $("client-confirm-dialog").showModal();
}

async function enableClient(ctx, client) {
  $("client-list")
    .querySelectorAll("button")
    .forEach((element) => (element.disabled = true));
  try {
    await ctx.session.api(
      `/admin/clients/${client.id}`,
      json(
        { name: client.name, origins: client.origins, enabled: true },
        "PATCH",
      ),
    );
    ctx.view.notice("已启用，请重新获取链接。");
    await ctx.clients.refreshClients();
  } catch (error) {
    ctx.view.notice(error.message, true);
  } finally {
    $("client-list")
      .querySelectorAll("button")
      .forEach((element) => (element.disabled = false));
  }
}

export function createController(ctx) {
  return {
    render: renderClients.bind(null, ctx),
    refreshClients: refreshClients.bind(null, ctx),
    openSettings: openSettings.bind(null, ctx),
    showKey: showKey.bind(null, ctx),
  };
}
