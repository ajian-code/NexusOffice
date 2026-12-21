"use strict";

const serviceConfig = document.querySelector("[data-service-config]");
const client = new URLSearchParams(location.search).get("client");
if (/^[A-Za-z0-9_-]{1,64}$/.test(client || ""))
  serviceConfig.textContent = serviceConfig.textContent.replace("platform-a", client);
for (const sample of document.querySelectorAll("#quickstart code, #sdk code"))
  sample.textContent = sample.textContent.replaceAll("https://slides.example.com", location.origin);
document
  .querySelectorAll("[data-service-url]")
  .forEach((element) => (element.textContent = location.origin));

document.querySelectorAll(".docs-code").forEach((block) => {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "docs-copy";
  button.textContent = "复制";
  button.setAttribute(
    "aria-label",
    `复制 ${block.querySelector(".docs-code-head").textContent.trim()} 示例`,
  );
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(
        block.querySelector("code").textContent,
      );
      button.textContent = "已复制";
    } catch {
      const selection = getSelection();
      const range = document.createRange();
      range.selectNodeContents(block.querySelector("code"));
      selection.removeAllRanges();
      selection.addRange(range);
      button.textContent = "请手动复制";
    }
    setTimeout(() => (button.textContent = "复制"), 2000);
  };
  block.querySelector(".docs-code-head").append(button);
});

const links = Array.from(document.querySelectorAll(".docs-sidebar a"));
const sections = links.map((link) =>
  document.querySelector(link.getAttribute("href")),
);
const filter = document.getElementById("chapter-filter");
filter.oninput = () => {
  const query = filter.value.trim().toLowerCase();
  for (const link of links)
    link.hidden = ![link.textContent, link.hash.slice(1)].some((value) => value.toLowerCase().includes(query));
  document.getElementById("chapter-empty").hidden = links.some((link) => !link.hidden);
};
filter.onkeydown = (event) => {
  if (event.key === "Enter") links.find((link) => !link.hidden)?.click();
};
let scheduled = false;
function updateNavigation() {
  let current = sections[0];
  sections.forEach((section) => {
    if (section.getBoundingClientRect().top <= 130) current = section;
  });
  links.forEach((link) => {
    if (link.hash === "#" + current.id)
      link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  });
  scheduled = false;
}
addEventListener(
  "scroll",
  () => {
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(updateNavigation);
    }
  },
  { passive: true },
);
updateNavigation();
