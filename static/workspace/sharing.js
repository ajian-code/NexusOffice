import { $ } from "../ui.js";
function removeRevokedViews(ctx, userId, grants) {
  if (grants.some((grant) => !grant.revoked && grant.userId === userId)) return;
  ctx.state.views.forEach((view) => {
    if (view.UserId === userId && Number.isInteger(Number(view.ViewId)))
      ctx.transport.post("Action_RemoveView", { ViewId: Number(view.ViewId) });
  });
}

async function renderGrants(ctx) {
  const current = ctx.state.current.id;
  const grants = await ctx.transport.api(
    `/files/${ctx.state.current.id}/grants`,
    {},
    ctx.state.workspaceAuth,
  );
  if (ctx.state.current?.id !== current) return [];
  $("grants").replaceChildren();
  grants
    .filter((grant) => !grant.revoked)
    .forEach((grant) => {
      const row = document.createElement("div");
      row.className = "grant-row";
      const name = document.createElement("span");
      name.textContent = grant.displayName;
      const meta = document.createElement("small");
      const status = { invited: "待加入", expired: "邀请已过期", online: "在线", left: "已离开" };
      const mode = grant.mode === "edit" ? "共同编辑" : "只读预览";
      const time = new Date(grant.expiresAt * 1000).toLocaleTimeString("zh-CN", {
        hour: "2-digit", minute: "2-digit",
      });
      meta.textContent = grant.status === "expired" ? status.expired :
        `${status[grant.status] || "已授权"} · ${mode} · ${time} 授权到期`;
      name.append(meta);
      const button = document.createElement("button");
      button.className = "text-button danger";
      button.textContent = "移除";
      button.onclick = async () => {
        button.disabled = true;
        button.textContent = "正在保存并移除…";
        $("invite-error").hidden = true;
        try {
          await ctx.transport.api(
            `/files/${ctx.state.current.id}/grants/${grant.id}`,
            { method: "DELETE" },
            ctx.state.workspaceAuth,
          );
          if ($("invite-result").dataset.grant === grant.id)
            $("invite-result").hidden = true;
          removeRevokedViews(
            ctx,
            grant.userId,
            await ctx.sharing.renderGrants(),
          );
        } catch (error) {
          $("invite-error").textContent = error.message;
          $("invite-error").hidden = false;
          button.textContent = "重试移除";
          button.disabled = false;
        }
      };
      // The current workspace authorization cannot be revoked from under its own editor.
      if (grant.id === ctx.state.context?.grantId) button.hidden = true;
      row.append(name, button);
      $("grants").append(row);
    });
  return grants;
}

export function createController(ctx) {
  return {
    renderGrants: renderGrants.bind(null, ctx),
  };
}
