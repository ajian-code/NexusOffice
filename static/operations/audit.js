import { textElement } from "../ui.js";
import { $, actions, userName, documentName, modeName } from "./common.js";

function details(ctx, event) {
  const fields = [
    ["操作", actions[event.action] || event.action],
    ["时间", ctx.state.auditTime.format(new Date(event.created_at * 1000))],
    ["用户", userName(event)],
    ["用户 ID", event.actor || "—"],
    [
      "来源应用",
      ctx.state.clientNames.get(event.client_id) || event.client_id || "—",
    ],
    ["Client ID", event.client_id || "—"],
    ...(event.file_id || event.file_name || documentName(event) !== "—"
      ? [
          ["文稿", documentName(event)],
          ["文稿 ID", event.file_id || "—"],
        ]
      : []),
    ...(modeName(event) ? [["模式", modeName(event)]] : []),
    ...(event.grant_id ? [["授权 ID", event.grant_id]] : []),
    ["结果", `${event.status >= 400 ? "失败" : "成功"} · HTTP ${event.status}`],
    ...(event.error ? [["错误", event.error]] : []),
    ["来源 IP", event.address || "—"],
    ["请求 ID", event.request_id],
  ];
  $("audit-details").replaceChildren();
  for (const [label, value] of fields) {
    const pair = document.createElement("div");
    pair.append(textElement("dt", label), textElement("dd", value));
    $("audit-details").append(pair);
  }
  $("audit-copy").onclick = async () => {
    try {
      await navigator.clipboard.writeText(
        fields.map(([label, value]) => `${label}: ${value}`).join("\n"),
      );
      $("audit-copy").textContent = "已复制";
    } catch {
      $("audit-copy").textContent = "复制失败";
      $("audit-copy").title = "请检查剪贴板权限。";
    }
  };
  $("audit-copy").textContent = "复制记录";
  $("audit-copy").title = "";
  $("audit-dialog").showModal();
}

function renderEvent(ctx, event) {
  const row = textElement("article", "", "audit-row");
  const operation = textElement("div", "", "audit-operation");
  operation.append(
    textElement("strong", actions[event.action] || event.action),
    textElement(
      "time",
      ctx.state.auditTime.format(new Date(event.created_at * 1000)),
    ),
  );
  const target = textElement("div", "", "audit-target");
  const name = textElement("span", documentName(event));
  name.title = event.file_name || event.file_id || "";
  target.append(name);
  if (modeName(event)) target.append(textElement("small", modeName(event)));
  const identity = textElement("div", "", "audit-identity");
  identity.append(
    textElement("span", userName(event)),
    textElement(
      "small",
      ctx.state.clientNames.get(event.client_id) || event.client_id || "—",
    ),
  );
  const resultLabel = event.status >= 400 ? `失败 · ${event.status}` : "成功";
  const resultState = textElement(
    "span",
    resultLabel,
    event.status >= 400 ? "status-failed" : "status-ok",
  );
  resultState.title = event.error;
  const trace = textElement("button", "详情", "audit-trace text-button");
  trace.type = "button";
  trace.setAttribute(
    "aria-label",
    `${actions[event.action] || event.action} · ${documentName(event)} · 详情`,
  );
  trace.onclick = () => details(ctx, event);
  row.append(operation, target, identity, resultState, trace);
  return row;
}

async function audit(ctx) {
  const generation = ++ctx.state.revision;
  const query = new URLSearchParams({
    page: ctx.state.page,
    pageSize: 30,
    clientId: $("audit-client").value,
    action: $("audit-action").value,
    important: $("audit-result").value === "important",
    failed: $("audit-result").value === "failed",
    search: $("audit-search").value,
  });
  $("audit-results").setAttribute("aria-busy", "true");
  try {
    const result = await ctx.deps.api(`/admin/audit?${query}`);
    if (generation !== ctx.state.revision) return;
    if (!result.items.length && ctx.state.page > 1) {
      ctx.state.page--;
      return ctx.audit.audit();
    }
    if (!$("audit-panel").hidden) ctx.deps.notice();
    $("audit-results").replaceChildren();
    for (const event of result.items) {
      $("audit-results").append(renderEvent(ctx, event));
    }
    if (!result.items.length)
      $("audit-results").append(
        textElement("p", "无匹配记录", "operations-empty"),
      );
    $("audit-page").textContent =
      `${result.total} 条 · ${ctx.state.page} / ${Math.max(1, Math.ceil(result.total / 30))}`;
    $("audit-prev").disabled = ctx.state.page === 1;
    $("audit-next").disabled = ctx.state.page * 30 >= result.total;
  } catch (error) {
    ctx.deps.notice(error.message, true);
  } finally {
    if (generation === ctx.state.revision)
      $("audit-results").setAttribute("aria-busy", "false");
  }
}

export function createController(ctx) {
  return { audit: audit.bind(null, ctx) };
}
