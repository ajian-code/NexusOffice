import { createController as createBulk } from "./bulk.js";
import { $ } from "../ui.js";
import { createController as createListing } from "./listing.js";
import { createController as createHistory } from "./history.js";
import { createController as createGroups } from "./groups.js";
import {
  bindRenameForm,
  bindDocumentFilters,
  bindDocumentSearch,
  bindDocumentSort,
  bindDocumentPrev,
  bindDocumentNext,
} from "./bindings.js";
export function createDocumentBrowser(options) {
  const ctx = {
    state: {
      page: 1,
      clientId: "",
      groups: [],
      deleted: options.section === "trash",
      generation: 0,
      renaming: null,
      historyFile: null,
      searchTimer: undefined,
    },
    deps: options,
  };
  ctx.listing = createListing(ctx);
  ctx.bulk = createBulk(ctx);
  ctx.history = createHistory(ctx);
  ctx.groups = createGroups(ctx);
  bindRenameForm(ctx);
  bindDocumentFilters(ctx);
  ctx.reload = () => {
    ctx.state.page = 1;
    ctx.listing.load().catch((error) => ctx.deps.notice(error.message));
  };
  bindDocumentSearch(ctx);
  bindDocumentSort(ctx);
  bindDocumentPrev(ctx);
  bindDocumentNext(ctx);
  return {
    load: ctx.listing.load,
    rename: ctx.history.rename,
    confirm: ctx.listing.confirm,
    showHistory: ctx.history.showHistory,
    reset(trash = false, clientId = ctx.state.clientId) {
      ctx.bulk.clear();
      clearTimeout(ctx.state.searchTimer);
      ctx.state.generation++;
      if (trash !== ctx.state.deleted || !clientId) {
        $("caller-search").value = "";
        $("caller-groups").scrollTop = 0;
      }
      ctx.state.deleted = trash;
      ctx.state.page = 1;
      $("document-search").value = "";
      ctx.groups.select(clientId);
    },
    clients: () => ctx.groups.initialize(),
  };
}
