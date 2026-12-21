export function initializeToken(ctx) {
  (async () => {
    if (!ctx.state.token) return ctx.view.loginScreen();
    try {
      await ctx.session.startManager();
    } catch (error) {
      if (error.code === "AUTH_REQUIRED" || error.code === "ADMIN_REQUIRED") {
        ctx.state.token = "";
        sessionStorage.removeItem(ctx.state.storageKey);
      }
      ctx.view.loginScreen(error.message);
    }
  })();
}

export function initializeErrors(ctx) {
  ctx.state.errors = {
    DATABASE_IN_USE: "请先保存并关闭所有编辑页面。",
    DATABASE_NOT_EMPTY: "目标库已有数据，请选择空库。",
    DATABASE_CONNECTION_FAILED: "连接失败，请检查地址、账号和 TLS 设置。",
    DATABASE_SWITCH_FAILED: "迁移失败，请检查建表和写入权限。",
    AUTH_REQUIRED: "登录已失效，请重新登录。",
    INVALID_CREDENTIALS: "管理员账户或密码不正确。",
    LOGIN_RATE_LIMITED: "尝试次数过多，请在 15 分钟后重试。",
    ADMIN_REQUIRED: "请使用管理员账户登录。",
    CLIENT_IN_USE: "仍有文稿正在编辑，请先保存并关闭。",
    CLIENT_EXISTS: "Client ID 已存在，请更换。",
    CLIENT_NOT_FOUND: "来源应用不存在，请刷新。",
    INVALID_INPUT: "请检查填写内容和地址格式。",
    ADMIN_DISABLE_DENIED: "服务工作台不能停用。",
    INVALID_ORIGIN: "请使用配置的服务地址。",
    STORAGE_SECRET_REQUIRED: "请输入存储密钥。",
    STORAGE_CHECK_FAILED: "连接失败，请检查地址、Bucket 和权限。",
    STORAGE_UNAVAILABLE: "存储不可用，请检查连接。",
    STORAGE_CONNECTION_NOT_FOUND: "存储连接不存在，请刷新设置。",
    STORAGE_CONNECTION_CHANGED: "此连接已被其他人修改，请刷新后重试。",
    STORAGE_LOCATION_CHANGED: "更新原连接不能更换存储类型、Bucket 或目录，请使用切换存储。",
    STORAGE_EXISTING_OBJECT_UNAVAILABLE: "新地址无法读取或校验已有文稿，原连接未修改。若为另一套存储，请使用切换存储。",
    OBJECT_STORAGE_REQUIRED: "请先连接对象存储。",
    STORAGE_ACCESS_DENIED: "权限不足，请检查 Bucket 权限。",
    STORAGE_OBJECT_NOT_FOUND: "文件不存在，请刷新。",
    STORAGE_MANAGED_OBJECT: "系统文稿目录受保护，请在文稿列表或历史版本中删除。",
    STORAGE_OBJECT_EXISTS: "文件重名，请更改名称。",
    FILE_TOO_LARGE: "文件超过大小上限。",
    DATABASE_BUSY: "服务暂时繁忙，请稍后重试。",
    REQUEST_RATE_LIMITED: "请求过于频繁，请稍后重试。",
  };
}
