import { requestJson, $ } from "../ui.js";

function api(ctx, path, options = {}, token = ctx.state.token) {
  return requestJson(path, options, token, ctx.state.errors);
}

async function startManager(ctx) {
  document.title = "nexus office · 设置";
  const session = await ctx.session.api("/auth/session");
  if (session.nasOnly) {
    location.replace("/workspace/nas");
    return;
  }
  if (!session.isAdmin)
    throw Object.assign(new Error(ctx.state.errors.ADMIN_REQUIRED), {
      code: "ADMIN_REQUIRED",
    });
  if (location.pathname === "/") {
    const section = new URLSearchParams(location.search).get("section");
    const target = ["word", "excel", "powerpoint", "files", "trash", "nas"].includes(section);
    location.replace(target ? "/workspace/" + section : "/workspace");
    return;
  }
  await ctx.clients.refreshClients();
  await ctx.settings.refreshSettings();
  $("admin-account").textContent = session.username;
  $("admin-account").hidden = false;
  $("workspace-link").hidden = false;
  $("admin-login").hidden = true;
  $("client-manager").hidden = false;
  $("admin-logout").hidden = false;
  $("settings-shell").hidden = false;
  ctx.settings.showSettingsTab();
}

export function createController(ctx) {
  return {
    api: api.bind(null, ctx),
    startManager: startManager.bind(null, ctx),
  };
}
