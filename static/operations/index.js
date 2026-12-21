import { $ } from "./common.js";
import { createController as createAudit } from "./audit.js";
import { createController as createStatus } from "./status.js";
import {
  bindAuditAction,
  bindAuditFilters,
  bindAuditSearch,
  bindAuditPrev,
  bindAuditNext,
  bindAuditRefresh,
  bindStatusRefresh,
  bindStatusPanel,
} from "./bindings.js";
export function createOperations(options) {
  const ctx = {
    state: {
      clientNames: new Map(),
      page: 1,
      revision: 0,
      searchTimer: undefined,
      statusBusy: false,
      auditTime: new Intl.DateTimeFormat("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      }),
    },
    deps: options,
  };
  ctx.audit = createAudit(ctx);
  ctx.status = createStatus(ctx);
  bindAuditAction(ctx);
  bindAuditFilters(ctx);
  bindAuditSearch(ctx);
  for (const id of ["audit-client", "audit-action", "audit-result"])
    $(id).onchange = () => {
      ctx.state.page = 1;
      ctx.audit.audit();
    };
  bindAuditPrev(ctx);
  bindAuditNext(ctx);
  bindAuditRefresh(ctx);
  bindStatusRefresh(ctx);
  bindStatusPanel(ctx);
  return {
    open(tab) {
      if (tab === "status") ctx.status.status();
      if (tab === "audit") ctx.audit.audit();
    },
    clients(clients) {
      ctx.state.clientNames.clear();
      for (const client of clients)
        ctx.state.clientNames.set(client.id, client.name);
      const selected = $("audit-client").value;
      $("audit-client").replaceChildren(new Option("所有来源应用", ""));
      for (const client of clients)
        $("audit-client").append(new Option(client.name, client.id));
      $("audit-client").value = selected;
    },
  };
}
