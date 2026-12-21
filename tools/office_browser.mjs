// Run only against the disposable project created by office.py.
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { chromium } from "playwright";

const base = "http://127.0.0.1:19161";
const password = process.env.OFFICE_TEST_PASSWORD;
assert(password && process.argv[2], "Run ./office.py verify");
const browser = await chromium.launch({ channel: "chrome", headless: true });
// Keep each user's keyboard and IME in its own browser process.
const peerBrowser = await chromium.launch({ channel: "chrome", headless: true });
const admin = await browser.newPage();
let headers;

async function request(path, options) {
  const r = await admin.request.fetch(base + "/api/v1/files" + path, { headers, ...options });
  assert(r.ok(), "Test document request failed, HTTP " + r.status());
  return r;
}

async function open(root, i, context) {
  const grant = await (await request(root + "/grants", {
    method: "POST", data: { userId: "tester" + i, displayName: "测试" + i,
      mode: "edit", parentOrigin: base, allowDownload: true },
  })).json();
  context ??= await (i ? peerBrowser : browser).newContext({ viewport: { width: 1460, height: 950 }, locale: "zh-CN" });
  const p = await context.newPage();
  const url = new URL(grant.url);
  assert.equal(url.origin, base);
  await p.goto(url.href, { waitUntil: "domcontentloaded" });
  await p.waitForSelector("#editor:visible");
  await p.waitForSelector("#loading-overlay", { state: "hidden", timeout: 60000 });
  const frame = p.frames().find(f => f.url().includes("editor/main/"));
  assert(frame, "Editor frame missing");
  assert.equal(new URL(frame.url()).origin, base);
  const mod = await p.evaluate(() => /Mac/.test(navigator.platform) ? "Meta" : "Control");
  return { p, frame, mod, i, grant };
}

async function switchModes({ p, frame }) {
  await frame.evaluate(() => { window.proofFrame = true; });
  for (const mode of ["view", "edit"]) {
    await p.evaluate(mode => {
      document.querySelector("#editor").contentWindow.postMessage({
        MessageId: "Nexus_ViewMode", Values: { mode, requestId: "proof-" + mode },
      }, location.origin);
    }, mode);
    await frame.waitForFunction(edit => window.proofFrame &&
      (window.SSE || window.PE || window.DE).getController("Main").appOptions.isEdit === edit,
    mode === "edit", { timeout: 5000 });
  }
}

async function edit({ p, i, mod }, type) {
  if (type === "xlsx") {
    await p.mouse.click(123, 264 + 19 * i);
    await p.waitForTimeout(150);
    await p.keyboard.type(i ? "56020" : "=LET(cost,C1,LET(cost,cost*3,cost)+cost)*2+明细!B2", { delay: 23 });
    await p.keyboard.press("Enter");
    return;
  }
  if (type === "pptx") await p.mouse.dblclick(426, 295 + 105 * i, { delay: 60 });
  else await p.mouse.click(476, 363 + 42 * i);
  await p.waitForTimeout(150);
  await p.keyboard.press("End");
  await p.keyboard.press(mod + "+b");
  await p.keyboard.type("Proof" + i, { delay: 28 });
  await p.keyboard.press("Escape");
}

async function save({ p }) {
  await p.click("#save");
  await p.waitForFunction(() => !document.querySelector("#save").disabled ||
    !document.querySelector("#notice").hidden, null, { timeout: 45000 });
  assert(!await p.isVisible("#notice"), await p.innerText("#notice"));
  assert.match(await p.innerText("#save-status"), /已保存到本地/);
}

async function slides(users) {
  const [{ p, mod }] = users;
  await p.mouse.move(145, 273);
  await p.mouse.down();
  await p.waitForTimeout(240);
  await p.mouse.move(147, 485, { steps: 22 });
  await p.waitForTimeout(240);
  await p.mouse.up();
  await Promise.all(users.map(({ frame }) => frame.waitForFunction(() => {
    const api = window.PE.getController("Main").api;
    return api.getCurrentPage() === 1 && api.va.Pa.Lk().Ac.laj().some(s => s.name === "Chart 6");
  })));
  await save(users[0]);
  await p.mouse.click(145, 405);
  await p.keyboard.press(mod + "+d");
  await Promise.all(users.map(({ frame }) =>
    frame.waitForFunction(() => window.PE.getController("Main").api.getCountPages() === 3)));
  await save(users[0]);
}

async function sharedRedo(users, type) {
  const { p, mod } = users[0];
  const wait = (present) => Promise.all(users.map(({ frame }) => frame.waitForFunction(
    ({ type, present }) => {
      const api = (window.SSE || window.PE).getController("Main").api;
      const found = type === "xlsx"
        ? api.za.lc().JN(0, 0).Jha(true).includes("LET")
        : api.va.Pa.Lk().Ac.laj()[0].object.yc.content.aa[0].asc_getText().includes("Proof0");
      return found === present;
    }, { type, present }, { timeout: 8000 })));
  await wait(true);
  await p.keyboard.press(mod + "+z");
  await wait(false);
  await save(users[0]);
  await p.keyboard.press(mod + "+Shift+z");
  await wait(true);
}

async function recover(root, [{ p, frame, grant }, peer], type) {
  if (type === "xlsx") {
    await frame.evaluate(() => {
      const api = window.Asc.editor;
      api.asc_findCell("C15");
      api.aCb(window.AscCommon.Rr.Text, "114\t225\t=C15+D15\n336\t447\t=C16*D16");
    });
    // Wait for the paste to reach the peer before formatting the same range.
    await peer.frame.waitForFunction(() => window.Asc.editor.za.lc().JN(4, 15).Jha(true) === "=C16*D16");
    await frame.evaluate(() => {
      const api = window.Asc.editor;
      api.asc_findCell("C15:E16");
      api.asc_setCellBold(true);
    });
  } else {
    // Duplicating a slide leaves arrow keys bound to the thumbnail pane.
    await p.mouse.click(426, 295);
    await p.keyboard.press("Escape");
    const chooser = p.waitForEvent("filechooser");
    const image = await frame.evaluate(() => {
      const canvas = document.createElement("canvas");
      canvas.width = 126;
      canvas.height = 83;
      canvas.getContext("2d").fillRect(0, 0, 42, 28);
      window.PE.getController("Main").api.AddImage();
      return canvas.toDataURL().split(",")[1];
    });
    await (await chooser).setFiles({ name: "proof.png", mimeType: "image/png",
      buffer: Buffer.from(image, "base64") });
    await frame.waitForFunction(() =>
      window.PE.getController("Main").api.va.Pa.Lk().Ac.laj().length >= 7);
    await p.waitForTimeout(300);
    await p.keyboard.press("Escape");
    await frame.evaluate(() => {
      const api = window.PE.getController("Main").api;
      const slide = api.va.Pa.Lk();
      // The duplicated slide has five text boxes followed by an unnamed chart.
      slide.Ac.laj()[5].object.select(slide.Rh, 0);
      api.asc_enableKeyEvents(true);
      document.getElementById("area_id").focus();
      api.asc_getChartSettings();
    });
    // Chart properties are available before the coauthoring lock arrives.
    await p.waitForTimeout(450);
    await frame.evaluate(() => {
      const api = window.PE.getController("Main").api;
      const settings = api.asc_getChartSettings(true);
      settings.changeType(window.Asc.c_oAscChartTypeSettings.lineNormal);
      api.asc_applyChartSettings(settings);
    });
    await frame.waitForFunction(() => window.PE.getController("Main").api
      .asc_getChartSettings(true)?.getType() === window.Asc.c_oAscChartTypeSettings.lineNormal,
    null, { timeout: 6000 });
    await p.waitForTimeout(650);
    await p.keyboard.press("ArrowDown");
    await frame.waitForFunction(() => window.PE.getController("Main").api
      .va.Pa.Lk().Ac.laj()[5].object.y > 12.7, null, { timeout: 6000 });
  }
  await p.waitForTimeout(600);
  const context = p.context();
  await p.close();
  await request(root + "/grants/" + grant.id, { method: "DELETE" });
  const restored = await open(root, 0, context);
  const before = await (await request(root + "/download")).body();
  const download = restored.p.waitForEvent("download", { timeout: 15000 });
  await restored.p.click("#local-copy-download", { timeout: 8000 });
  await (await download).saveAs(join(process.argv[2], "recovered." + type));
  assert(before.equals(await (await request(root + "/download")).body()));
  await context.close();
}

async function exercise(type) {
  console.log("双人编辑和保存", type);
  const file = { name: "proof." + type, mimeType: "application/octet-stream",
    buffer: readFileSync("originals/sample." + type) };
  const root = "/" + (await (await request("", { method: "POST", multipart: { file } })).json()).id;
  const users = await Promise.all([0, 1].map(i => open(root, i)));
  await users[0].p.waitForTimeout(700);
  assert.equal(await users[0].p.locator("#toolbar .brand-wordmark").innerText(), "nexus office");
  await switchModes(users[0]);
  await Promise.all(users.map(u => edit(u, type)));
  if (type === "xlsx") {
    await Promise.all(users.map(({ frame }) => frame.waitForFunction(() => {
      const sheet = window.Asc.editor.za.lc();
      const f = new window.AscCommonExcel.EF("A1+0", null, sheet.model);
      return f.parse() && f.Uh()?.toString() === "842" && String(sheet.JN(0, 1).Jha(true)) === "56020";
    }, null, { timeout: 10000 })));
  }
  await users[0].p.waitForTimeout(500);
  if (type !== "docx") await sharedRedo(users, type);
  await Promise.all(users.map(save));
  if (type === "docx") {
    await Promise.all(users.map(async user => {
      const { keyboard } = user.p;
      await keyboard.insertText("续写X");
      await keyboard.press("ArrowLeft");
      await save(user);
      await keyboard.press("Delete");
      await keyboard.insertText("完成" + user.i);
    }));
    await Promise.all(users.map(save));
  }
  if (type === "xlsx") {
    // A peer edits a dependency after the formula has already been persisted.
    const { frame, p } = users[1];
    const input = frame.locator("#ce-cell-name");
    await input.fill("C1");
    await input.press("Enter");
    await p.waitForTimeout(250);
    await p.keyboard.type("120");
    await p.keyboard.press("Enter");
    await p.waitForTimeout(500);
    await save(users[1]);
  }
  if (type === "pptx") await slides(users);
  const data = await (await request(root + "/download")).body();
  writeFileSync(join(process.argv[2], file.name), data);
  if (type !== "docx") await recover(root, users, type);
  await Promise.all(users.map(({ p }) => p.close()));
}

try {
  await admin.goto(base);
  await admin.fill("#admin-password", password);
  await admin.click("#admin-login-submit");
  await admin.waitForSelector("#upload");
  headers = { Authorization: "Bearer " + await admin.evaluate(() =>
    sessionStorage.getItem("presentation:workspace")) };
  for (const type of ["xlsx", "pptx", "docx"]) await exercise(type);
} finally {
  await Promise.all([browser.close(), peerBrowser.close()]);
}
