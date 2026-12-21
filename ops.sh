#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

usage() {
  printf '用法：./ops.sh backup|verify|restore ARCHIVE [--env-file PATH]\n'
}
[[ "${1:-}" != --help && "${1:-}" != -h ]] || { usage; exit 0; }
[[ $# -ge 2 ]] || { usage; exit 1; }
operation="$1"
archive="$2"
shift 2
[[ "$operation" == backup || "$operation" == verify || "$operation" == restore ]] || { usage; exit 1; }
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
env_file="$project_dir/.env"
while (($#)); do
  case "$1" in
    --env-file) [[ $# -ge 2 ]] || exit 1; env_file="$2"; shift 2 ;;
    *) usage; exit 1 ;;
  esac
done
[[ "$env_file" == /* ]] || env_file="$PWD/$env_file"
[[ "$archive" == /* ]] || archive="$PWD/$archive"
[[ -f "$env_file" ]] || { printf '未找到环境文件。\n' >&2; exit 1; }
compose=(docker compose --project-directory "$project_dir" --env-file "$env_file" -f "$project_dir/compose.yaml")
"${compose[@]}" config --quiet
run=("${compose[@]}" run --rm --no-deps -T --entrypoint python server -m nexus.maintenance)
if [[ "$operation" != backup ]]; then
  [[ -f "$archive" ]] || { printf '未找到备份文件。\n' >&2; exit 1; }
  "${run[@]}" verify < "$archive"
  [[ "$operation" != verify ]] || { printf '备份校验通过。\n'; exit 0; }
else
  [[ ! -e "$archive" ]] || { printf '备份文件已存在，请使用新路径。\n' >&2; exit 1; }
fi

services=()
running_services="$("${compose[@]}" ps --services --status running)"
while IFS= read -r service; do
  [[ -z "$service" ]] || services+=("$service")
done <<< "$running_services"
if grep -qx server <<< "$running_services"; then
    "${compose[@]}" exec -T server python -Bc "from pathlib import Path; from nexus.database import connect_database; from nexus.database_switch import check_idle; import sys; sys.exit(0 if check_idle(connect_database(Path('/data'))) else 1)" \
      || { printf '仍有编辑或保存未确认，已取消停机。\n' >&2; exit 1; }
fi
temporary="$(mktemp "${archive}.XXXXXX")"
restore_pending=false
safety=''
cleanup() {
  local status=$?
  if [[ "$restore_pending" == true ]]; then
    printf '恢复未完成，正在回滚。\n' >&2
    "${compose[@]}" stop editor
    "${compose[@]}" stop server
    if "${run[@]}" restore < "$safety" > "$temporary"; then
      chmod 600 "$temporary"
      mv -- "$temporary" "$env_file"
    else
      printf '自动回滚失败，请使用恢复前备份：%s\n' "$safety" >&2
      services=()
      status=1
    fi
  fi
  rm -f -- "$temporary"
  if ((${#services[@]})); then
    "${compose[@]}" up -d --no-build --wait --wait-timeout 300 "${services[@]}" || status=1
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"${compose[@]}" stop editor
"${compose[@]}" stop server
if [[ "$operation" == backup ]]; then
  "${run[@]}" backup < "$env_file" > "$temporary"
  "${run[@]}" verify < "$temporary"
  mv -- "$temporary" "$archive"
  printf '备份完成：%s\n' "$archive"
else
  safety="$(mktemp "${archive}.before-restore-$(date +%Y%m%d-%H%M%S).XXXXXX")"
  "${run[@]}" backup < "$env_file" > "$safety"
  "${run[@]}" verify < "$safety"
  printf '恢复前备份：%s\n' "$safety"
  restore_pending=true
  "${run[@]}" restore < "$archive" > "$temporary"
  chmod 600 "$temporary"
  mv -- "$temporary" "$env_file"
  services=(server editor)
  "${compose[@]}" up -d --no-build --wait --wait-timeout 300 "${services[@]}"
  restore_pending=false
  services=()
  printf '恢复完成。\n'
fi
