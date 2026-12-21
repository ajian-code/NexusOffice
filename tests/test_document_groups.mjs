import assert from "node:assert/strict";
import test from "node:test";
import { createDocumentBrowser } from "../static/document-browser/index.js";

function harness(t, api, saved = "", options = {}) {
  const nodes = new Map();
  const element = () => ({
    children: [], value: "", dataset: {}, attributes: {},
    classList: { add() {} },
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    setAttribute(key, value) { this.attributes[key] = value; },
    get childElementCount() { return this.children.length; },
  });
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  };
  const previous = [globalThis.document, globalThis.sessionStorage];
  globalThis.document = { getElementById: get, createElement: element };
  globalThis.sessionStorage = {
    getItem: () => saved,
    setItem: (_, value) => { saved = value; },
  };
  t.after(() => {
    [globalThis.document, globalThis.sessionStorage] = previous;
  });
  get("document-sort").value = "saved";
  for (const mode of ["list", "cards"]) {
    const button = element();
    button.dataset.view = mode;
    get("document-view").append(button);
  }
  get("document-results").classList.toggle = (name, active) => {
    get("document-results").classList[name] = active;
  };
  const lists = [];
  const notices = [];
  const browser = createDocumentBrowser({
    ...options, api, notice: (message) => notices.push(message), onNavigate() {},
    onList: (...args) => lists.push(args),
  });
  return { browser, get, lists, notices, saved: () => saved };
}

function findButton(node, label) {
  if (node.textContent === label) return node;
  for (const child of node.children) {
    const found = findButton(child, label);
    if (found) return found;
  }
}

const groups = [
  { id: "alpha", name: "业务平台", active: 24, deleted: 2 },
  { id: "local", name: "local", local: true, active: 1, deleted: 0 },
];
const empty = { items: [], total: 0 };

test("restored group scopes search and trash; group counts are independent of results", async (t) => {
  const queries = [];
  const h = harness(t, async (path) => {
    if (path === "/admin/document-groups") return { groups };
    queries.push(new URL(path, "http://test").searchParams);
    return empty;
  }, "alpha");
  await h.browser.clients();
  h.get("document-search").value = "missing";
  await h.browser.load();
  assert.equal(queries.at(-1).get("clientId"), "alpha");
  assert.equal(queries.at(-1).get("search"), "missing");
  assert.equal(h.get("browser-title").textContent, "全部文档");
  assert.match(h.get("browser-scope").textContent, /业务平台/);
  assert.equal(h.get("all-file-count").textContent, 25);
  assert.equal(h.get("caller-groups").children[1].children[1].textContent, 24);
  h.browser.reset(true);
  await h.browser.load();
  assert.equal(queries.at(-1).get("deleted"), "true");
  assert.equal(queries.at(-1).get("clientId"), "alpha");
  assert.equal(queries.at(-1).get("search"), "");
  assert.equal(h.get("caller-groups").children[1].children[1].textContent, 2);
  h.browser.reset(false, "");
  await h.browser.load();
  assert.equal(queries.at(-1).get("clientId"), "");
  assert.equal(h.saved(), "");
});

test("late results from a previous group cannot replace the current group", async (t) => {
  let finish;
  const h = harness(t, async (path) => {
    if (path === "/admin/document-groups") return { groups };
    if (path.includes("clientId=alpha"))
      return new Promise((resolve) => { finish = resolve; });
    return empty;
  });
  await h.browser.clients();
  h.browser.reset(false, "alpha");
  const pending = h.browser.load();
  h.browser.reset(false, "local");
  await h.browser.load();
  finish({ items: [], total: 24 });
  await pending;
  assert.equal(h.get("browser-title").textContent, "全部文档");
  assert.match(h.get("browser-scope").textContent, /本地文稿/);
  assert.equal(h.get("browser-total").textContent, "0 份");
  assert.equal(h.lists.length, 1);
});

test("failed group loads clear stale files and offer a retry", async (t) => {
  let failed = true;
  const h = harness(t, async (path) => {
    if (path === "/admin/document-groups") return { groups };
    if (failed) throw Error("offline");
    return empty;
  }, "missing-client");
  await h.browser.clients();
  assert.equal(h.get("browser-title").textContent, "全部文档");
  await assert.rejects(h.browser.load(), /offline/);
  const retry = h.get("document-results").children[0];
  assert.equal(retry.textContent, "加载失败，点击重试");
  assert.deepEqual(h.lists.at(-1), [[], 0]);
  failed = false;
  await retry.onclick();
  assert.equal(h.get("browser-total").textContent, "0 份");
  assert.equal(h.get("document-results").attributes["aria-busy"], "false");
});

test("copy button posts once, switches to its owner and clears filters", async (t) => {
  const source = { id: "source", name: "Report.pptx", source: "external", clientId: "alpha", size: 10, savedAt: 1 };
  const copied = { ...source, id: "copy", name: "Report－副本.pptx", clientId: "local", source: "managed" };
  const requests = [];
  const h = harness(t, async (path, options) => {
    requests.push({ path, options });
    if (path === "/admin/document-groups") return { groups };
    if (path === "/files/source/copy") return copied;
    return { items: [path.includes("clientId=local") ? copied : source], total: 1 };
  }, "alpha");
  await h.browser.clients();
  await h.browser.load();
  h.get("document-search").value = "Report";
  h.get("caller-search").value = "alpha";
  const copyButton = findButton(h.get("document-results"), "创建副本");
  assert.equal(copyButton.textContent, "创建副本");
  await copyButton.onclick();
  assert.equal(requests.filter((request) => request.options?.method === "POST").length, 1);
  assert.equal(h.get("browser-title").textContent, "全部文档");
  assert.match(h.get("browser-scope").textContent, /本地文稿/);
  assert.equal(h.get("document-search").value, "");
  assert.equal(h.get("caller-search").value, "");
  assert.match(h.notices.at(-1), /已创建「Report－副本.pptx」/);
});

test("copy succeeded but failed list refresh offers reload without creating another copy", async (t) => {
  const file = { id: "one", name: "Report.pptx", source: "managed", clientId: "local", size: 10, savedAt: 1 };
  let copies = 0;
  let offline = false;
  const h = harness(t, async (path, options) => {
    if (options?.method === "POST") { copies++; return file; }
    if (offline) throw Error("offline");
    if (path === "/admin/document-groups") return { groups };
    return { items: [file], total: 1 };
  });
  await h.browser.clients();
  await h.browser.load();
  offline = true;
  await findButton(h.get("document-results"), "创建副本").onclick();
  assert.match(h.notices.at(-1), /已创建.*列表刷新失败/);
  offline = false;
  await h.get("document-results").children[0].onclick();
  assert.equal(copies, 1);
});

test("deleting the final document keeps results and undo visible instead of switching to upload", async (t) => {
  const h = harness(t, async (path) => path === "/admin/document-groups" ? { groups: [] } : empty);
  await h.browser.load(true);
  assert.notEqual(h.get("document-operation-result").hidden, true);
  await h.browser.load();
  assert.equal(h.get("document-operation-result").hidden, true);
});


test("trash keeps global totals distinct, labels its source filter and does not persist it as the document group", async (t) => {
  const h = harness(t, async (path) => path === "/admin/document-groups" ? { groups } : empty, "alpha");
  await h.browser.clients();
  h.get("caller-search").value = "alpha";
  h.get("caller-groups").scrollTop = 40;
  h.browser.reset(true, "");
  await h.browser.load();
  assert.equal(h.get("caller-search").value, "");
  assert.equal(h.get("caller-groups").scrollTop, 0);
  assert.equal(h.get("browser-title").textContent, "回收站");
  assert.equal(h.get("documents-nav").attributes["aria-current"], "false");
  assert.equal(h.get("trash-nav").attributes["aria-current"], "true");
  assert.equal(h.get("source-all").attributes["aria-current"], "true");
  assert.equal(h.get("all-file-count").textContent, 25);
  assert.equal(h.get("trash-file-count").textContent, 2);
  assert.equal(h.get("source-file-count").textContent, 2);
  assert.equal(h.get("document-search").attributes["aria-label"], "搜索回收站");
  assert.equal(h.get("document-pagination").hidden, true);
  h.browser.reset(true, "local");
  assert.equal(h.saved(), "alpha");
  h.browser.reset(false, "");
  assert.equal(h.get("documents-nav").attributes["aria-current"], "true");
});

test("clearing an empty search keeps the current trash source and removes the keyword", async (t) => {
  const queries = [];
  const h = harness(t, async (path) => {
    if (path === "/admin/document-groups") return { groups };
    queries.push(new URL(path, "http://test").searchParams);
    return empty;
  });
  await h.browser.clients();
  h.browser.reset(true, "alpha");
  h.get("document-search").value = "missing";
  await h.browser.load();
  const clear = h.get("document-results").children[0].children[1];
  assert.equal(clear.textContent, "清除搜索");
  await clear.onclick();
  assert.equal(queries.at(-1).get("search"), "");
  assert.equal(queries.at(-1).get("deleted"), "true");
  assert.equal(queries.at(-1).get("clientId"), "alpha");
});


test("search blocks stale result actions", async (t) => {
  const h = harness(t, async (path) => path === "/admin/document-groups" ? { groups } : empty);
  await h.browser.clients();
  h.get("document-search").value = "new query";
  h.get("document-search").oninput();
  assert.equal(h.get("document-results").inert, true);
  assert.equal(h.get("document-select-all").disabled, true);
  h.browser.reset(false, "alpha");
  await h.browser.load();
  assert.equal(h.get("document-results").inert, false);
});

test("typing a search invalidates a response arriving before the debounce fires", async (t) => {
  let finish;
  const h = harness(t, async (path) => path === "/admin/document-groups"
    ? { groups }
    : new Promise((resolve) => { finish = resolve; }));
  await h.browser.clients();
  const pending = h.browser.load();
  h.get("document-search").value = "new query";
  h.get("document-search").oninput();
  finish(empty);
  await pending;
  h.browser.reset();
  assert.equal(h.lists.length, 0);
  assert.equal(h.get("document-results").inert, true);
});

test("home lists six recent files across applications and only offers authorized edits", async (t) => {
  const files = [
    { id: "word", name: "notes.docx", source: "managed", canEdit: true, size: 1, savedAt: 1 },
    { id: "sheet", name: "plan.xlsx", source: "external", canEdit: true, size: 2, savedAt: 1 },
  ];
  const opened = [];
  const h = harness(t, async (path) => {
    if (path === "/admin/document-groups") return { groups };
    const params = new URL(path, "http://test").searchParams;
    assert.equal(params.get("pageSize"), "6");
    assert.equal(params.get("clientId"), "");
    assert.equal(params.has("format"), false);
    return { items: files, total: 32 };
  }, "alpha", {
    section: "home",
    onOpen: async (file, mode = "view") => opened.push([file.id, mode]),
  });
  await h.browser.clients();
  await h.browser.load();
  const [word, sheet] = h.get("document-results").children;
  assert.ok(findButton(word, "预览"));
  await word.children[0].children[0].onclick();
  assert.equal(findButton(sheet, "编辑"), undefined);
  await findButton(sheet, "预览").onclick();
  assert.deepEqual(opened, [["word", "edit"], ["sheet", "view"]]);
  assert.equal(h.get("document-pagination").hidden, false);
  assert.equal(h.get("document-page").textContent, "1 / 6");
  assert.equal(h.get("document-bulk-bar").hidden, true);
  assert.equal(h.get("documents-nav").attributes["aria-current"], "false");
});

test("app scope is retained for group counts, paging, search and source changes", async (t) => {
  const pages = [];
  const h = harness(t, async (path) => {
    if (path === "/admin/document-groups?format=xlsx") return { groups };
    const params = new URL(path, "http://test").searchParams;
    assert.equal(params.get("format"), "xlsx");
    pages.push(params.get("page"));
    const row = { id: "id", name: "plan.xlsx", size: 1, savedAt: 1 };
    return { items: [row], total: 22 };
  }, "", { section: "excel", format: "xlsx" });
  await h.browser.clients();
  h.get("document-search").value = "plan";
  await h.browser.load();
  h.get("document-next").onclick();
  await new Promise((resolve) => setImmediate(resolve));
  h.browser.reset(false, "alpha");
  await h.browser.load();
  assert.deepEqual(pages, ["1", "2", "1"]);
  assert.equal(h.get("documents-nav").attributes["aria-current"], "false");
  assert.match(h.get("browser-title").textContent, /XLSX/);
});

test("explicit all-files link and trash ignore an earlier source selection", async (t) => {
  for (const section of ["files", "trash"]) {
    const h = harness(t, async (path) => {
      if (path === "/admin/document-groups") return { groups };
      const params = new URL(path, "http://test").searchParams;
      assert.equal(params.get("clientId"), "");
      assert.equal(params.get("deleted"), String(section === "trash"));
      return empty;
    }, "alpha", { section, source: "" });
    await h.browser.clients();
    await h.browser.load();
  }
});

test("switching file views keeps the search and does not reload the list", (t) => {
  const h = harness(t, () => assert.fail("unexpected request"));
  h.get("document-search").value = "预算";
  const [list, cards] = h.get("document-view").children;
  cards.onclick();
  assert.equal(h.get("document-results").classList["document-list"], false);
  assert.equal(cards.attributes["aria-pressed"], "true");
  list.onclick();
  assert.equal(h.get("document-results").classList["document-list"], true);
  assert.equal(cards.attributes["aria-pressed"], "false");
  assert.equal(h.get("document-search").value, "预算");
});

test("NAS browsing does not highlight all files", async (t) => {
  const h = harness(t, async () => ({ groups }), "", { section: "nas" });
  await h.browser.clients();
  assert.equal(h.get("documents-nav").attributes["aria-current"], "false");
});
