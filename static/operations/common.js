export { $ } from "../ui.js";
export const actions = {
  request: "请求访问",
  editor_activity: "编辑活动",
  download_recovery: "下载恢复副本",
  admin_login: "管理员登录",
  login: "来源应用登录",
  logout: "退出登录",
  workspace_session: "验证登录状态",
  nas_save: "配置 NAS",
  nas_list: "浏览 NAS",
  nas_open: "打开 NAS 文件",
  recent_files: "最近打开",
  list_files: "查询文稿",
  details: "查询文稿详情",
  list_versions: "查询历史版本",
  list_grants: "查询授权",
  upload: "上传文稿",
  register_external_file: "接入外部文稿",
  put_file: "保存文稿",
  rename_file: "重命名",
  delete_file: "移入回收站",
  restore_file: "恢复文稿",
  purge_file: "永久删除",
  restore_version: "恢复版本",
  download: "下载文稿",
  download_version: "下载历史版本",
  embed_download: "授权下载",
  embed_context: "查询访问授权",
  check_file_info: "读取文稿信息",
  get_file: "读取文稿内容",
  create_client: "创建来源应用",
  list_clients: "查询来源应用",
  update_client: "修改来源应用",
  rotate_client_key: "轮换 Key",
  create_grant: "签发授权",
  renew_grant: "授权续期",
  revoke_grant: "撤销授权",
  refresh_session_token: "更新令牌",
  exchange: "兑换访问链接",
  launch: "打开文稿",
  close_session: "关闭文稿",
  lock_file: "文件锁",
  migrate_storage: "迁移文件",
  save_general_settings: "通用设置",
  get_settings: "查询设置",
  public_config: "查询服务配置",
  save_storage_settings: "存储设置",
  upload_storage_object: "上传存储对象",
  delete_storage_object: "删除存储对象",
  preview_storage_object: "预览存储对象",
  close_storage_preview: "关闭存储预览",
  test_storage_settings: "测试存储连接",
  purge_expired_file: "清理回收站",
  browse_storage: "浏览对象存储",
  download_storage_object: "下载存储对象",
  service_status: "查询运行状态",
  caller_usage: "查询来源应用用量",
};

export const userName = (event) =>
  event.display_name ||
  event.actor ||
  (event.status === 401 ? "未认证" : "身份未记录");

export const documentName = (event) =>
  event.file_name ||
  (event.file_id
    ? `文稿 ${event.file_id.slice(0, 8)}`
    : ["exchange", "launch", "close_session", "refresh_session_token"].includes(
          event.action,
        )
      ? "文稿未记录"
      : "—");

export const modeName = (event) =>
  ({ view: "预览", edit: "编辑" })[event.mode] || "";
