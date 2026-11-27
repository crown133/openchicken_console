#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
venv_dir="$project_dir/.venv"
python_bin="$venv_dir/bin/python"
requirements="$project_dir/requirements.txt"
robot_config="$project_dir/console/config/observers/openchicken1.host.json"

# Keep ROS/Conda Python paths out of this process and its virtual environment.
unset PYTHONPATH PYTHONHOME
export PYTHONNOUSERSITE=1

if [[ ! -x /usr/bin/python3 ]]; then
    echo "未找到系统 Python，请先安装 Python 3.10 或更新版本。" >&2
    exit 1
fi
/usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "需要 Python 3.10 或更新版本")'

if [[ ! -f "$robot_config" ]]; then
    echo "缺少本机机器人连接配置：$robot_config" >&2
    echo "请先配置 openchicken1；私有连接配置不随 Git 分发。" >&2
    exit 1
fi

if [[ ! -x "$python_bin" ]]; then
    echo "正在使用系统 Python 创建 .venv…"
    if ! /usr/bin/python3 -m venv "$venv_dir"; then
        echo "虚拟环境创建失败，请检查系统是否已安装 python3-venv。" >&2
        exit 1
    fi
fi

requirements_hash="$(sha256sum "$requirements" | cut -d ' ' -f 1)"
installed_hash="$(cat "$venv_dir/.requirements.sha256" 2>/dev/null || true)"
if [[ "$requirements_hash" != "$installed_hash" ]] || ! "$python_bin" -c 'import aiohttp, zmq, sys; __import__("tomli") if sys.version_info < (3, 11) else None' 2>/dev/null; then
    echo "正在检查并安装项目依赖…"
    "$python_bin" -m pip install -r "$requirements"
    "$python_bin" -m pip check
    printf '%s\n' "$requirements_hash" > "$venv_dir/.requirements.sha256"
fi

cd "$project_dir/console"
printf '%s\n' '启动监控台：' 'http://127.0.0.1:8106/en/' '按 Ctrl+C 退出'
exec "$python_bin" -m host.server --port 8106 --demos 0 --robot-config "$robot_config" "$@"
