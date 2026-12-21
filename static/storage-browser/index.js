import { createController as createNavigation } from "./navigation.js";
import { createController as createListing } from "./listing.js";
import { createController as createPreview } from "./preview.js";
import { createController as createDeletion } from "./deletion.js";
import { initializeState, bindViewSwitch } from "./initialization.js";
import {
  bindStorageDeleteForm,
  bindStorageUpload,
  bindStorageUploadFile,
  bindStorageRefresh,
  bindStorageSearch,
  bindStorageType,
  bindStorageSort,
  bindStorageNext,
  bindStoragePrevious,
  bindStorageSelectAll,
  bindStorageDeleteSelected,
  bindStorageToggleConfig,
  bindStoragePreviewExpand,
  bindStoragePreviewClose,
  bindStoragePreviewDownload,
  bindStoragePreviewDelete,
  bindStorageForm,
  bindStorageConnectionSubmit,
  bindStoragePreviewBody,
  bindPagehide,
} from "./bindings.js";
export function createStorageBrowser(options) {
  const ctx = { state: {}, deps: options };
  ctx.navigation = createNavigation(ctx);
  ctx.listing = createListing(ctx);
  ctx.preview = createPreview(ctx);
  ctx.deletion = createDeletion(ctx);
  initializeState(ctx);
  bindStorageDeleteForm(ctx);
  bindStorageUpload(ctx);
  bindStorageUploadFile(ctx);
  bindStorageRefresh(ctx);
  bindStorageSearch(ctx);
  bindStorageType(ctx);
  bindStorageSort(ctx);
  bindStorageNext(ctx);
  bindStoragePrevious(ctx);
  bindStorageSelectAll(ctx);
  bindStorageDeleteSelected(ctx);
  bindViewSwitch(ctx);
  bindStorageToggleConfig(ctx);
  bindStoragePreviewExpand(ctx);
  bindStoragePreviewClose(ctx);
  bindStoragePreviewDownload(ctx);
  bindStoragePreviewDelete(ctx);
  bindStorageForm(ctx);
  bindStorageConnectionSubmit(ctx);
  bindStoragePreviewBody(ctx);
  bindPagehide(ctx);
  return {
    reset: ctx.navigation.reset,
    load: ctx.listing.load,
    close: ctx.navigation.releasePreview,
    async connect(value) {
      ctx.navigation.reset();
      ctx.state.config = { ...value };
      await ctx.listing.load();
    },
  };
}
