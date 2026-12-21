export { $ } from "../ui.js";
export const base = "/admin/settings/storage";
export const imageTypes = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  gif: "image/gif",
  webp: "image/webp",
};
export function fileType(name) {
  const extension = name.split(".").pop().toLowerCase();
  if (["docx", "xlsx"].includes(extension)) return extension;
  if (extension === "pptx") return "ppt";
  if (imageTypes[extension]) return "image";
  if (extension === "pdf") return "pdf";
  if (["txt", "md", "json", "csv", "log", "yaml", "yml"].includes(extension))
    return "text";
  return "other";
}
export function icon(name) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  element.classList.add("icon");
  element.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(element.namespaceURI, "use");
  use.setAttribute("href", `/static/icons.svg#${name}`);
  element.append(use);
  return element;
}
export function action(label, handler, className = "text-button") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.onclick = handler;
  return button;
}
