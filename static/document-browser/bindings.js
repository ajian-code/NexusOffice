import { $, json } from "../ui.js";
export function bindRenameForm(ctx) {
  $("rename-form").onsubmit = async (event) => {
    event.preventDefault();
    $("rename-submit").disabled = true;
    try {
      if (ctx.state.renaming.renameOnNas) {
        await ctx.state.renaming.renameOnNas($("rename-input").value.trim());
        $("rename-dialog").close();
        return;
      }
      const file = await ctx.deps.api(
        `/files/${ctx.state.renaming.id}`,
        json({ name: $("rename-input").value }, "PATCH"),
      );
      $("rename-dialog").close();
      await ctx.deps.onChanged(file);
      await ctx.listing.load();
    } catch (error) {
      if ($("rename-dialog").open) {
        $("rename-error").textContent = error.message;
        $("rename-error").hidden = false;
      } else ctx.deps.notice(error.message);
    } finally {
      $("rename-submit").disabled = false;
    }
  };
}

export function bindDocumentFilters(ctx) {
  $("document-filters").onsubmit = (event) => event.preventDefault();
  const views = $("document-view").children;
  function choose(mode) {
    $("document-results").classList.toggle("document-list", mode !== "cards");
    for (const button of views)
      button.setAttribute("aria-pressed", String(button.dataset.view === mode));
  }
  const key = "nexus-office-document-view";
  try {
    if (globalThis.localStorage?.getItem(key) === "cards") choose("cards");
  } catch { /* Storage may be unavailable in embedded pages. */ }
  for (const button of views) {
    button.onclick = () => {
      choose(button.dataset.view);
      try { globalThis.localStorage.setItem(key, button.dataset.view); }
      catch { /* The current view still works without persistence. */ }
    };
  }
  if (/Mac/.test(globalThis.navigator?.platform)) $("shortcut-key").textContent = "⌘ K";
}

export function bindDocumentSearch(ctx) {
  $("document-search").oninput = () => {
    ctx.state.generation++;
    ctx.state.items = [];
    $("document-results").inert = true;
    ctx.bulk.clear();
    clearTimeout(ctx.state.searchTimer);
    ctx.state.searchTimer = setTimeout(ctx.reload, 200);
  };
}

export function bindDocumentSort(ctx) {
  $("document-sort").onchange = ctx.reload;
}

export function bindDocumentPrev(ctx) {
  $("document-prev").onclick = () => {
    ctx.state.page--;
    ctx.listing.load().catch((error) => ctx.deps.notice(error.message));
  };
}

export function bindDocumentNext(ctx) {
  $("document-next").onclick = () => {
    ctx.state.page++;
    ctx.listing.load().catch((error) => ctx.deps.notice(error.message));
  };
}
