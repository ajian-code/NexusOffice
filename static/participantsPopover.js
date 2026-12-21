export function initializeParticipantsPopover(trigger, panel) {
  let closeTimer;
  const cancelClose = () => clearTimeout(closeTimer);
  const position = () => {
    const anchor = trigger.getBoundingClientRect();
    const width = panel.getBoundingClientRect().width;
    panel.style.top = `${anchor.bottom + 8}px`;
    panel.style.right = "auto";
    panel.style.left = `${Math.max(8, Math.min(anchor.right - width, window.innerWidth - width - 8))}px`;
  };
  const open = () => {
    cancelClose();
    if (trigger.hidden) return;
    panel.showPopover();
    position();
  };
  const scheduleClose = () => {
    cancelClose();
    closeTimer = setTimeout(() => {
      if (
        trigger.matches(":hover, :focus-visible") ||
        panel.matches(":hover, :focus-within")
      )
        return;
      panel.hidePopover();
    }, 200);
  };
  trigger.addEventListener("pointerenter", (event) => {
    if (event.pointerType !== "touch") open();
  });
  trigger.addEventListener("focus", () => {
    if (trigger.matches(":focus-visible")) open();
  });
  trigger.addEventListener("pointerleave", scheduleClose);
  trigger.addEventListener("blur", scheduleClose);
  panel.addEventListener("pointerenter", cancelClose);
  panel.addEventListener("pointerleave", scheduleClose);
  panel.addEventListener("focusin", cancelClose);
  panel.addEventListener("focusout", scheduleClose);
  panel.addEventListener("toggle", (event) => {
    trigger.setAttribute("aria-expanded", String(event.newState === "open"));
    if (event.newState === "open") position();
    else cancelClose();
  });
  window.addEventListener("resize", () => {
    if (panel.matches(":popover-open")) position();
  });
}
