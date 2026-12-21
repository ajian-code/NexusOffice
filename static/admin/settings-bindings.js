import { $, json } from "../ui.js";
export function bindStorageForm(ctx) {
  $("storage-form").addEventListener("invalid", (event) => {
    const section = event.target.closest("details");
    if (section) section.open = true;
  }, true);
  $("storage-form").onsubmit = (event) => {
    event.preventDefault();
    ctx.settings.storageAction(false);
  };
}

export function bindStorageTest(ctx) {
  $("storage-test").onclick = () => ctx.settings.storageAction(true);
}

export function bindStorageMigrate(ctx) {
  $("storage-migrate").onclick = async () => {
    $("storage-migrate").disabled = true;
    ctx.view.notice("正在迁移…");
    try {
      const result = await ctx.session.api("/admin/settings/storage/migrate", {
        method: "POST",
      });
      await ctx.settings.refreshSettings();
      ctx.view.notice(`已迁移 ${result.movedObjects} 个文件，原文件保留。`);
    } catch (error) {
      ctx.view.notice(error.message, true);
    } finally {
      $("storage-migrate").disabled = false;
    }
  };
}

export function bindGeneralForm(ctx) {
  $("general-form").onsubmit = async (event) => {
    event.preventDefault();
    $("general-save").disabled = true;
    $("general-error").hidden = true;
    try {
      await ctx.session.api(
        "/admin/settings/general",
        json({
          maxUploadMB: Number($("general-upload-limit").value),
          grantMinutes: Number($("general-grant-minutes").value),
          adminSessionHours: Number($("general-admin-hours").value),
          versionRetention: Number($("general-history").value),
          trashRetentionDays: Number($("general-trash-days").value),
          auditRetentionDays: Number($("general-audit-days").value),
          maxConnections: Number($("general-connections").value),
          maxDocuments: Number($("general-documents").value),
          maxDocumentSessions: Number($("general-document-sessions").value),
        }),
      );
      ctx.view.notice("已保存。");
    } catch (error) {
      ctx.view.showError("general-error", error);
    } finally {
      $("general-save").disabled = false;
    }
  };
}
