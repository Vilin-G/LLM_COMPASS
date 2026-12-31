# syntax=docker/dockerfile:1
# LLM Compass 镜像（多阶段）：builder 安装依赖，runtime 非 root 运行。
# 默认不安装可选语义依赖、更不在构建时下载真实语义模型（见 README 离线/缓存说明）。
ARG PYTHON_VERSION=3.12
ARG INSTALL_SEMANTIC=0
# 可选 pip 镜像源（企业/区域镜像），默认空=官方 PyPI；如 --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PIP_INDEX_URL=""

# ---- 前端构建阶段（Vue 3 / Vite）：只产出 frontend/dist 静态文件 ----
FROM node:22-slim AS frontend-build
WORKDIR /frontend
RUN corepack enable && corepack prepare pnpm@12.31.0 --activate
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend ./
RUN pnpm build

FROM python:${PYTHON_VERSION}-slim AS builder
ARG INSTALL_SEMANTIC=0
ARG PIP_INDEX_URL=""
ENV PYTHONUNBUFFERED=1
WORKDIR /build
COPY requirements.txt requirements-semantic.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    INDEX_ARG=""; \
    if [ -n "$PIP_INDEX_URL" ]; then INDEX_ARG="--index-url $PIP_INDEX_URL"; fi; \
    python -m venv /opt/venv \
    && /opt/venv/bin/pip install $INDEX_ARG --upgrade pip \
    && /opt/venv/bin/pip install $INDEX_ARG -r requirements.txt \
    && if [ "$INSTALL_SEMANTIC" = "1" ]; then \
         /opt/venv/bin/pip install $INDEX_ARG -r requirements-semantic.txt; \
       fi

FROM python:${PYTHON_VERSION}-slim AS runtime
ARG INSTALL_SEMANTIC=0
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    CHROMA_DIR=/data/chroma_db \
    CONVERSATION_DB_PATH=/data/conversations.db \
    NOTES_DIR=/app/notes \
    PORT=8000 \
    SECURITY_MODE=required \
    LLM_COMPASS_IN_DOCKER=1 \
    ADMIN_SESSION_STORE_PATH=/data/admin_sessions.json
WORKDIR /app
RUN groupadd --system --gid 10001 appuser \
    && useradd --system --uid 10001 --gid appuser --home-dir /app appuser \
    && mkdir -p /data/chroma_db \
    && chown -R appuser:appuser /data /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=appuser:appuser llm_compass ./llm_compass
COPY --chown=appuser:appuser static ./static
COPY --from=frontend-build --chown=appuser:appuser /frontend/dist ./frontend/dist
COPY --chown=appuser:appuser notes ./notes
COPY --chown=appuser:appuser scripts ./scripts
COPY --chown=appuser:appuser app.py api.py ./
USER appuser
EXPOSE 8000
# readiness 探针：无配置/索引未就绪时失败（进程仍存活，/livez 仍 200）。
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=4)" || exit 1
# 单 worker：索引、并发信号量、会话与限流均为单实例进程内状态（会话可选落盘到
# 数据卷），多 worker 会放大并发上限与索引写入风险。镜像默认 SECURITY_MODE=required：
# 未配置 ADMIN_PASSWORD_HASH 时 /readyz 以 AUTH_NOT_CONFIGURED 503 fail-closed，
# 密钥只经环境变量/secret 文件注入，永不进镜像。
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
