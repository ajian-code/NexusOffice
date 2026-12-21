import { bindShares } from "./workspace/share-links.js";
import { bindNasBrowser } from "./nas.js";
import {
  startWorkspace,
  startContextPolling,
  bindDialogClose,
  bindDeleteDialog,
  bindDelete,
  bindRecoveryDownload,
  bindOriginal,
  bindDownload,
  initializeActionLabels,
  bindBack,
  bindSave,
  bindRetry,
  bindModeSwitch,
  startIdleTimer,
  bindActivityTracking,
} from "./workspace/bindings.js";
import {
  bindOnline,
  initializeViews,
  bindBeforeunload,
  bindPagehide,
  bindEditor,
  bindIdleAction,
  bindIdleNotice,
  bindParticipants,
} from "./workspace/session-bindings.js";
import {
  bindCopyInvite,
  bindInviteForm,
  bindInvite,
} from "./workspace/sharing-bindings.js";
import {
  bindFileInput,
  bindUpload,
  bindLogout,
  bindHistory,
  bindRename,
  bindWorkspaceNavigation,
  bindHomeLink,
} from "./workspace/library-bindings.js";
import {
  initializeDocumentBrowser,
  initializeErrors,
} from "./workspace/initialization.js";
import { createController as createView } from "./workspace/view.js";
import { createController as createTransport } from "./workspace/transport.js";
import { createController as createLibrary } from "./workspace/library.js";
import { createController as createSession } from "./workspace/session.js";
import { createController as createSaving } from "./workspace/saving.js";
import { createController as createMessages } from "./workspace/messages.js";
import { createController as createSharing } from "./workspace/sharing.js";
import { createController as createPolling } from "./workspace/polling.js";
import { createController as createStartup } from "./workspace/startup.js";
import { createController as createOpening } from "./workspace/opening.js";
const ctx = { state: {} };
ctx.view = createView(ctx);
ctx.transport = createTransport(ctx);
ctx.library = createLibrary(ctx);
ctx.session = createSession(ctx);
ctx.saving = createSaving(ctx);
ctx.messages = createMessages(ctx);
ctx.sharing = createSharing(ctx);
ctx.polling = createPolling(ctx);
ctx.startup = createStartup(ctx);
ctx.opening = createOpening(ctx);
bindParticipants(ctx);
ctx.state.embedded = location.pathname.startsWith("/embed/");
ctx.state.embedOptions = new URLSearchParams(location.search);
ctx.state.language = ctx.state.embedOptions.get("lang")?.startsWith("en")
  ? "en"
  : "zh";
ctx.label = (en, zh) => (ctx.state.language === "en" ? en : zh);
ctx.state.grantId = ctx.state.embedded
  ? location.pathname.split("/").pop()
  : null;
ctx.state.storageKey = ctx.state.embedded
  ? `presentation:${ctx.state.grantId}`
  : "presentation:workspace";
ctx.state.auth = sessionStorage.getItem(ctx.state.storageKey) || "";
ctx.state.workspaceAuth = ctx.state.embedded ? "" : ctx.state.auth;
ctx.state.current = null;
ctx.state.context = null;
ctx.state.files = [];
ctx.state.mode = "view";
ctx.state.credentialExpiresAt = 0;
ctx.state.warnedExpiry = 0;
ctx.state.renewAttemptAt = 0;
ctx.state.fileTotal = 0;
ctx.state.section = document.getElementById("workspace").dataset.section;
ctx.state.format = document.getElementById("workspace").dataset.format;
ctx.state.editorOrigin = "";
ctx.state.editorWritable = null;
ctx.state.loaded = false;
ctx.state.dirty = false;
ctx.state.opening = false;
ctx.state.busy = false;
ctx.state.openTimer = undefined;
ctx.state.pendingSave = undefined;
ctx.state.polling = false;
ctx.state.connectionFailed = false;
ctx.state.editorDisconnected = false;
ctx.state.maxUploadBytes = 30 * 1024 * 1024;
ctx.state.views = [];
ctx.state.modification = 0;
ctx.state.unconfirmed = false;
ctx.state.confirmedVersion = null;
ctx.state.ownsSession = false;
bindIdleNotice(ctx);
bindIdleAction(ctx);
bindActivityTracking(ctx);
startIdleTimer(ctx);
initializeErrors(ctx);
bindNasBrowser(ctx);
if (!ctx.state.embedded) await initializeDocumentBrowser(ctx);
ctx.state.participantsSignature = "";
bindEditor(ctx);
bindHomeLink(ctx);
bindWorkspaceNavigation(ctx);
bindRename(ctx);
bindHistory(ctx);
bindLogout(ctx);
bindUpload(ctx);
bindFileInput(ctx);
bindModeSwitch(ctx);
bindRetry(ctx);
bindSave(ctx);
bindBack(ctx);
initializeActionLabels(ctx);
bindDownload(ctx);
bindOriginal(ctx);
bindRecoveryDownload(ctx);
bindDelete(ctx);
bindDeleteDialog(ctx);
bindShares(ctx);
bindInvite(ctx);
bindInviteForm(ctx);
bindCopyInvite(ctx);
bindDialogClose(ctx);
bindBeforeunload(ctx);
bindPagehide(ctx);
initializeViews(ctx);
bindOnline(ctx);
startContextPolling(ctx);
startWorkspace(ctx);
