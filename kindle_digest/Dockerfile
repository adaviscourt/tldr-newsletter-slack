FROM node:22-bookworm-slim
ARG CODEX_VERSION=0.160.0
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-pil fonts-dejavu-core ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g @openai/codex@${CODEX_VERSION}
WORKDIR /app
COPY kindle_digest /app/kindle_digest
ENV CODEX_HOME=/codex
CMD ["python3", "-m", "kindle_digest", "--config", "/app/kindle_digest/container.toml", "schedule"]
