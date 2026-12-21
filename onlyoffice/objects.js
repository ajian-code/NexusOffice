// The pinned 10.0 build exposes slide dimensions and page navigation publicly.
// Keep the version-specific drawing fields here, outside the document/save path.
function slideLayout(api) {
  const control = api.va;
  const slide = control?.Pa?.Lk?.();
  const rect = control?.Nd?.Fy;
  if (!slide || !rect || !api.asc_IsSlidePageMode()) return null;
  const shapes = slide.Ac.laj().map(({ name, object }) => ({
    name, selected: object.selected,
    x: object.x / slide.wd, y: object.y / slide.ld,
    width: object.Ya / slide.wd, height: object.$a / slide.ld,
  }));
  return { rect, shapes };
}

function validBox(item) {
  return [item.x, item.y, item.width, item.height].every(Number.isFinite) &&
    item.x >= -1 && item.x <= 2 && item.y >= -1 && item.y <= 2 &&
    item.width > 0 && item.width <= 2 && item.height > 0 && item.height <= 2;
}

function validObject(item) {
  return item && typeof item.key === "string" && item.key.length <= 200 &&
    typeof item.name === "string" && typeof item.label === "string" &&
    item.label.length <= 300 && Number.isInteger(item.page) && item.page > 0 &&
    Number.isInteger(item.number) && item.number > 0 && validBox(item) &&
    (item.color === undefined || (typeof item.color === "string" &&
      /^hsl\(\d+(?:\.\d+)?\s+\d+(?:\.\d+)?%\s+\d+(?:\.\d+)?%\)$/.test(item.color)));
}

export function positions(items, shapes) {
  const named = new Map();
  for (const shape of shapes)
    named.set(shape.name, named.has(shape.name) ? null : shape);
  return items.map((item) => {
    const shape = item.name && named.get(item.name);
    if (!shape || !validBox(shape)) return item;
    const { x, y, width, height } = shape;
    return { ...item, x, y, width, height };
  });
}

async function waitForSlide(api) {
  // Document_Loaded may precede the first paint, particularly for embedded slides.
  const deadline = performance.now() + 6000;
  while (!api.va?.Nd?.Fy || !api.va?.Pa?.Lk?.()) {
    if (performance.now() >= deadline) throw new Error("Slide layout unavailable");
    await new Promise((resolve) => setTimeout(resolve, 80));
  }
}

export async function linkSlides({ win, api, main }, emit) {
  await waitForSlide(api);
  const doc = win.document;
  const layer = doc.createElement("div");
  layer.setAttribute("aria-label", "Data objects");
  layer.setAttribute("role", "group");
  layer.style.cssText = "position:fixed;overflow:hidden;pointer-events:none;z-index:90;";
  doc.body.append(layer);
  let items = [], selected, lastSelection, lastPage, signature, timer, selectionOnly;
  function select(item) {
    selected = item.key;
    emit({ kind: "selected", key: selected, page: item.page });
    render();
  }
  function render() {
    const layout = items.length && slideLayout(api);
    const viewer = doc.getElementById("id_viewer");
    layer.hidden = !items.length || !layout || !viewer?.clientWidth ||
      !!doc.getElementById("pe-preview")?.offsetWidth;
    if (layer.hidden) return;
    const page = api.getCurrentPage() + 1;
    if (lastPage !== page) {
      lastPage = page;
      emit({ kind: "page", page });
    }
    const objects = positions(items.filter((item) => item.page === page), layout.shapes);
    const native = layout.shapes.filter((shape) => shape.selected);
    const stamp = JSON.stringify([page, native]);
    if (lastSelection !== stamp) {
      lastSelection = stamp;
      const hits = native.length === 1 ? objects.filter((obj) =>
        ["x", "y", "width", "height"].every((k) => Math.abs(obj[k] - native[0][k]) < 0.015)) : [];
      if (hits.length === 1) {
        selected = hits[0].key;
        emit({ kind: "selected", key: selected, page });
      }
    }
    const box = viewer.getBoundingClientRect();
    const full = selectionOnly && !main.appOptions.isEdit;
    const { left, top, right, bottom } = layout.rect;
    const next = JSON.stringify([box, left, top, right, bottom, selected, objects, full]);
    if (next === signature) return;
    signature = next;
    draw(layer, objects, { box, left, top, width: right - left, height: bottom - top },
      selected, full, select);
  }
  win.addEventListener("pagehide", () => clearInterval(timer), { once: true });
  return (value) => {
    if (value.action === "configure") {
      if (!Array.isArray(value.objects) || value.objects.length > 2000 ||
          !value.objects.every(validObject) ||
          new Set(value.objects.map((item) => item.key)).size !== value.objects.length) return;
      items = value.enabled === true ? value.objects : [];
      selected = value.selected;
      selectionOnly = value.selectionOnly === true;
      signature = "";
      lastPage = undefined;
      clearInterval(timer);
      if (items.length) timer = setInterval(render, 120);
      emit({ kind: "ready" });
      render();
    } else if (value.action === "locate") {
      const item = items.find((entry) => entry.key === value.key);
      if (!item || item.page > api.getCountPages()) {
        emit({ kind: "missing", key: value.key });
        return;
      }
      if (api.getCurrentPage() !== item.page - 1) api.goToPage(item.page - 1);
      select(item);
    } else if (value.action === "page" && Number.isInteger(value.page) &&
        value.page > 0 && value.page <= api.getCountPages()) {
      api.goToPage(value.page - 1);
      render();
    }
  };
}

function draw(layer, objects, { box, left, top, width, height }, selected, full, select) {
  const doc = layer.ownerDocument;
  const focus = layer.contains(doc.activeElement) && doc.activeElement.dataset.objectKey;
  Object.assign(layer.style, {
    left: box.x + "px", top: box.y + "px", width: box.width + "px", height: box.height + "px",
  });
  layer.replaceChildren();
  const badges = [];
  for (const item of objects) {
    const x = left + item.x * width, y = top + item.y * height;
    const w = item.width * width, h = item.height * height;
    if (x + w < 0 || y + h < 0 || x > box.width || y > box.height) continue;
    const active = item.key === selected;
    const color = item.color || "#6554ed";
    const outline = doc.createElement("div");
    Object.assign(outline.style, {
      position: "absolute", left: x + "px", top: y + "px", width: w + "px", height: h + "px",
      border: (active ? "2px solid " : "1px dashed ") + color, boxSizing: "border-box",
    });
    const button = doc.createElement("button");
    button.type = "button";
    button.title = item.label;
    button.dataset.objectKey = item.key;
    button.setAttribute("aria-label", item.label);
    button.setAttribute("aria-pressed", String(active));
    let bx = Math.max(0, Math.min(x, box.width - 28));
    let by = Math.max(0, Math.min(y - 28, box.height - 28));
    while (badges.some(([a, b]) => Math.abs(a - bx) < 28 && Math.abs(b - by) < 28)) {
      if (bx + 56 < box.width) bx += 28;
      else if (by + 56 < box.height) { bx = 0; by += 28; }
      else break;
    }
    badges.push([bx, by]);
    Object.assign(button.style, {
      position: "absolute", background: "transparent", border: "none", padding: 0,
      left: (full ? x : bx) + "px", top: (full ? y : by) + "px",
      width: (full ? w : 26) + "px", height: (full ? h : 26) + "px",
      pointerEvents: "auto", cursor: "pointer", overflow: "visible",
    });
    const badge = doc.createElement("span");
    badge.textContent = item.number;
    Object.assign(badge.style, {
      position: "absolute", left: (full ? bx - x : 0) + "px", top: (full ? by - y : 0) + "px",
      width: "26px", height: "26px", font: "600 12px/24px system-ui", borderRadius: "6px",
      textAlign: "center", border: "1px solid " + color, color: active ? "white" : color,
      background: active ? color : "white", boxSizing: "border-box",
    });
    button.append(badge);
    button.onpointerdown = (event) => event.stopPropagation();
    button.onclick = () => select(item);
    layer.append(outline, button);
    if (focus === item.key) button.focus({ preventScroll: true });
  }
}
