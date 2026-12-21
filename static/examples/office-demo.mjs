// Local integration example for Node.js 20+. Use a test key and a test file.
// Production hosts must authenticate the user and check the file ACL on every grant.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { basename } from "node:path";

const { NEXUS_URL, NEXUS_CLIENT_ID, NEXUS_API_KEY } = process.env;
const origin = "http://127.0.0.1:19282";
const path = process.argv[2];
if (!NEXUS_URL || !NEXUS_CLIENT_ID || !NEXUS_API_KEY || !/\.(docx|xlsx|pptx)$/i.test(path))
  throw Error("请先设置 NEXUS_URL、NEXUS_CLIENT_ID、NEXUS_API_KEY，再传入测试文档路径。");
const service = new URL(NEXUS_URL).origin;
if (service !== NEXUS_URL || !/^https?:/.test(service)) throw Error("服务地址只填写协议、域名和端口");

async function post(route, body) {
  const headers = { "X-Client-Id": NEXUS_CLIENT_ID, Authorization: "Bearer " + NEXUS_API_KEY };
  if (typeof body === "string") headers["Content-Type"] = "application/json";
  const response = await fetch(service + "/api/v1/files" + route, {
    method: "POST", headers, body, redirect: "error",
  });
  if (!response.ok) throw Error("HTTP " + response.status + " " + (await response.json()).error);
  return response.json();
}

const data = new FormData();
data.set("file", new Blob([await readFile(path)]), basename(path));
const file = await post("", data);
const page = `<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>nexus office · 接入示例</title>
<style>body{margin:0;font:14px system-ui;color:#183356}header{padding:12px}button{margin-right:8px}
iframe{display:block;border:0;width:100%;height:calc(100dvh - 56px)}</style>
<header><button disabled id="save">保存</button><button disabled id="mode">预览</button>
<button disabled id="close">保存并关闭</button><span role="status">正在打开…</span></header>
<iframe title="Office 文档"></iframe><script src="${service}/static/nexus-office.js"></script>
<script type="module">
const status = document.querySelector("span");
const buttons = [...document.querySelectorAll("button")];
const enable = on => buttons.forEach(b => b.disabled = !on);
const user = location.pathname === "/2" ? "2" : "1";
try {
  const res = await fetch("/open/" + user, { method: "POST" });
  if (!res.ok) throw Error("授权失败，请核对调用方允许嵌入地址。");
  const editor = NexusOffice.open(document.querySelector("iframe"), await res.json(), e => {
    if (e.type === "ready") { enable(true); status.textContent = "协作者 " + user; }
    if (e.type === "saved") status.textContent = "已保存";
    if (e.type === "error" || e.type === "expired") status.textContent = e.message || e.code;
    if (e.type === "closed") status.textContent = "已关闭";
  });
  let preview = false;
  for (const button of buttons) button.onclick = async () => {
    enable(false);
    try {
      if (button.id === "close") { await editor.close(); return; }
      if (button.id === "save") await editor.save();
      if (button.id === "mode") {
        await editor.setMode(preview ? "edit" : "view");
        preview = !preview;
        button.textContent = preview ? "编辑" : "预览";
      }
    } catch (error) { status.textContent = error.message; }
    enable(true);
    buttons[0].disabled = preview;
  };
} catch (error) { status.textContent = error.message; }
</script></html>`;

createServer(async (req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("X-Frame-Options", "DENY");
  if ("http://" + req.headers.host !== origin) return res.writeHead(403).end();
  if (req.method === "GET" && ["/1", "/2"].includes(req.url))
    return res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }).end(page);
  if (req.method !== "POST" || req.headers.origin !== origin || !/^\/open\/[12]$/.test(req.url))
    return res.writeHead(403).end();
  const user = req.url.at(-1);
  try {
    const grant = await post("/" + file.id + "/grants", JSON.stringify({
      mode: "edit", parentOrigin: origin, userId: "demo-" + user, displayName: "协作者 " + user,
    }));
    res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(grant));
  } catch (error) {
    console.error(error.message);
    res.writeHead(502).end();
  }
}).listen(19282, "127.0.0.1", () => console.log(origin + "/1", origin + "/2"));
