#!/usr/bin/env bash
# ==============================================================================
# 合同风险审查 Agent · V2.0 Linux 一键部署脚本 (scripts/deploy_linux.sh)
#
# 权限设置说明：
#   首次执行前请赋予可执行权限：chmod +x scripts/deploy_linux.sh
#
# 运行方式：
#   ./scripts/deploy_linux.sh              # 自动检测 Docker 优先，否则走 .venv 本地守护模式
#   ./scripts/deploy_linux.sh --venv       # 强制使用 Python .venv + nohup uvicorn 模式
#   ./scripts/deploy_linux.sh --check-only # 仅做环境预检与语法分支验证，不实际阻塞启动
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

MODE="${1:-auto}"
PORT="${PORT:-8000}"

echo "=============================================================================="
echo "🚀 合同风险审查 Agent (V2.0) · Linux 一键部署启动器"
echo "📂 项目根目录: ${PROJECT_ROOT}"
echo "=============================================================================="

# 分支 1：若未强制指定 --venv 且系统已安装 docker 与 docker compose，优先走容器化编排
if [[ "${MODE}" != "--venv" && "${MODE}" != "--check-only" ]] && command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    echo "🐳 检测到 Docker 与 Docker Compose 环境，采用推荐的容器化一键编排模式..."
    if [[ ! -f ".env" && -f ".env.example" ]]; then
        cp .env.example .env
        echo "ℹ️  已从 .env.example 自动初始化 .env 配置文件（如需启用 AI 语义审查与问答请填入 ZHIPU_API_KEY）。"
    fi
    docker compose up --build -d
    echo "✅ 容器集群已后台启动！"
    echo "🌐 访问地址：http://127.0.0.1:${PORT}"
    echo "🔑 默认账号：specialist / 123456 （法务专员） | admin / admin123 （系统管理员）"
    exit 0
fi

# 分支 2：本地 Python 虚拟环境 (.venv) + 前端静态构建 + nohup uvicorn 后台启动
echo "🐍 使用 Python 虚拟环境 (.venv) 部署模式..."

if ! command -v python3 >/dev/null 2>&1; then
    echo "❌ 未检测到 python3，请先安装 Python 3.12+。" >&2
    exit 1
fi

if [[ ! -x ".venv/bin/python" ]]; then
    echo "📦 [1/4] 正在创建虚拟环境 .venv ..."
    python3 -m venv .venv
else
    echo "📦 [1/4] 虚拟环境 .venv 已就绪。"
fi

echo "📥 [2/4] 正在安装/同步 requirements.txt 依赖..."
.venv/bin/pip install -r requirements.txt

if [[ ! -f "frontend/dist/index.html" ]]; then
    if command -v npm >/dev/null 2>&1; then
        echo "🔨 [3/4] 未检测到 frontend/dist/index.html，正在构建 Vue3 前端生产包..."
        (
            cd frontend
            npm install
            npm run build
        )
    else
        echo "⚠️  [3/4] 未检测到 npm 且无 frontend/dist/index.html，将以纯后端 API 模式启动。"
    fi
else
    echo "✅ [3/4] 前端构建产物 frontend/dist/index.html 已就绪。"
fi

if [[ "${MODE}" == "--check-only" ]]; then
    echo "✅ [OK] 环境与构建预检已完成（--check-only 模式）。"
    exit 0
fi

mkdir -p logs data/uploads
LOG_FILE="${PROJECT_ROOT}/logs/uvicorn.log"
PID_FILE="${PROJECT_ROOT}/logs/uvicorn.pid"

if [[ -f "${PID_FILE}" ]]; then
    OLD_PID="$(cat "${PID_FILE}" || true)"
    if [[ -n "${OLD_PID}" ]] && kill -0 "${OLD_PID}" >/dev/null 2>&1; then
        echo "🔄 正在停止旧的 uvicorn 进程 (PID=${OLD_PID})..."
        kill "${OLD_PID}" || true
        sleep 1
    fi
fi

echo "🚀 [4/4] 正在后台启动 uvicorn 服务（端口 ${PORT}）..."
nohup .venv/bin/python -m uvicorn backend.main:app --host 0.0.0.0 --port "${PORT}" > "${LOG_FILE}" 2>&1 &
NEW_PID=$!
echo "${NEW_PID}" > "${PID_FILE}"

echo "=============================================================================="
echo "✅ 服务已后台启动！PID: ${NEW_PID}"
echo "📄 运行日志：${LOG_FILE}"
echo "🌐 访问地址：http://127.0.0.1:${PORT}"
echo "🔑 默认账号：specialist / 123456 （法务专员） | admin / admin123 （系统管理员）"
echo "=============================================================================="