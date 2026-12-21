import { json } from "../ui.js";
function recent(ctx, opened) {
  try {
    const key = ctx.state.recentKey;
    if (!key) return [];
    const ids = JSON.parse(window.localStorage.getItem(key) || "[]")
      .filter(id => typeof id === "string" && /^[0-9a-f]{32}$/.test(id) && id !== opened);
    if (opened) {
      ids.unshift(opened);
      window.localStorage.setItem(key, JSON.stringify(ids.slice(0, 20)));
    }
    return ids.slice(0, 20);
  } catch { return []; }
}

export async function initializeDocumentBrowser(ctx) {
  ctx.remember = id => recent(ctx, id);
  const { createDocumentBrowser } = await import("../document-browser/index.js");
  ctx.documents = createDocumentBrowser({
    api: (path, options = {}) =>
      ctx.transport.api(path, options, ctx.state.workspaceAuth),
    token: () => ctx.state.workspaceAuth,
    format: ctx.state.format,
    source: ctx.state.section === "files" ? ctx.state.embedOptions.get("source") : null,
    section: ctx.state.section,
    onList: (items, total) => {
      ctx.state.files = items;
      ctx.state.fileTotal = total;
      ctx.library.renderFiles();
    },
    recent: () => recent(ctx),
    onOpen: (file, mode) => file.nas ? ctx.openNas(file.nas, mode) : ctx.session.openFile(file, mode),
    onNavigate: (clientId, trash) => {
      if (ctx.state.section === "trash" && !trash)
        location.assign("/workspace/files?source=" + encodeURIComponent(clientId));
      else ctx.library.goHome(trash, clientId);
    },
    onChanged: (file) => {
      if (ctx.state.current?.id !== file.id) return;
      ctx.state.current = file;
      ctx.view.controls();
    },
    restoreVersion: (file, version) => restoreVersion(ctx, file, version),
    notice: ctx.view.notice,
  });
}

async function restoreVersion(ctx, file, version) {
  const reopen = ctx.state.current?.id === file.id;
  const previousMode = ctx.state.mode;
  if (reopen && !(await ctx.session.close()))
    throw new Error("正在处理文稿，请稍后恢复版本。");
  let restored;
  try {
    restored = await ctx.transport.api(
      `/files/${file.id}/versions/${version.id}/restore`,
      json({ expectedRevision: version.currentRevision }),
      ctx.state.workspaceAuth,
    );
    return restored;
  } finally {
    if (reopen)
      await ctx.session.openFile(
        restored || file,
        restored ? "view" : previousMode,
      );
  }
}

export function initializeErrors(ctx) {
  ctx.state.errors = {
    AUTH_REQUIRED: "登录已失效，请重新登录。",
    INVALID_CREDENTIALS: "调用方或密钥错误。",
    SESSION_EXPIRED: "授权已失效，请重新获取链接。",
    SHARE_EXPIRED: "分享链接已撤销或过期，请联系分享者。",
    SHARE_CHANGED: "分享权限已更新，请重新打开链接。",
    SHARE_PASSWORD: "提取码不正确，请重新输入。",
    SHARE_READ_ONLY: "你只有查看权限，无法创建编辑链接。",
    LOGIN_RATE_LIMITED: "尝试次数过多，请稍后重试。",
    TICKET_EXPIRED: "链接已失效，请重新获取。",
    EDITOR_LOCK_MISMATCH: "编辑锁已失效，请保留当前页面并下载副本。",
    SAVE_UNCONFIRMED: "保存未确认，请保留当前页面并重试。",
    EDITOR_UNAVAILABLE: "编辑器不可用，请稍后重试。",
    UNSUPPORTED_FORMAT: "请选择 DOCX、XLSX 或 PPTX 文件。",
    FORMAT_CHANGE_FORBIDDEN: "重命名时请保留原扩展名。",
    INVALID_DOCX: "请选择有效的 DOCX。",
    INVALID_XLSX: "请选择有效的 XLSX。",
    INVALID_PPTX: "请选择有效的 PPTX。",
    FILE_TOO_LARGE: "文件超过大小上限。",
    INVALID_INPUT: "请检查输入内容。",
    READ_ONLY: "仅有预览权限。",
    DOWNLOAD_DENIED: "无下载权限。",
    FILE_NOT_FOUND: "文稿已删除或无权访问。",
    ORIGIN_NOT_ALLOWED: "嵌入地址未授权。",
    INVALID_ORIGIN: "访问地址未授权，请使用配置地址。",
    EXTERNAL_READ_ONLY: "缺少保存接口，仅可预览。",
    BUSINESS_AUTH_REQUIRED: "请从所属业务系统授权后编辑此文稿。",
    EXTERNAL_AUTH_REJECTED: "业务系统拒绝文件访问授权，请返回业务系统重新授权；如有恢复副本，请下载保留。",
    EXTERNAL_FILE_UNAVAILABLE: "文件读写失败，请检查调用方接口。",
    EXTERNAL_VERSION_CONFLICT: "业务文稿已有新版本，请下载恢复副本并在业务系统核对合并，勿直接覆盖。",
    EXTERNAL_PROTOCOL_ERROR: "文件接口的版本或大小有误。",
    EXTERNAL_FILE_BUSY: "仍有有效编辑会话（可能暂时断线），请协调结束后再刷新版本。",
    SAVE_IN_PROGRESS: ctx.label(
      "The document is being saved. Wait for saving to finish and retry.",
      "文稿正在保存，请等待保存完成后重试。",
    ),
    EXTERNAL_RECOVERY_REQUIRED: "有未确认的恢复副本，请先在业务系统核对并处理，再刷新版本。",
    STORAGE_UNAVAILABLE: "存储不可用，请检查连接。",
    STORAGE_CHECK_FAILED: "存储文件校验失败，请检查对象内容或恢复备份。",
    FILE_IN_USE: "文稿正在编辑，请所有编辑者退出后重试。",
    FILE_VERSION_CONFLICT: "文稿已有新版本，请重新打开历史版本列表后确认恢复。",
    VERSION_NOT_FOUND: "版本已清理，请刷新历史版本。",
    VERSION_PROTECTED: "上传原件及与当前内容相同的版本不能删除，请刷新历史版本。",
    FILE_QUOTA_EXCEEDED: "文稿数量已满，请调整限额。",
    STORAGE_QUOTA_EXCEEDED: "空间已满，请清理回收站或调整限额。",
    SESSION_QUOTA_EXCEEDED: "会话已满，请关闭其他文稿。",
    EDITOR_CAPACITY_EXCEEDED: "编辑器已满，请关闭其他文稿。",
    DOCUMENT_CAPACITY_EXCEEDED:
      "当前文稿的协同连接已满，请等待其他成员退出后重试。",
    EDITOR_ALREADY_OPEN: "此授权已在另一个页面打开，请从平台重新进入。",
    RECOVERY_STORAGE_FULL:
      "恢复空间已满，修改尚未保存。请保留当前页面并联系管理员。",
    RECOVERY_STORAGE_UNAVAILABLE:
      "恢复存储不可用，修改尚未保存。请保留当前页面并重试。",
    RECOVERY_NOT_FOUND: "恢复副本不存在或已过期。",
    CHART_FIDELITY_CONFLICT:
      "图表发生了无法保真保存的变化，当前版本未覆盖。请下载恢复副本保留修改，并使用 PowerPoint 核对处理图表；恢复副本不保证图表和公式完整。",
    CHART_FIDELITY_BUSY: "图表保真校验繁忙，修改尚未保存，请稍后重试。",
    CHART_FIDELITY_UNAVAILABLE: "图表保真校验暂不可用，修改尚未保存，请稍后重试。",
    REQUEST_RATE_LIMITED: "请求过于频繁，请稍后重试。",
    DATABASE_BUSY: "服务暂时繁忙，请稍后重试。",
  };
}
