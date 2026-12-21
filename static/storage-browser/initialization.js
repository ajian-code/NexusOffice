import { $ } from "./common.js";
export function initializeState(ctx) {
  Object.assign(ctx.state, {
    config: null,
    objects: [],
    folders: [],
    directory: "",
    pages: [""],
    page: 0,
    nextCursor: "",
    generation: 0,
    busy: false,
    selected: null,
    marked: new Set(),
    deleteItems: [],
    deleteConfig: undefined,
    previewGeneration: 0,
    previewFileId: null,
    previewAbort: null,
    previewUrl: null,
    timer: undefined,
    thumbnails: new Set(),
    view: "list",
  });
}

export function bindViewSwitch(ctx) {
  ["list", "grid"].forEach(
    (value) =>
      ($("storage-view-" + value).onclick = () => {
        ctx.state.view = value;
        ["list", "grid"].forEach((mode) =>
          $("storage-view-" + mode).setAttribute(
            "aria-pressed",
            String(mode === value),
          ),
        );
        ctx.listing.render();
      }),
  );
}
