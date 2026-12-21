import { $, actions } from "./common.js";
export function bindAuditPrev(ctx) {
  $("audit-prev").onclick = () => {
    ctx.state.page--;
    ctx.audit.audit();
  };
}

export function bindAuditNext(ctx) {
  $("audit-next").onclick = () => {
    ctx.state.page++;
    ctx.audit.audit();
  };
}

export function bindAuditRefresh(ctx) {
  $("audit-refresh").onclick = () => ctx.audit.audit();
}

export function bindStatusRefresh(ctx) {
  $("status-refresh").onclick = () => ctx.status.status();
}

export function bindStatusPanel(ctx) {
  setInterval(() => {
    if (!$("status-panel").hidden && !document.hidden) ctx.status.status();
  }, 30000);
}

export function bindAuditAction(ctx) {
  for (const [value, label] of Object.entries(actions)) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    $("audit-action").append(option);
  }
}

export function bindAuditFilters(ctx) {
  $("audit-filters").onsubmit = (event) => event.preventDefault();
}

export function bindAuditSearch(ctx) {
  $("audit-search").oninput = () => {
    clearTimeout(ctx.state.searchTimer);
    ctx.state.searchTimer = setTimeout(() => {
      ctx.state.page = 1;
      ctx.audit.audit();
    }, 200);
  };
}
