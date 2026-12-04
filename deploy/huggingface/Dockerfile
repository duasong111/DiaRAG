# Hugging Face Spaces 专用镜像。
# 和根目录 Dockerfile 的区别：监听 7860 端口、默认开启体验版、使用 hash 嵌入。
# 修改依赖或拷贝文件时，两处 Dockerfile 都要同步。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=5 \
    DIARAG_HOST=0.0.0.0 \
    DIARAG_PORT=7860 \
    DIARAG_DATA_DIR=/data \
    DIARAG_DEMO_MODE=1 \
    DIARAG_EMBED_PROVIDER=hash \
    DIARAG_EMBED_MODEL=hash \
    DIARAG_EMBED_THREADS=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY index ./index
COPY scripts ./scripts
COPY docker-entrypoint.sh ./

# Spaces 以非 root 用户（UID 1000）运行容器，/data 需要可写。
RUN pip install --no-cache-dir . \
    && mkdir -p /data \
    && chmod 777 /data \
    && chmod +x /app/docker-entrypoint.sh

EXPOSE 7860
ENTRYPOINT ["/app/docker-entrypoint.sh"]
