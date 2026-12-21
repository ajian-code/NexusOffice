import { $, json } from "../ui.js";
export function bindDialogClose(ctx) {
  document
    .querySelectorAll(".close-dialog")
    .forEach(
      (element) =>
        (element.onclick = () => element.closest("dialog").close()),
    );
}

export function bindAdminLoginForm(ctx) {
  const toggle = $("password-toggle");
  const password = $("admin-password");
  const showPassword = (visible) => {
    password.type = visible ? "text" : "password";
    toggle.setAttribute("aria-pressed", String(visible));
  };
  toggle.onclick = () => showPassword(password.type === "password");
  $("admin-login-form").onsubmit = async (event) => {
    event.preventDefault();
    $("admin-login-submit").disabled = true;
    $("admin-login-error").hidden = true;
    try {
      const result = await ctx.session.api(
        $("admin-login-form").dataset.nasLogin ? "/auth/nas" : "/admin/login",
        json({
          username: $("admin-id").value.trim(),
          password: $("admin-password").value,
        }),
      );
      ctx.state.token = result.token;
      sessionStorage.setItem(ctx.state.storageKey, ctx.state.token);
      sessionStorage.removeItem("office:nas:directory");
      if (result.nasOnly) sessionStorage.removeItem("presentation:tenant");
      else sessionStorage.setItem("presentation:tenant", result.clientId);
      password.value = "";
      showPassword(false);
      await ctx.session.startManager();
    } catch (error) {
      ctx.view.showError("admin-login-error", error);
    } finally {
      $("admin-login-submit").disabled = false;
    }
  };
}

export function bindSettingsTabs(ctx) {
  document.querySelectorAll("[data-settings-tab]").forEach(
    (button) =>
      (button.onclick = () => {
        ctx.view.notice();
        if (location.hash === "#" + button.dataset.settingsTab) ctx.settings.showSettingsTab();
        else location.hash = button.dataset.settingsTab;
      }),
  );
}

export function bindHashchange(ctx) {
  window.addEventListener("hashchange", ctx.settings.showSettingsTab);
}

export function bindAdminLogout(ctx) {
  $("admin-logout").onclick = async () => {
    try {
      await ctx.storage.close();
      await ctx.session.api("/auth/logout", { method: "DELETE" });
      ctx.state.token = "";
      sessionStorage.removeItem(ctx.state.storageKey);
      sessionStorage.removeItem("presentation:tenant");
      ctx.state.clients = [];
      $("client-list").replaceChildren();
      ctx.view.loginScreen();
    } catch (error) {
      ctx.view.notice(error.message, true);
    }
  };
}
