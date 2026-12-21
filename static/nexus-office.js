// Include as a classic script on the host page. No API credentials enter the browser.
(() => {
  const service = new URL(document.currentScript.src).origin;
  const active = new WeakSet();

  function open(frame, { url, id: grantId, fileId, mode }, onEvent = () => {}) {
    const target = new URL(url);
    if (!fileId || !grantId || target.origin !== service || target.pathname !== "/embed/" + grantId ||
        !["edit", "view"].includes(mode)) throw new Error("授权与服务地址不匹配");
    if (!frame.contentWindow || active.has(frame)) throw new Error("需要独立的 iframe");
    let pending, ready = false, closed = false, current = mode;

    function settle(error, data) {
      if (!pending) return;
      clearTimeout(pending.timer);
      const { resolve, reject } = pending;
      pending = null;
      if (error) reject(error);
      else resolve(data);
    }

    function receive(event) {
      const data = event.data;
      if (event.origin !== service || event.source !== frame.contentWindow ||
          data?.source !== "presentation-service" || data.fileId !== fileId || data.grantId !== grantId) return;
      if (data.type === "ready") ready = true;
      if (data.type === "expired" || (data.type === "error" && data.stage === "connection")) {
        ready = false;
        settle(new Error(data.message || "连接已中断"));
        if (data.type === "expired") destroy();
      } else if (data.type === "error" && pending && data.stage === pending.type &&
          (!data.requestId || data.requestId === pending.id)) {
        settle(Object.assign(new Error(data.message || "操作未确认"), { code: data.code }));
      } else if (data.type === "closed" && pending?.reply === "closed" && pending.id === data.requestId) {
        destroy();
        frame.remove();
        settle(null, data);
      } else if (pending && pending.id === data.requestId && pending.reply === data.type) {
        if (data.type === "viewModeChanged" && data.success) current = data.mode;
        settle(data.success === false ? new Error("视图切换失败") : null, data);
      }
      onEvent(data);
    }

    function destroy() {
      closed = true;
      active.delete(frame);
      window.removeEventListener("message", receive);
    }

    function send(type, reply, values = {}) {
      if (!ready || closed || pending) throw new Error("请等待编辑器就绪或当前操作完成");
      const id = crypto.randomUUID?.() ??
        Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => settle(new Error("操作未确认，请保留页面并重试")), type === "close" ? 130000 : 75000);
        pending = { id, type, reply, timer, resolve, reject };
        frame.contentWindow.postMessage({
          source: "presentation-host", type, fileId, grantId, requestId: id, ...values,
        }, service);
      });
    }

    active.add(frame);
    window.addEventListener("message", receive);
    frame.allow = "fullscreen; clipboard-read; clipboard-write";
    frame.src = target.href;
    return {
      async save() { return send("save", "saved"); },
      async setMode(next) {
        if (mode !== "edit" || !["view", "edit"].includes(next)) throw new Error("需要编辑授权");
        if (current === "edit" && next === "view") await send("save", "saved");
        return send("viewMode", "viewModeChanged", { mode: next, hostModeSwitch: false });
      },
      async close() { return send("close", "closed"); },
    };
  }

  window.NexusOffice = { open };
})();
