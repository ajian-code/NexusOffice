import { $, textElement } from "./ui.js";

function bindDrawer() {
  const small = window.matchMedia("(max-width: 760px)");
  const toggle = $("nas-drawer-toggle"), panel = $("nas-browser"), drawer = $("nas-quick");
  const shade = $("nas-shade"), main = panel.querySelector(".nas-main");
  function show(expanded) {
    panel.classList.toggle("drawer-open", expanded);
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.title = expanded ? "收起侧栏" : "展开侧栏";
    drawer.inert = !expanded;
    main.inert = small.matches && expanded;
    shade.hidden = !main.inert;
  }
  function close() {
    show(false);
    toggle.focus({preventScroll: true});
  }
  toggle.onclick = () => {
    show(drawer.inert);
    if (!shade.hidden) $("nas-home").focus({preventScroll: true});
  };
  shade.onclick = close;
  drawer.addEventListener("click", event => {
    if (small.matches && event.target.closest("button")) close();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && !shade.hidden) close();
  });
  small.onchange = () => show(!small.matches);
  show(!small.matches);
}

export function bindNasShortcuts(key, load, directory, open) {
  bindDrawer();
  const pin = $("nas-pin"), home = $("nas-home");
  let pinned = [], recentFiles = [], source;
  function group(id, paths, navigate) {
    const box = $(id);
    box.replaceChildren();
    for (const path of paths) {
      const button = textElement("button", path.split("/").at(-1));
      button.title = path;
      if (navigate === open) button.dataset.format = path.slice(-4).toLowerCase();
      else if (path === directory().path) button.setAttribute("aria-current", "location");
      button.onclick = () => navigate(path);
      box.append(button);
    }
  }

  function save() {
    const {path, share} = directory();
    try { sessionStorage.setItem(key, JSON.stringify({path, share, pinned, recentFiles})); } catch { /* optional */ }
  }

  function remember(file) {
    recentFiles = [file, ...recentFiles.filter(item => item !== file)].slice(0, 5);
    save();
  }

  function forget(file) {
    recentFiles = recentFiles.filter(item => item !== file);
    render(true);
  }

  function render(personal, items) {
    const {path, share} = directory();
    if (!personal) {
      try { sessionStorage.setItem(key, JSON.stringify({path, share})); } catch { /* optional */ }
      return;
    }
    if (source !== share) { pinned = []; recentFiles = []; source = share; }
    if (items) {
      const prefix = path ? path + "/" : "";
      recentFiles = recentFiles.filter(file => file.slice(0, file.lastIndexOf("/") + 1) !== prefix ||
        items.some(item => item.office && prefix + item.name === file));
    }
    const active = pinned.includes(path);
    pin.hidden = !path;
    pin.title = active ? "取消固定" : "固定到常用位置";
    pin.setAttribute("aria-label", pin.title);
    pin.setAttribute("aria-pressed", String(active));
    home.setAttribute("aria-current", path ? "false" : "location");
    group("nas-pinned", pinned, load);
    group("nas-recent", recentFiles, open);
    save();
  }
  home.onclick = () => load("");
  pin.onclick = () => {
    const {path} = directory();
    pinned = pinned.includes(path) ? pinned.filter(item => item !== path) : [path, ...pinned];
    render(true);
  };
  let path = "", share = "";
  try {
    const saved = JSON.parse(sessionStorage.getItem(key));
    if (typeof saved?.path === "string" && typeof saved.share === "string") ({path, share} = saved);
    source = saved?.share;
    pinned = (saved?.pinned || []).filter(item => typeof item === "string");
    recentFiles = (saved?.recentFiles || []).filter(item => typeof item === "string");
  } catch { /* optional */ }
  return {path, share, render, remember, forget};
}
