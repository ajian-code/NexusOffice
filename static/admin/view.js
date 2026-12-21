import { $ } from "../ui.js";
function showError(ctx, id, error) {
  $(id).textContent = error.message;
  $(id).hidden = false;
}

function notice(ctx, message = "", error = false) {
  $("admin-notice").textContent = message;
  $("admin-notice").hidden = !message;
  $("admin-notice").classList.toggle("error", error);
}

function loginScreen(ctx, message = "") {
  document.title = $("admin-login-form").dataset.nasLogin ? "nexus office · NAS 登录" : "nexus office · 管理员登录";
  $("settings-shell").hidden = true;
  $("client-manager").hidden = true;
  $("admin-login").hidden = false;
  $("admin-account").hidden = true;
  $("admin-logout").hidden = true;
  $("workspace-link").hidden = true;
  $("admin-login-error").textContent = message;
  $("admin-login-error").hidden = !message;
}

function button(ctx, label, action, danger = false) {
  const element = document.createElement("button");
  element.className = `text-button${danger ? " danger" : ""}`;
  const icon = {
    设置: "settings-2",
    "轮换 Key": "key-round",
    停用: "shield-check",
    启用: "link",
  }[label];
  if (icon)
    element.innerHTML = `<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#${icon}"></use></svg>`;
  element.append(document.createTextNode(label));
  element.onclick = action;
  return element;
}

export function createController(ctx) {
  return {
    showError: showError.bind(null, ctx),
    notice: notice.bind(null, ctx),
    loginScreen: loginScreen.bind(null, ctx),
    button: button.bind(null, ctx),
  };
}
