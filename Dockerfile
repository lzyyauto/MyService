FROM python:3.11-slim AS base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

FROM base AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.5.24 /uv /bin/uv
COPY pyproject.toml uv.lock ./
# 默认直接按锁文件安装。受限网络可预热 BuildKit wheel 缓存，仍校验锁文件哈希。
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=cache,target=/wheels,id=myservice-wheels \
    if [ -n "$(ls -A /wheels)" ]; then \
        uv export --locked --no-dev --no-emit-project > /tmp/requirements.txt && \
        uv venv && uv pip sync --require-hashes --no-index --find-links=/wheels /tmp/requirements.txt \
        || echo "本地缓存不完整，按锁文件重新安装"; \
    fi && UV_HTTP_TIMEOUT=120 uv sync --locked --no-dev --no-install-project --link-mode=copy
# 仅移除原生 Python 扩展中的调试信息，保留动态符号与所有运行库。
RUN apt-get update && apt-get install -y --no-install-recommends binutils && \
    find .venv -name '*.cpython-*.so' -exec strip --strip-debug {} +

FROM base AS fonts
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei \
    && rm -rf /var/lib/apt/lists/*
FROM base AS runtime
# Pillow 通过绝对路径加载字体，不需要 fontconfig 和额外字体包。
COPY --from=fonts /usr/share/fonts/truetype/wqy/wqy-zenhei.ttc /usr/share/fonts/truetype/wqy/
COPY --from=fonts /usr/share/doc/fonts-wqy-zenhei/copyright /usr/share/doc/fonts-wqy-zenhei/
COPY --from=dependencies /app/.venv ./.venv
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=5 \
  CMD ["python", "-c", "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8000/',timeout=3).close()"]
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
