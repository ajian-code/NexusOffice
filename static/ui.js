const dateTime = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

export function formatDateTime(value) {
  return dateTime.format(new Date(value));
}

export async function readJson(response) {
  try {
    return await response.json();
  } catch {
    throw Object.assign(
      new Error(
        response.ok
          ? "服务响应异常，请重试。"
          : `服务暂不可用（${response.status}），请稍后重试。`,
      ),
      { code: "INVALID_RESPONSE" },
    );
  }
}

export function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  const unit = bytes < 1024 ** 2 ? "KB" : bytes < 1024 ** 3 ? "MB" : "GB";
  const divisor = { KB: 1024, MB: 1024 ** 2, GB: 1024 ** 3 }[unit];
  return `${(bytes / divisor).toFixed(1)} ${unit}`;
}

export const $ = (id) => document.getElementById(id);
export const json = (body, method = "POST") => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
export async function requestJson(path, options, token, errors) {
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response;
  try {
    response = await fetch(`/api/v1${path}`, { ...options, headers });
  } catch {
    throw Object.assign(new Error("连接暂时中断，请稍后重试。"), {
      code: "NETWORK_ERROR",
    });
  }
  if (response.status === 204) return null;
  const data = await readJson(response);
  if (!response.ok)
    throw Object.assign(
      new Error(errors[data.error] || "操作未完成，请重试。"),
      { code: data.error },
    );
  return data;
}

export function documentSymbol(element, name) {
  const ext = name.split(".").pop().toLowerCase();
  const icon = ext === "xlsx" ? "file-grid" : ext === "docx" ? "file-text" : "presentation";
  element.classList.add("type-" + ext);
  element.innerHTML = '<svg class="icon"><use href="/static/icons.svg#' + icon + '"></use></svg>';
}

export function textElement(tag, value, className = "") {
  const element = document.createElement(tag);
  element.textContent = value;
  element.className = className;
  return element;
}

export function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
}

export function randomId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, "0"));
  return [hex.slice(0, 4), hex.slice(4, 6), hex.slice(6, 8), hex.slice(8, 10), hex.slice(10)]
    .map((part) => part.join("")).join("-");
}
