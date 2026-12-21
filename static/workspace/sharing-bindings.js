import { $, json, randomId } from "../ui.js";
export function bindInvite(ctx) {
  $("invite").onclick = async () => {
    $("invite-mode").value = ctx.state.current?.canEdit === false ? "view" : "edit";
    $("invite-download").checked = $("invite-mode").value === "edit";
    $("create-invite").textContent = "复制邀请链接";
    $("invite-result").hidden = true;
    $("invite-error").hidden = true;
    $("participant-name").value = "";
    $("collaboration-dialog").showModal();
    try {
      await ctx.sharing.renderGrants();
    } catch (error) {
      $("invite-error").textContent = error.message;
      $("invite-error").hidden = false;
    }
  };
}

export function bindInviteForm(ctx) {
  let timer;
  const reset = () => {
    clearTimeout(timer);
    $("invite-result").hidden = true;
    $("create-invite").textContent = "复制邀请链接";
  };
  $("collaboration-dialog").addEventListener("close", reset);
  $("invite-form").oninput = reset;
  $("invite-mode").onchange = () => { $("invite-download").checked = $("invite-mode").value === "edit"; };
  $("invite-form").onsubmit = async (event) => {
    event.preventDefault();
    $("create-invite").disabled = true;
    $("invite-error").hidden = true;
    try {
      const name = $("participant-name").value.trim();
      const file = ctx.state.current.id;
      const grant = await ctx.transport.api(
        `/files/${ctx.state.current.id}/grants`,
        json({
          mode: $("invite-mode").value,
          userId: randomId(),
          displayName: name || "访客",
          parentOrigin: location.origin,
          allowDownload: $("invite-download").checked,
        }),
        ctx.state.workspaceAuth,
      );
      if (!$("collaboration-dialog").open || ctx.state.current?.id !== file) return;
      $("invite-url").value = grant.url + (name ? "" : "&guest=1");
      $("invite-result").dataset.grant = grant.id;
      $("invite-result").hidden = false;
      $("copy-invite").textContent = "复制";
      $("copy-invite").click();
      $("create-invite").textContent = "创建新邀请";
      clearTimeout(timer);
      timer = setTimeout(() => {
        $("invite-result").hidden = true;
        $("create-invite").textContent = "重新生成并复制";
        ctx.sharing.renderGrants().catch(() => {});
      }, grant.ticketExpiresIn * 1000);
      await ctx.sharing.renderGrants();
    } catch (error) {
      $("invite-error").textContent = error.message;
      $("invite-error").hidden = false;
    } finally {
      $("create-invite").disabled = false;
    }
  };
}

export function bindCopyInvite(ctx) {
  $("copy-invite").onclick = async () => {
    try {
      await navigator.clipboard.writeText($("invite-url").value);
      $("copy-invite").textContent = "已复制";
    } catch {
      $("invite-url").select();
      $("copy-invite").textContent = "请手动复制";
    }
  };
}
