#!/usr/bin/env bash
set -Eeuo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
env_file="$project_dir/.env"
image_registry=''
usage() {
  cat <<'HELP'
nexus_office 一键部署

用法：./deploy.sh [--build] [--env-file PATH] [--registry HOST[/PREFIX]]

  --build          显式构建镜像（默认部署也会构建）
  --env-file PATH  使用指定配置文件；相对路径以执行目录为准
  --registry HOST[/PREFIX]  仅覆盖本次构建的 Python 镜像仓库，如 mirror.example.com/dockerhub
                           不含 https://；保留固定版本与摘要，不修改 Docker 全局配置
  -h, --help       显示帮助

首次执行自动从 .env.example 创建 .env。已有配置及数据卷会保留。
默认管理员账号为 admin，首次启动随机生成管理密码和编辑器密钥。
默认从 DaoCloud 拉取固定摘要的 Python 和 ONLYOFFICE Docs 10.0 镜像。
Debian 软件包和 pip 依赖使用清华镜像源。
需要 Docker 已启动，且 Docker Compose 支持 --wait 和 --wait-timeout。
HELP
}

fail() {
  printf '错误：%s\n' "$1" >&2
  exit 1
}

while (($#)); do
  case "$1" in
    --build) shift ;;
    --registry)
      [[ $# -ge 2 && -n "$2" ]] || fail '--registry 缺少镜像仓库地址。'
      image_registry="${2%/}"
      registry_host="${image_registry%%/*}"
      [[ "$image_registry" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*(:[0-9]+)?(/[a-z0-9][a-z0-9._-]*)*$ ]] \
        || fail '镜像仓库格式错误：使用域名[:端口][/路径]，不含协议、凭据或镜像标签。'
      [[ "$registry_host" == *.* || "$registry_host" == *:* || "$registry_host" == localhost ]] \
        || fail '镜像仓库须为完整域名、带端口的主机或 localhost。'
      shift 2
      ;;
    --env-file)
      [[ $# -ge 2 && -n "$2" ]] || fail '--env-file 缺少文件路径。'
      env_file="$2"
      [[ "$env_file" == /* ]] || env_file="$PWD/$env_file"
      shift 2
      ;;
    -h|--help) usage; exit 0 ;;
    *) fail "未知参数：$1；使用 --help 查看用法。" ;;
  esac
done

command -v docker >/dev/null 2>&1 || fail '未找到 Docker，请先安装 Docker Engine 或 Docker Desktop。'
docker info >/dev/null 2>&1 || fail '无法连接 Docker，请启动 Docker 并检查当前用户权限。'
docker compose version >/dev/null 2>&1 || fail '未找到 Docker Compose 插件。'
compose_help="$(docker compose up --help)"
[[ "$compose_help" == *--wait-timeout* ]] || fail '请更新 Docker Compose，使其支持 --wait-timeout。'

if [[ ! -e "$env_file" ]]; then
  [[ "$env_file" == "$project_dir/.env" ]] || fail '指定的配置文件不存在。'
  random_secret() {
    LC_ALL=C od -An -N24 -tx1 /dev/urandom | tr -d ' \n'
  }
  admin_password="$(random_secret)"
  editor_secret="$(random_secret)"
  (umask 077
    set -C
    while IFS= read -r line; do
      case "$line" in
        ADMIN_PASSWORD=) printf '%s%s\n' "$line" "$admin_password" ;;
        ONLYOFFICE_JWT_SECRET=) printf '%s%s\n' "$line" "$editor_secret" ;;
        *) printf '%s\n' "$line" ;;
      esac
    done < "$project_dir/.env.example" > "$env_file"
  )
  printf '已从 .env.example 初始化 .env，管理员账密保存在该文件中。\n'
fi
[[ -f "$env_file" && -r "$env_file" ]] || fail '配置文件不是可读取的普通文件。'
chmod 600 "$env_file"

compose=(docker compose --project-directory "$project_dir" --env-file "$env_file" -f "$project_dir/compose.yaml")
stage='校验配置'
on_error() {
  local status=$?
  printf '\n部署失败：%s。数据卷已保留。\n' "$stage" >&2
  "${compose[@]}" ps >&2 || true
  printf '查看日志：docker compose --env-file %q -f %q logs --tail 80 server editor\n' "$env_file" "$project_dir/compose.yaml" >&2
  exit "$status"
}
trap on_error ERR
trap 'printf "\n部署已中断。\n" >&2; exit 130' INT
trap 'printf "\n部署已终止。\n" >&2; exit 143' TERM

printf '[1/3] 校验部署配置\n'
"${compose[@]}" config --quiet
stage='构建镜像'
printf '[2/3] 构建管理服务镜像\n'
build_command=("${compose[@]}" build)
if [[ -n "$image_registry" ]]; then
  printf '基础镜像仓库：%s（固定版本与摘要）\n' "$image_registry"
  build_command+=(--build-arg "IMAGE_REGISTRY=$image_registry")
fi
BUILDX_NO_DEFAULT_ATTESTATIONS=1 "${build_command[@]}"
# The previous service labels can own the same container names and published port.
stage='检查旧版服务'
previous=()
containers="$("${compose[@]}" ps -a --format '{{.Service}} {{.ID}} {{.State}}')"
while read -r service id state; do
  case "$service" in
    files|oo) previous+=("$id") ;;
    server) ;;
    *) continue ;;
  esac
  if [[ "$service" != oo && "$state" == running ]]; then
    if ! docker exec "$id" python -Bc "from pathlib import Path; from nexus.database import connect_database; from nexus.database_switch import check_idle; import sys; sys.exit(0 if check_idle(connect_database(Path('/data'))) else 1)"; then
      [[ "$service" == server ]] || fail '无法确认旧版服务空闲，请先确认保存并退出编辑页再迁移。'
      printf '警告：无法确认服务空闲，将继续部署。服务重建可能中断编辑，未保存的修改可能丢失。\n' >&2
    fi
  fi
done <<< "$containers"
if ((${#previous[@]})); then
  docker stop "${previous[@]}"
  docker rm "${previous[@]}"
fi
stage='启动服务'
printf '[3/3] 等待编辑器就绪（最多 300 秒）。默认加载预生成资源。查看进度可运行 docker compose logs -f editor\n'
"${compose[@]}" up -d --no-build --wait --wait-timeout 300
stage='验证服务健康'
"${compose[@]}" exec -T server python - <<'PY'
import os
import urllib.request

for path in ("/health", "/ready"):
    with urllib.request.urlopen("http://editor" + path, timeout=10) as response:
        if response.status != 200:
            raise SystemExit("Health verification failed: " + path)
origin = os.environ["APP_ORIGIN"].rstrip("/")
print("首页：" + origin + "/")
print("设置：" + origin + "/settings")
print("接入文档：" + origin + "/docs")
print("局域网访问请将 127.0.0.1 换成服务器地址，端口不变。")
PY
printf '\nnexus_office 部署完成\n'
