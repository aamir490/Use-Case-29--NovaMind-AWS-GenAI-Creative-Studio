FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps pip==26.2

COPY backend/agent/requirements-lock.txt /app/requirements-lock.txt

RUN pip install --no-cache-dir --disable-pip-version-check \
    -r /app/requirements-lock.txt \
    && pip check

COPY backend /app/backend

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    ENABLE_LIVE_AGENT=false

EXPOSE 8080

# Residual OS vulnerability mitigation.
# This restricts utility execution; it does not patch CVEs.
RUN set -eu; \
    for binary in mount umount nsenter unshare login dpkg-source; do \
        path=$(command -v "$binary" || true); \
        if [ -n "$path" ]; then \
            chown root:root "$path"; \
            chmod 0700 "$path"; \
        fi; \
    done

USER 65532:65532

CMD ["python", "-m", "backend.agent.bootstrap"]


