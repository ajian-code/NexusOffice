# NexusOffice

NexusOffice 是可自行部署的在线 Office 工作台。它用 ONLYOFFICE Docs 编辑 Word、Excel 和 PowerPoint 文件，用 FastAPI 管理文稿、协作授权、历史版本和保存回执。工作台、编辑器和 API 共用一个端口。

- **在线协作**　新建或上传 DOCX、XLSX、PPTX，通过可重复使用的分享链接或一次性邀请共同编辑、只读预览。
- **文件存储**　默认使用 Docker 数据卷和 SQLite。可连接 SMB、NFS、HTTPS WebDAV、S3 或阿里云 OSS，并将数据库迁移到 PostgreSQL 或 MySQL。
- **业务接入**　通过 API 为用户签发文档授权，使用浏览器 SDK 嵌入编辑器。

[使用与运维手册](docs/guide.md) · [字体配置](fonts/README.md) · [Git 提交与同步流程](docs/git.md)

## 快速启动

安装并启动 Docker，使用 Linux 容器。Docker Compose 需支持 `--wait` 和 `--wait-timeout`。首次构建需要联网，部署机器无需单独安装 Python 或 Node.js。

```sh
git clone https://github.com/ajian-code/NexusOffice.git
cd NexusOffice
bash deploy.sh
```

直接运行 `bash deploy.sh` 即可。默认从 DaoCloud 拉取固定摘要的 Python 和 ONLYOFFICE 镜像，Debian 软件包和 pip 依赖使用清华镜像源。无需修改 Docker 全局设置或重启 Docker。`--registry` 仅覆盖本次构建的 Python 基础镜像仓库。

Windows 可在项目目录双击 `deploy.cmd`，macOS 也可双击 `deploy.command`。使用部署包时，先完整解压并保留隐藏文件，再运行对应的启动器。

首次启动会从 `.env.example` 生成 `.env`，自动填写管理员密码和编辑器密钥。**请直接运行启动器，保管好生成的 `.env`。** 仓库不含商业字体和预生成缓存。编辑器首次启动会生成资源，可能需要几分钟。

1. 执行 `docker compose ps`，确认 `server` 和 `editor` 均为 `healthy`。未就绪时用 `docker compose logs --tail 80 server editor` 查看日志。
2. 用 `.env` 中的 `ADMIN_USERNAME` 和 `ADMIN_PASSWORD` 登录[管理控制台](http://127.0.0.1:19061/settings)。
3. 打开[工作台](http://127.0.0.1:19061/workspace)，新建一份文档，输入内容并保存。等保存确认后关闭再打开，核对修改。第三方集成见[本机接入文档](http://127.0.0.1:19061/docs)。

默认端口 `19061` 绑定所有网卡，请限制在可信网络内。其他设备访问时，把 `127.0.0.1` 换成服务器地址。对外服务需配置 HTTPS、访问控制和 WebSocket 转发。更换端口时修改 `.env` 中的 `OFFICE_PORT`，再运行启动器。

## 维护和备份

| 操作 | 命令或说明 |
| --- | --- |
| 暂停和启动 | `docker compose stop`、`docker compose start` |
| 备份和校验 | `./ops.sh backup ../office-backup.zip`、`./ops.sh verify ../office-backup.zip` |
| 重新部署 | 先保存并退出编辑页，备份后在原目录运行 `bash deploy.sh` |
| 生成部署包 | 用 Python 3.11+ 执行 `python3 tools/package.py`，输出到 `output/nexus_office.zip` |

保留原来的 `.env`、Compose 项目名和数据卷 `nexus_office_document-data`。备份包含登录配置，NAS 原件需要单独备份。数据库迁移、NAS 权限、断线恢复和编辑器升级详见[使用与运维手册](docs/guide.md)。

## 本地开发与测试

开发环境需要 uv、Python 3.12–3.15 和 Node.js（推荐 24 或更高版本，完整版本范围见 `package.json`）。在 Git 源码目录按锁文件安装依赖并运行检查。

```sh
uv sync --locked
npm ci
uv run --locked python -m unittest discover -s tests
npm test
npm run lint
uv run --locked python tools/check_structure.py
npm run check:structure
```

| 目录 | 内容 |
| --- | --- |
| `app.py`、`nexus/` | FastAPI 入口、路由、业务服务和存储实现 |
| `templates/`、`static/` | 页面模板、工作台、管理控制台和浏览器 SDK |
| `onlyoffice/` | 编辑器与工作台之间的消息处理、保存恢复和代理配置 |
| `tools/`、`tests/`、`originals/` | 部署打包、结构检查、自动化测试与 Office 验收样本 |

## 许可证

项目代码使用 [Apache License 2.0](LICENSE)。ONLYOFFICE 镜像、第三方依赖和另行安装的字体遵循各自的许可条款。
