import { $ } from "../ui.js";

export function populateConnections(ctx, data) {
  ctx.state.storageConnections = data.storageConnections;
  ctx.state.activeStorageId = data.activeStorageId;
  ctx.state.storageConfig = data.storage;
  ctx.state.migratable = data.migratable;
  const select = $("storage-connection");
  select.replaceChildren();
  let previous = 0;
  for (const connection of data.storageConnections) {
    const option = document.createElement("option");
    option.value = connection.id;
    const label = connection.id === data.activeStorageId ? "当前" : `旧连接 ${++previous}`;
    option.textContent = `${label} · ${connection.bucket}`;
    select.append(option);
  }
  $("storage-connections").hidden = previous === 0;
  restoreCurrent(ctx);
}

export function selectedConnection(ctx) {
  return ctx.state.storageConnections?.find(
    (item) => item.id === $("storage-connection").value,
  );
}

export function updateOperation(ctx) {
  const updating = $("storage-operation").value === "update";
  const connection = selectedConnection(ctx);
  const changing = !updating && !$("storage-cancel").hidden;
  const nas = $("storage-operation").value === "nas";
  $("storage-config-title").textContent = nas ? "网络存储" : changing ? "更换存储"
    : updating && connection?.id !== ctx.state.activeStorageId ? "旧存储" : "当前存储";
  for (const field of ["bucket", "prefix"])
    $(`storage-${field}`).disabled = updating;
  $("storage-save").disabled = updating && !connection;
  $("storage-save").textContent = changing && !nas ? "保存并切换" : "保存";
  $("storage-impact").hidden = !changing || nas;
  const local = $("storage-provider").value === "local";
  $("storage-save").hidden = local && !changing;
  $("storage-browser").hidden = nas || local || changing;
  $("storage-migration-section").hidden = changing || ctx.state.migratable === 0 ||
    (updating && connection?.id !== ctx.state.activeStorageId);
  $("storage-error").hidden = true;
  if (updating && connection) fillConnection(connection);
  ctx.settings.storageProviderChanged();
  ctx.storage.reset();
}

function fillConnection(connection) {
  for (const [id, key] of Object.entries({
    provider: "provider", endpoint: "endpoint", bucket: "bucket",
    prefix: "prefix", region: "region", "access-key": "accessKeyId",
  })) $(`storage-${id}`).value = connection[key];
  $("storage-temp").value = connection.tempFolder ?? ".nexus_office";
  $("storage-path-style").checked = connection.pathStyle;
  $("storage-cname").checked = connection.cname;
  $("storage-secret").value = "";
  $("storage-secret").placeholder = "留空不修改";
}

function restoreCurrent(ctx) {
  $("storage-connection").value = ctx.state.activeStorageId || "";
  $("storage-operation").value = ctx.state.activeStorageId ? "update" : "switch";
  $("storage-change").hidden = !ctx.state.activeStorageId;
  $("storage-cancel").hidden = true;
  $("storage-connections").open = false;
  $("storage-advanced").open = false;
  fillConnection(ctx.state.storageConfig);
  updateOperation(ctx);
}

export function bindConnections(ctx) {
  $("storage-connection").onchange = () => {
    $("storage-operation").value = "update";
    $("storage-change").hidden = false;
    $("storage-cancel").hidden = false;
    updateOperation(ctx);
  };
  function change(provider) {
    const nas = ["smb", "nfs", "webdav"].includes(provider);
    $("storage-operation").value = nas ? "nas" : "switch";
    $("storage-change").hidden = true;
    $("storage-cancel").hidden = false;
    $("storage-connections").open = false;
    fillConnection({provider, endpoint: "", bucket: "", prefix: "nexus-ppt",
      region: "", accessKeyId: "", pathStyle: true, cname: false});
    $("storage-secret").placeholder = "";
    updateOperation(ctx);
  }
  $("storage-change").onclick = () => change(ctx.state.storageConfig.provider);
  $("storage-provider").onchange = () => {
    const provider = $("storage-provider").value;
    if (provider === ctx.state.storageConfig.provider) restoreCurrent(ctx);
    else change(provider);
  };
  $("storage-cancel").onclick = () => {
    restoreCurrent(ctx);
    ctx.settings.showSettingsTab();
  };
}
