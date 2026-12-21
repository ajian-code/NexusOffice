import { $, json } from "../ui.js";
export function bindCopyKey(ctx) {
  $("copy-key").onclick = async () => {
    try {
      await navigator.clipboard.writeText(
        `Client ID: ${$("issued-client").textContent}\nAPI Key: ${$("issued-key").value}`,
      );
      $("copy-key").textContent = "已复制";
    } catch {
      $("issued-key").focus();
      $("issued-key").select();
      $("copy-key").textContent = "复制失败，请手动复制";
    }
  };
}

export function bindKeySaved(ctx) {
  $("key-saved").onclick = () => $("key-dialog").close();
}

export function bindKeyDialog(ctx) {
  $("key-dialog").addEventListener("close", () => {
    $("issued-key").value = "";
    $("issued-client").textContent = "";
    $("issued-name").textContent = "";
  });
}

export function bindClientConfirmDialog(ctx) {
  $("client-confirm-dialog").querySelector("form").onsubmit = async (event) => {
    if (event.submitter?.value !== "confirm") return;
    event.preventDefault();
    $("client-confirm-submit").disabled = true;
    $("client-confirm-error").hidden = true;
    const { client, action } = ctx.state.pendingAction;
    try {
      const result =
        action === "rotate"
          ? await ctx.session.api(`/admin/clients/${client.id}/rotate-key`, {
              method: "POST",
            })
          : await ctx.session.api(
              `/admin/clients/${client.id}`,
              json(
                { name: client.name, origins: client.origins, enabled: false },
                "PATCH",
              ),
            );
      $("client-confirm-dialog").close();
      if (action === "rotate") ctx.clients.showKey(result);
      ctx.view.notice(
        action === "rotate" ? "Key 已轮换。" : "已停用，文件保留。",
      );
      await ctx.clients.refreshClients();
    } catch (error) {
      $("client-confirm-dialog").open
        ? ctx.view.showError("client-confirm-error", error)
        : ctx.view.notice(error.message, true);
    } finally {
      $("client-confirm-submit").disabled = false;
    }
  };
}

export function bindNewClient(ctx) {
  $("new-client").onclick = () => ctx.clients.openSettings();
}

export function bindClientForm(ctx) {
  $("client-form").onsubmit = async (event) => {
    event.preventDefault();
    $("client-submit").disabled = true;
    $("client-form-error").hidden = true;
    const addresses = (id) =>
      $(id)
        .value.split(/\r?\n/)
        .map((value) => value.trim())
        .filter(Boolean);
    const body = {
      name: $("new-client-name").value.trim(),
      origins: addresses("client-origins"),
      fileOrigins: addresses("client-file-origins"),
      maxFiles: Number($("client-max-files").value),
      maxStorageMB: Number($("client-max-storage").value),
      maxSessions: Number($("client-max-sessions").value),
      requestsPerMinute: Number($("client-rate").value),
    };
    try {
      let result;
      if (ctx.state.editing)
        result = await ctx.session.api(
          `/admin/clients/${ctx.state.editing.id}`,
          json({ ...body, enabled: ctx.state.editing.enabled }, "PATCH"),
        );
      else
        result = await ctx.session.api(
          "/admin/clients",
          json({
            ...body,
            clientId: $("new-client-id").value.trim(),
          }),
        );
      $("client-dialog").close();
      if (!ctx.state.editing) ctx.clients.showKey(result);
      ctx.view.notice(ctx.state.editing ? "已保存。" : "来源应用已创建。");
      await ctx.clients.refreshClients();
    } catch (error) {
      $("client-dialog").open
        ? ctx.view.showError("client-form-error", error)
        : ctx.view.notice(error.message, true);
    } finally {
      $("client-submit").disabled = false;
    }
  };
}
