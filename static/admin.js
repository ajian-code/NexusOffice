import { bindNasSettings } from "./nas.js";
import { databaseForm } from "./admin/database.js";
import { createOperations } from "./operations/index.js";
import { bindConnections } from "./admin/storage-connection.js";
import { createStorageBrowser } from "./storage-browser/index.js";
import { initializeToken, initializeErrors } from "./admin/initialization.js";
import {
  bindGeneralForm,
  bindStorageMigrate,
  bindStorageTest,
  bindStorageForm,
} from "./admin/settings-bindings.js";
import {
  bindHashchange,
  bindSettingsTabs,
  bindDialogClose,
  bindAdminLogout,
  bindAdminLoginForm,
} from "./admin/bindings.js";
import {
  bindClientConfirmDialog,
  bindKeyDialog,
  bindKeySaved,
  bindCopyKey,
  bindClientForm,
  bindNewClient,
} from "./admin/client-bindings.js";
import { createController as createView } from "./admin/view.js";
import { createController as createClients } from "./admin/clients.js";
import { createController as createSettings } from "./admin/settings.js";
import { createController as createSession } from "./admin/session.js";
const ctx = { state: {} };
ctx.view = createView(ctx);
ctx.clients = createClients(ctx);
ctx.settings = createSettings(ctx);
ctx.session = createSession(ctx);
ctx.database = databaseForm(ctx);
ctx.state.storageKey = "presentation:workspace";
ctx.state.token = sessionStorage.getItem(ctx.state.storageKey) || "";
ctx.state.clients = [];
ctx.state.editing = null;
ctx.state.pendingAction = null;
initializeErrors(ctx);
ctx.nas = bindNasSettings(ctx);
ctx.operations = createOperations({
  api: ctx.session.api,
  notice: ctx.view.notice,
});
bindAdminLoginForm(ctx);
bindAdminLogout(ctx);
bindNewClient(ctx);
document.getElementById("client-filter").oninput = ctx.clients.render;
document.getElementById("client-state").onchange = ctx.clients.render;
bindClientForm(ctx);
bindCopyKey(ctx);
bindKeySaved(ctx);
bindKeyDialog(ctx);
bindClientConfirmDialog(ctx);
bindDialogClose(ctx);
bindSettingsTabs(ctx);
bindHashchange(ctx);
bindStorageForm(ctx);
bindStorageTest(ctx);
bindStorageMigrate(ctx);
bindGeneralForm(ctx);
ctx.storage = createStorageBrowser({
  api: ctx.session.api,
  errors: ctx.state.errors,
  getToken: () => ctx.state.token,
  onDelete: ctx.settings.refreshStorageCounts,
});
bindConnections(ctx);
initializeToken(ctx);
