import { $, json } from "../ui.js";
import { populateConnections, selectedConnection } from "./storage-connection.js";
function showSettingsTab(ctx) {
  const selected = ["keys", "storage", "database", "general", "status", "audit"].includes(
    location.hash.slice(1),
  )
    ? location.hash.slice(1)
    : "status";
  if (ctx.state.token) {
    const tab = document.querySelector(`[data-settings-tab="${selected}"]`);
    document.title = `${tab.textContent.trim()} · nexus office`;
  }
  [
    ["keys", "client-manager"],
    ["storage", "storage-settings"],
    ["general", "general-settings"],
    ["database", "database-settings"],
    ["status", "status-panel"],
    ["audit", "audit-panel"],
  ].forEach(([name, id]) => ($(id).hidden = name !== selected));
  if (ctx.state.token && !$("settings-shell").hidden)
    ctx.operations.open(selected);
  if (
    selected === "storage" &&
    ctx.state.token &&
    !$("settings-shell").hidden &&
    ["s3", "aliyun"].includes($("storage-provider").value)
  ) {
    ctx.storage
      .connect(storagePayload(ctx))
      .catch((error) => ctx.view.notice(error.message, true));
  }
  document
    .querySelectorAll("[data-settings-tab]")
    .forEach((button) =>
      button.setAttribute(
        "aria-current",
        button.dataset.settingsTab === selected ? "page" : "false",
      ),
    );
}

function storageProviderChanged(ctx) {
  const provider = $("storage-provider").value;
  $("storage-temp-label").hidden = provider === "local";
  $("storage-temp").hidden = $("storage-temp").disabled = provider === "local";
  const object = provider === "s3" || provider === "aliyun";
  $("object-storage-fields").hidden = $("object-storage-fields").disabled = !object;
  ctx.nas?.show($("storage-operation").value === "nas" ? provider : null);
  $("storage-test").hidden = provider === "local";
  $("storage-path-style-label").hidden = provider !== "s3";
  $("storage-cname-label").hidden = provider !== "aliyun";
  ["endpoint", "bucket", "access-key"].forEach(
    (id) => ($(`storage-${id}`).required = object),
  );
  $("storage-secret").required = object && $("storage-change").hidden;
  $("storage-region").required = provider === "aliyun";
  if (provider === "aliyun" && !$("storage-region").value) $("storage-advanced").open = true;
  $("storage-region").placeholder =
    provider === "aliyun" ? "cn-hangzhou" : "us-east-1（默认）";
}

async function refreshSettings(ctx) {
  const data = await ctx.session.api("/admin/settings");
  ctx.database.load(data.database);
  const fields = {
    endpoint: "endpoint",
    bucket: "bucket",
    region: "region",
    "access-key": "accessKeyId",
    prefix: "prefix",
  };
  $("storage-provider").value = data.storage.provider;
  Object.entries(fields).forEach(
    ([id, key]) => ($(`storage-${id}`).value = data.storage[key]),
  );
  $("storage-secret").value = "";
  $("storage-secret").placeholder = data.storage.secretConfigured
    ? "留空保留现有密钥"
    : "";
  $("storage-path-style").checked = data.storage.pathStyle;
  $("storage-cname").checked = data.storage.cname;
  $("general-upload-limit").value = data.general.maxUploadMB;
  $("general-grant-minutes").value = data.general.grantMinutes;
  $("general-admin-hours").value = data.general.adminSessionHours;
  $("general-history").value = data.general.versionRetention;
  $("general-trash-days").value = data.general.trashRetentionDays;
  $("general-audit-days").value = data.general.auditRetentionDays;
  $("general-connections").value = data.general.maxConnections;
  $("general-documents").value = data.general.maxDocuments;
  $("general-document-sessions").value = data.general.maxDocumentSessions;
  storageSummary(ctx, data);
  populateConnections(ctx, data);
  ctx.storage.reset();
  if (
    location.hash === "#storage" &&
    !$("settings-shell").hidden &&
    data.storage.provider !== "local"
  )
    ctx.storage
      .connect(storagePayload(ctx))
      .catch((error) => ctx.view.notice(error.message, true));
}

function storagePayload(ctx) {
  return {
    provider: $("storage-provider").value,
    endpoint: $("storage-endpoint").value.trim(),
    bucket: $("storage-bucket").value.trim(),
    region: $("storage-region").value.trim(),
    accessKeyId: $("storage-access-key").value.trim(),
    secretAccessKey: $("storage-secret").value,
    prefix: $("storage-prefix").value.trim(),
    tempFolder: $("storage-temp").disabled ? "" : $("storage-temp").value.trim(),
    pathStyle: $("storage-path-style").checked,
    cname: $("storage-cname").checked,
  };
}

async function storageAction(ctx, test, folder) {
  const form = $("storage-form");
  if (form.inert || !form.reportValidity()) return;
  form.inert = true;
  $("storage-error").hidden = true;
  $("storage-save").disabled = true;
  $("storage-test").disabled = true;
  for (const id of ["storage-change", "storage-cancel", "storage-connection"]) $(id).disabled = true;
  try {
    if ($("storage-operation").value === "nas") {
      await ctx.nas.submit(test, folder);
      return;
    }
    const updating = $("storage-operation").value === "update";
    const connection = selectedConnection(ctx);
    if (updating && !connection) throw new Error("请选择存储连接。");
    const payload = storagePayload(ctx);
    if (updating) payload.expectedRevision = connection.revision;
    const path = updating
      ? `/admin/settings/storage/connections/${connection.id}${test ? "/test" : ""}`
      : `/admin/settings/storage${test ? "/test" : ""}`;
    await ctx.session.api(
      path,
      json(payload, updating && !test ? "PUT" : "POST"),
    );
    ctx.view.notice(test ? "连接校验通过。" : updating
      ? "已保存。"
      : "已切换存储，已有文件可另行迁移。");
    if (!test) await ctx.settings.refreshSettings();
    else if (!updating && $("storage-provider").value !== "local") {
      $("storage-browser").hidden = false;
      await ctx.storage.connect(storagePayload(ctx));
    }
  } catch (error) {
    ctx.view.showError("storage-error", error);
  } finally {
    form.inert = false;
    $("storage-save").disabled = $("storage-operation").value === "nas" && ctx.nas.needsFolder;
    $("storage-test").disabled = false;
    for (const id of ["storage-change", "storage-cancel", "storage-connection"]) $(id).disabled = false;
  }
}

function storageSummary(ctx, data) {
  const { storage, nas, migratable } = data;
  const temp = (config) => config.tempFolder ? " · 临时文件夹 " + config.tempFolder : "";
  const name = storage.provider === "s3" ? "S3" : "阿里云 OSS";
  $("managed-location").textContent = storage.provider === "local" ? "本地存储"
    : name + " · " + [storage.bucket, storage.prefix].filter(Boolean).join("/") + temp(storage);
  $("nas-location").textContent = nas ? nas.protocol.toUpperCase() + " · " + (nas.folder || "/") + temp(nas) : "未连接";
  if (nas?.personalOnly) $("nas-location").textContent = nas.protocol.toUpperCase() + " · 个人账号登录";
  $("open-nas").hidden = !nas || !!nas.personalOnly;
  ctx.state.migratable = migratable;
  $("storage-counts").textContent = migratable + " 份文稿待迁移（含历史版本和回收站）";
  if (!migratable) $("storage-migration-section").hidden = true;
}

async function refreshStorageCounts(ctx) {
  const data = await ctx.session.api("/admin/settings");
  storageSummary(ctx, data);
}

export function createController(ctx) {
  return {
    showSettingsTab: showSettingsTab.bind(null, ctx),
    storageProviderChanged: storageProviderChanged.bind(null, ctx),
    refreshSettings: refreshSettings.bind(null, ctx),
    storageAction: storageAction.bind(null, ctx),
    refreshStorageCounts: refreshStorageCounts.bind(null, ctx),
  };
}
