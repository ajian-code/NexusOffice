import assert from "node:assert/strict";
import test from "node:test";
import { initializeDocumentBrowser } from "../static/workspace/initialization.js";

class Element {
  children = [];
  listeners = new Map();
  value = "";
  open = false;
  hidden = true;
  dataset = {};
  append(...children) {
    this.children.push(...children);
  }
  replaceChildren(...children) {
    this.children = children;
  }
  setAttribute() {}
  addEventListener(name, listener) {
    this.listeners.set(name, listener);
  }
  showModal() {
    this.open = true;
  }
  close(value) {
    this.returnValue = value;
    this.open = false;
    this.listeners.get("close")?.();
  }
}

async function harness(t, fail) {
  const nodes = new Map();
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  const original = Object.getOwnPropertyDescriptor(
    globalThis,
    "document",
  );
  globalThis.document = {
    getElementById: get,
    createElement: () => new Element(),
  };
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "document", original);
    else delete globalThis.document;
  });
  const calls = [];
  const file = {
    id: "one",
    name: "test.pptx",
    version: "before",
    size: 20,
    savedAt: 1,
  };
  const ctx = {
    state: { current: file, mode: "edit", workspaceAuth: "workspace" },
    view: { notice() {}, controls() {} },
    library: { renderFiles() {} },
    session: {
      close: async () => {
        calls.push("close");
        ctx.state.current = null;
        return true;
      },
      openFile: async (next, mode) => {
        calls.push(["open", next.version, mode]);
        ctx.state.current = next;
      },
    },
    transport: {
      api: async (path, options) => {
        if (path.endsWith("/versions"))
          return [{ id: "v1", source: "original", size: 20, currentRevision: 7 }];
        if (path.endsWith("/restore")) {
          assert.deepEqual(JSON.parse(options.body), { expectedRevision: 7 });
          assert.equal(
            ctx.state.current,
            null,
            "old editor must close before restoring",
          );
          calls.push("restore");
          if (fail) throw Error("another editor active");
          return { ...file, version: "restored" };
        }
        return { items: [file], total: 1 };
      },
    },
  };
  await initializeDocumentBrowser(ctx);
  return { get, ctx, calls, file };
}

for (const fail of [false, true]) {
  test(`history restore ${fail ? "failure reopens original editing mode" : "reopens only after restoring"}`, async (t) => {
    const { get, ctx, calls, file } = await harness(t, fail);
    await ctx.documents.showHistory(file);
    const restore =
      get("history-list").children[0].children[1].children[1];
    const action = restore.onclick();
    assert.equal(get("file-action-dialog").open, true);
    get("file-action-dialog").close("confirm");
    await action;
    assert.deepEqual(calls, [
      "close",
      "restore",
      ["open", fail ? "before" : "restored", fail ? "edit" : "view"],
    ]);
    assert.equal(get("history-dialog").open, fail);
    if (fail) {
      assert.equal(get("history-error").hidden, false);
      assert.match(get("history-error").textContent, /another editor/);
    }
  });
}
