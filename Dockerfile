# ==============================================================================
# 合同风险审查 Agent · V2.0 生产级多阶段构建镜像（FastAPI 单端口全栈托管）
# 构建命令：docker build -t contract-review-agent:2.0 .
# ==============================================================================

# ---------------------------- Stage 1: 前端构建阶段 ----------------------------
FROM node:22-alpine@sha256:ebc216c22db53dbde85719a874978d5aec04e6e405ad26a3804c6f9abc4ca1a9 AS builder

WORKDIR /build

# 优先复制 package*.json 利用 Docker 层缓存加速依赖安装
COPY frontend/package*.json ./
RUN npm ci

# 复制前端源码并执行生产构建（产出 /build/dist）
COPY frontend/ ./
RUN npm run build

# ---------------------------- Stage 2: 生产运行阶段 ----------------------------
# 基础镜像按 digest 钉死：终结上游标签漂移/镜像源差异导致的构建缓存全量失效
FROM python:3.12-slim@sha256:cb33f7f771ecec2ef1225cf39b159591a040391bd73e4c01f00fdfc4c47611d2 AS runtime

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/


# 优先复制 requirements.txt 并安装 Python 依赖（含 rapidocr-onnxruntime）
# PIP_INDEX_URL：容器内走阿里云镜像源（默认 pypi.org 国内极慢，实测 19 分钟未完成）
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# OCR 系统依赖（2026-10-20）：opencv 非 headless 版需要 libGL/libxcb/libglib，
# python:3.12-slim 缺失会导致 rapidocr 导入失败（表现为"未安装 OCR 引擎"）；
# apt 源同步切换阿里云（容器直连 deb.debian.org 不通）
RUN sed -i 's/deb.debian.org/mirrors.aliyun.com/g;s/security.debian.org/mirrors.aliyun.com/g' \
        /etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null || true \
    && apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends \
        libgl1 libglib2.0-0 libxcb1 \
    && rm -rf /var/lib/apt/lists/*

# 按白名单复制后端、内核、配置、脚本与知识库资产
COPY backend/ /app/backend/
COPY core/ /app/core/
COPY config/ /app/config/
COPY prompts/ /app/prompts/
COPY scripts/ /app/scripts/
COPY data/ /app/data/
COPY run_review.py /app/run_review.py

# 从 Stage 1 复制前端构建产物至 backend/main.py 约定的静态托管目录
COPY --from=builder /build/dist /app/frontend/dist

# 预留持久化运行目录（挂载卷：数据库 enterprise.db、上传文件 uploads、OCR 缓存）
RUN mkdir -p /app/data/uploads
VOLUME ["/app/data"]

EXPOSE 8000

# 使用 Python 内置 urllib 执行健康检查（python:3.12-slim 默认不含 curl）
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"]

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]