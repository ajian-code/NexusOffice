import { $, formatBytes, textElement } from "./ui.js";

const types = { docx: "Word 文档", xlsx: "Excel 工作簿", pptx: "PowerPoint 演示文稿" };
const names = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });
const dates = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});
const format = file => file.folder ? "folder" : file.office ? file.name.slice(-4).toLowerCase() : "other";
function suffix(file) {
  return file.name.match(/\.([a-z0-9]{1,10})$/i)?.[1].toLowerCase() || "";
}
function kind(file) {
  if (file.folder) return "文件夹";
  const ext = suffix(file);
  return types[ext] || (ext ? ext.toUpperCase() + " 文件" : "文件");
}

function fileIcon(icon, file) {
  const ext = suffix(file);
  const type = format(file);
  if (type === "other") {
    icon.classList.add("type-other");
    if (["png","gif","jpg","jpeg","svg","webp","heic"].includes(ext)) icon.classList.add("image-file");
    if (["zip","rar","7z","gz","tar"].includes(ext)) icon.classList.add("archive-file");
    if (ext === "pdf") icon.classList.add("pdf-file");
  } else icon.classList.add("type-" + type);
  const label = { docx: "W", xlsx: "X", pptx: "P" }[type] || ext.slice(0,4).toUpperCase() || "FILE";
  icon.append(textElement("span", label, "nas-file-mark"));
}

function compare(a, b, sort, direction) {
  if (a.folder !== b.folder) return a.folder ? -1 : 1;
  let delta = 0;
  if (sort === "size") delta = a.size - b.size;
  if (sort === "kind") delta = names.compare(kind(a), kind(b));
  if (sort === "modified") delta = (Date.parse(a.modified) || 0) - (Date.parse(b.modified) || 0);
  return direction * (delta || names.compare(a.name, b.name));
}

function entry(item, path, load, open, actions, volumes) {
  const row = textElement("article", "", "document-card nas-line");
  const main = textElement("button", "", "document-open");
  main.type = "button";
  const icon = textElement("span", "", "document-symbol");
  icon.setAttribute("aria-hidden", "true");
  if (volumes) icon.innerHTML = '<svg viewBox="0 0 36 32"><path fill="#7674d8" d="M2 17 7 4q.6-2 3-2h16q2 0 3 2l5 13Z"/><rect x="2" y="14" width="32" height="15" rx="4" fill="#554dc6"/><rect x="2" y="12" width="32" height="14" rx="4" fill="#9694f6"/><rect x="6" y="17" width="14" height="3" rx="1.5" fill="#eeefff"/><circle cx="28" cy="18.5" r="2" fill="#adffde"/></svg>';
  else if (item.folder) icon.innerHTML = '<svg viewBox="0 0 32 28"><path fill="#DA9233" d="M1 5q0-3 3-3h8l4 4h12q3 0 3 3v13q0 3-3 3H4q-3 0-3-3Z"/><rect x="1" y="8" width="30" height="18" rx="3" fill="#F9CB68"/></svg>';
  else fileIcon(icon, item);
  const name = textElement("span", item.name, "document-card-title");
  main.append(icon, name);
  main.title = item.name;
  const next = path ? path + "/" + item.name : item.name;
  if (!item.folder && !item.office) {
    main.disabled = true;
    main.title = item.name + " · 不支持在线编辑";
    row.classList.add("nas-other");
  } else main.onclick = () => item.folder ? load(next) : open(next);
  const slot = document.createElement(item.folder ? "span" : "input");
  if (!item.folder) {
    slot.type = "checkbox";
    slot.value = item.name;
    slot.setAttribute("aria-label", "选择 " + item.name);
  }
  row.append(slot, main);
  if (volumes) {
    row.append(textElement("span", "›", "nas-arrow"));
    return row;
  }
  const modified = Date.parse(item.modified);
  row.append(textElement("span", kind(item), "nas-kind"),
    textElement("span", Number.isFinite(modified) ? dates.format(modified) : "—", "nas-date"),
    textElement("span", item.size == null ? "—" : formatBytes(item.size), "nas-size"));
  if (!item.folder) {
    const buttons = actions.row(item.name, item.office ? () => open(next, "view") : null);
    row.append(buttons);
    row.oncontextmenu = event => {
      const menu = buttons.querySelector("details");
      if (!menu) return;
      event.preventDefault();
      menu.open = true;
      menu.querySelector("summary").focus({preventScroll: true});
    };
  }
  return row;
}

export function createNasList(directory, actions, load, open) {
  const list = $("nas-list"), all = $("nas-all"), search = $("nas-search");
  let items = [], sort = "name", direction = 1;
  const filters = document.querySelectorAll("[data-nas-format]");
  let filter = "all";
  const sortButtons = document.querySelectorAll("[data-nas-sort]");
  const checks = () => [...list.querySelectorAll('input[type="checkbox"]')];
  const selected = () => checks().filter(box => box.checked).map(box => box.value);
  function update() {
    const count = selected().length, total = checks().length;
    all.disabled = !total;
    all.checked = total > 0 && total === count;
    all.indeterminate = count > 0 && count < total;
    $("nas-selected-tools").hidden = !count;
    $("nas-selected-count").textContent = "已选 " + count + " 份";
    $("nas-batch-delete").hidden = !directory().manage || !!list.querySelector(".nas-other input:checked");
  }
  list.onchange = update;
  all.onchange = () => { for (const box of checks()) box.checked = all.checked; update(); };
  $("nas-clear").onclick = () => { all.checked = false; all.onchange(); };
  $("nas-batch-download").onclick = () => actions.save(selected());
  $("nas-batch-delete").onclick = () => actions.remove(selected());

  function render(next, preserve = false) {
    const chosen = new Set(preserve ? selected() : []);
    if (next) { items = next; if (!preserve) filter = "all"; }
    const {path, volumes} = directory();
    const query = search.value.trim().toLowerCase();
    $("nas-formats").hidden = volumes;
    for (const button of filters) button.setAttribute("aria-pressed", String(button.dataset.nasFormat === filter));
    const visible = items.filter(item => (filter === "all" || filter === format(item)) &&
      item.name.toLowerCase().includes(query));
    visible.sort((a, b) => compare(a, b, sort, direction));
    const table = $("nas-table");
    table.classList.toggle("nas-volumes", volumes);
    table.classList.toggle("no-dates", !items.some(item => item.modified));
    $("nas-count").textContent = visible.length + " 项";
    $("nas-message").textContent = visible.length ? "" : query || filter !== "all" ? "未找到匹配项" :
      volumes ? "当前账号没有可访问的共享文件夹" : "此文件夹为空";
    list.replaceChildren(...visible.map(item => entry(item, path, load, open, actions, volumes)));
    for (const box of checks()) box.checked = chosen.has(box.value);
    for (const button of sortButtons)
      button.dataset.direction = sort === button.dataset.nasSort ? (direction > 0 ? "↑" : "↓") : "";
    update();
  }
  for (const button of sortButtons) button.onclick = () => {
    const key = button.dataset.nasSort;
    direction = sort === key ? -direction : key === "modified" ? -1 : 1;
    sort = key;
    render(null, true);
  };
  for (const button of filters) button.onclick = () => {
    filter = button.dataset.nasFormat;
    render();
  };
  search.oninput = () => render();
  return render;
}
