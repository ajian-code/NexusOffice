import { draftKey } from "./draft.js";

const lifetime = 86400000;

// Same writer as Download As in Docs 10.0. Inline the image pixels while the
// original session is still available. Never keep temporary media URLs as keys.
export function serialize({ api, win }) {
  const previous = win.IsEmbedImagesInInternalFormat;
  try {
    win.IsEmbedImagesInInternalFormat = true;
    const bytes = win.SSE ? new win.AscCommonExcel.ym(api.Ld).UK(true) : api.va.YVh(true);
    if (!bytes?.length || !ArrayBuffer.isView(bytes)) throw new Error("Writer unavailable");
    return bytes;
  } finally {
    if (previous === undefined) delete win.IsEmbedImagesInInternalFormat;
    else win.IsEmbedImagesInInternalFormat = previous;
  }
}

// Keep conversion, authentication and delivery on the native download path.
// Only substitute the payload for this synchronous call, never the live model.
export function download({ api, win }, bytes) {
  const type = win.SSE ? "XLSX" : "PPTX";
  const format = win.Asc.c_oAscFileType[type];
  const writer = win.SSE ? "lqg" : "n3f";
  const magic = win.SSE ? "XLSY;v10;" : "PPTY;v10;";
  if (typeof api[writer] !== "function" || !format ||
      !bytes.length || String.fromCharCode(...bytes.slice(0, magic.length)) !== magic)
    throw new Error("Incompatible editor");
  const own = Object.hasOwn(api, writer), original = api[writer];
  let sent = false;
  try {
    api[writer] = (action, options, params, payload) => {
      if (sent || params.c !== "save" || params.outputformat !== format || !params.nobase64)
        throw new Error("Unexpected download");
      params.title = "recovered-" + window.fileInfo.BaseFileName;
      payload.data = new win.Uint8Array(bytes);
      sent = true;
    };
    api.asc_DownloadAs(new win.Asc.asc_CDownloadOptions(format));
  } finally {
    if (own) api[writer] = original;
    else delete api[writer];
  }
  if (!sent) throw new Error("Download unavailable");
}

function openDatabase() {
  return new Promise((resolve, reject) => {
    const request = window.indexedDB.open("office-recovery", 1);
    request.onupgradeneeded = () => {
      const store = request.result.createObjectStore("copies", { keyPath: "id" });
      store.createIndex("time", "time");
      store.createIndex("scope", ["scope", "time"]);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function transaction(db, run) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction("copies", "readwrite", { durability: "strict" });
    const request = run(tx.objectStore("copies"));
    tx.oncomplete = () => resolve(request?.result);
    tx.onabort = () => reject(tx.error);
  });
}

async function vault(secret, report) {
  const { key, scope } = await draftKey(secret);
  const db = await openDatabase();
  const id = crypto.randomUUID();
  const copies = new Map();
  function publish() {
    report({ copies: Array.from(copies, ([id, time]) => ({ id, time })) });
  }
  await transaction(db, store => {
    const old = store.index("time").openCursor(window.IDBKeyRange.upperBound(Date.now() - lifetime));
    old.onsuccess = () => {
      if (!old.result) return;
      old.result.delete();
      old.result.continue();
    };
    // Only expose timestamps to the workspace. Read one encrypted file on demand.
    const range = window.IDBKeyRange.bound([scope, Date.now() - lifetime], [scope, Number.MAX_SAFE_INTEGER]);
    const found = store.index("scope").openKeyCursor(range);
    found.onsuccess = () => {
      if (!found.result) return;
      copies.set(found.result.primaryKey, found.result.key[1]);
      found.result.continue();
    };
  });
  publish();
  const cipher = (id, time, iv) => ({ name: "AES-GCM", iv,
    additionalData: new window.TextEncoder().encode("office-copy:" + id + ":" + time) });
  return {
    async write(bytes, valid) {
      const time = Date.now(), iv = crypto.getRandomValues(new Uint8Array(12));
      const data = await crypto.subtle.encrypt(cipher(id, time, iv), key, bytes);
      if (valid()) await transaction(db, store => {
        store.put({ id, scope, time, iv, data });
        // Hand off the commit now. Waiting for a success callback risks losing
        // the last change when the renderer is terminated between the two.
        store.transaction.commit?.();
      });
    },
    clear: () => transaction(db, store => store.delete(id)),
    async read(name, remove) {
      if (!copies.has(name)) return;
      // Check and discard in one transaction. Another tab may have edited since the list was shown.
      const item = await transaction(db, store => {
        const request = store.get(name);
        request.onsuccess = () => {
          const entry = request.result;
          if (!entry || entry.scope !== scope || entry.time !== copies.get(name) ||
              entry.time <= Date.now() - lifetime) store.transaction.abort();
          else if (remove) store.delete(name);
        };
        return request;
      });
      if (remove) {
        copies.delete(name);
        publish();
      } else {
        const plain = await crypto.subtle.decrypt(cipher(name, item.time, item.iv), key, item.data);
        return new Uint8Array(plain);
      }
    },
  };
}

// One pending revision per tab. Late encryption, lock replies or receipts must
// never replace or acknowledge a newer edit.
export function checkpoints(capture, storage, failed) {
  let version = 0, saved = 0, queued = 0, receipt, timer, next = 0, writing;
  function commit() {
    clearTimeout(timer);
    timer = null;
    const change = version;
    writing = (async () => {
      try {
        const start = performance.now();
        const bytes = capture();
        next = performance.now() + Math.min(800, Math.max(65, (performance.now() - start) * 12));
        await (await storage).write(bytes, () => {
          // Keep the last completed snapshot even during continuous typing.
          if (saved >= change || queued >= change) return false;
          queued = change;
          return true;
        });
        return true;
      } catch {
        if (change === version && saved < change) failed();
        return false;
      }
    })();
  }
  return {
    get pending() { return saved < version; },
    changed() {
      version++;
      if (timer != null) return;
      const delay = next - performance.now();
      if (delay > 0) timer = setTimeout(commit, delay);
      else {
        // Capture at the end of this edit, before the next input or frame teardown.
        timer = 0;
        Promise.resolve().then(() => { if (timer === 0) commit(); });
      }
    },
    finish() {
      if (timer != null) commit();
      return writing;
    },
    flushed(id) { receipt = { id, version }; },
    async persisted(id) {
      if (!receipt || receipt.id !== id || receipt.version !== version) return;
      saved = version;
      clearTimeout(timer);
      timer = null;
      const db = await storage;
      if (db && version === saved) await db.clear().catch(failed);
    },
  };
}

export function protect(editor, post) {
  const { win, api } = editor;
  const secret = window.fileInfo?.NexusDraftKey;
  if ((!win.SSE && !win.PE) || !secret || window.fileInfo.DisableExport !== false) return;
  const report = values => post("Nexus_Copies", values);
  const failed = () => report({ error: "storage" });
  // HTTP on a LAN supports online saves, but has no Web Crypto for local copies.
  if (!window.crypto?.subtle) return;
  let unavailable = false;
  const storage = vault(secret, report).catch(() => {
    unavailable = true;
    failed();
    return null;
  });
  const state = checkpoints(() => serialize(editor), storage, failed);
  api.asc_registerCallback("asc_onDocumentModifiedChanged", () => {
    if (!unavailable && editor.main.appOptions.isEdit && api.isDocumentModified()) state.changed();
  });
  // Flush the trailing edit of a burst at the input boundary, even if the
  // adaptive timer has not expired yet. Avoid a full export on each typed key.
  win.addEventListener("keyup", event => {
    if (event.key?.startsWith("Arrow") || event.key === "Enter" || event.ctrlKey || event.metaKey)
      state.finish();
  });
  for (const action of ["offline", "beforeunload", "pagehide", "pointerup", "compositionend"])
    win.addEventListener(action, state.finish);
  win.addEventListener("visibilitychange", () => { if (win.document.hidden) state.finish(); });
  state.action = async ({ id, operation }) => {
    if (!["download", "remove"].includes(operation)) return;
    try {
      const bytes = await (await storage).read(id, operation === "remove");
      if (bytes && !win.closed) download(editor, bytes);
    } catch {
      report({ error: "download" });
    }
  };
  return state;
}
