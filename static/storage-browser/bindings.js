import { json } from "../ui.js";
import { $, base } from "./common.js";
export function bindStorageSearch(ctx) {
  $("storage-search").oninput = () => {
    clearTimeout(ctx.state.timer);
    ctx.state.timer = setTimeout(() => ctx.listing.load(true), 350);
  };
}

export function bindStorageType(ctx) {
  $("storage-type").onchange = ctx.listing.render;
}

export function bindStorageSort(ctx) {
  $("storage-sort").onchange = ctx.listing.render;
}

export function bindStorageNext(ctx) {
  $("storage-next").onclick = () => {
    ctx.state.pages[++ctx.state.page] = ctx.state.nextCursor;
    ctx.state.marked.clear();
    ctx.listing.load();
  };
}

export function bindStoragePrevious(ctx) {
  $("storage-previous").onclick = () => {
    ctx.state.page--;
    ctx.state.marked.clear();
    ctx.listing.load();
  };
}

export function bindStorageSelectAll(ctx) {
  $("storage-select-all").onchange = (event) => {
    ctx.navigation
      .visibleObjects()
      .filter((item) => !item.protected)
      .forEach((item) =>
        event.target.checked
          ? ctx.state.marked.add(item.name)
          : ctx.state.marked.delete(item.name),
      );
    ctx.listing.render();
  };
}

export function bindStorageDeleteSelected(ctx) {
  $("storage-delete-selected").onclick = () =>
    ctx.deletion.confirmDelete(
      ctx.state.objects.filter((item) => ctx.state.marked.has(item.name)),
    );
}

export function bindStorageToggleConfig(ctx) {
  $("storage-toggle-config").onclick = (event) => {
    const collapsed = $("storage-preview-body")
      .closest(".storage-layout")
      .classList.toggle("configuration-collapsed");
    event.currentTarget.setAttribute("aria-pressed", String(collapsed));
  };
}

export function bindStoragePreviewExpand(ctx) {
  $("storage-preview-expand").onclick = () => {
    const expanded = $("storage-preview-body")
      .closest(".storage-browser")
      .classList.toggle("preview-expanded");
    document.body.classList.toggle("storage-preview-open", expanded);
    $("storage-preview-expand").setAttribute(
      "aria-label",
      expanded ? "收起预览" : "展开预览",
    );
  };
}

export function bindStoragePreviewClose(ctx) {
  $("storage-preview-close").onclick = ctx.preview.closeSelection;
}

export function bindStoragePreviewDownload(ctx) {
  $("storage-preview-download").onclick = () =>
    ctx.state.selected && ctx.preview.download(ctx.state.selected);
}

export function bindStoragePreviewDelete(ctx) {
  $("storage-preview-delete").onclick = () =>
    ctx.state.selected &&
    ctx.deletion.confirmDelete([ctx.state.selected]);
}

export function bindStorageForm(ctx) {
  $("storage-form").addEventListener("input", ctx.navigation.reset);
}

export function bindStorageConnectionSubmit(ctx) {
  $("storage-form").addEventListener("change", ctx.navigation.reset);
}

export function bindStoragePreviewBody(ctx) {
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      $("storage-preview-body")
        .closest(".storage-browser")
        .classList.remove("preview-expanded");
      document.body.classList.remove("storage-preview-open");
    }
  });
}

export function bindPagehide(ctx) {
  window.addEventListener("pagehide", () =>
    ctx.navigation.releasePreview(true),
  );
}

export function bindStorageDeleteForm(ctx) {
  $("storage-delete-form").onsubmit = async (event) => {
    event.preventDefault();
    if (!ctx.state.deleteItems.length) return;
    $("storage-delete-submit").disabled = true;
    try {
      for (const item of [...ctx.state.deleteItems]) {
        await ctx.deps.api(
          `${base}/object/delete`,
          json({ ...ctx.state.deleteConfig, name: item.name }),
        );
        ctx.state.marked.delete(item.name);
        ctx.state.deleteItems = ctx.state.deleteItems.filter(
          (value) => value.name !== item.name,
        );
        if (ctx.state.selected?.name === item.name)
          ctx.preview.closeSelection();
      }
      $("storage-delete-dialog").close();
      await ctx.deps.onDelete();
      await ctx.listing.load(true);
    } catch (issue) {
      $("storage-delete-error").textContent = issue.message;
      $("storage-delete-error").hidden = false;
      await ctx.deps.onDelete().catch(() => {});
      await ctx.listing.load(true);
    } finally {
      $("storage-delete-submit").disabled = false;
    }
  };
}

export function bindStorageUpload(ctx) {
  $("storage-upload").onclick = () => $("storage-upload-file").click();
}

export function bindStorageUploadFile(ctx) {
  $("storage-upload-file").onchange = async () => {
    const files = [...$("storage-upload-file").files];
    $("storage-upload-file").value = "";
    if (!files.length || !ctx.state.config || ctx.state.busy) return;
    const uploadConfig = { ...ctx.state.config },
      uploadDirectory = ctx.state.directory;
    ctx.state.busy = true;
    ctx.navigation.controls();
    $("storage-browser-error").hidden = true;
    $("storage-upload-progress").hidden = false;
    const failures = [];
    try {
      for (const [index, file] of files.entries()) {
        $("storage-upload-progress").textContent =
          `${index + 1} / ${files.length} · ${file.name}`;
        const data = new FormData();
        data.append("file", file);
        data.append(
          "config",
          JSON.stringify({
            ...uploadConfig,
            name: uploadDirectory + file.name,
          }),
        );
        try {
          await ctx.deps.api(`${base}/object/upload`, {
            method: "POST",
            body: data,
          });
        } catch (issue) {
          failures.push(`${file.name}：${issue.message}`);
        }
      }
      await ctx.listing.load(true);
      if (failures.length)
        ctx.navigation.error(new Error(failures.join("\n")));
    } finally {
      ctx.state.busy = false;
      $("storage-upload-progress").hidden = true;
      ctx.navigation.controls();
    }
  };
}

export function bindStorageRefresh(ctx) {
  $("storage-refresh").onclick = () => ctx.listing.load(true);
}
