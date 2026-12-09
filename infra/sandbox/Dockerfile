# VELQORA Trust Zone 5 — Ephemeral Air-Gapped Data & Excel Analysis Sandbox
# Reference: docs/adr/ADR-002-code-execution-sandbox.md
#
# Security invariants:
# - Non-root unprivileged user (`sandbox`, UID 10001)
# - Zero network clients (curl, wget, nc, ssh removed/never installed)
# - Executed at runtime with:
#     docker run --runtime=runsc (when gVisor available)
#     --network=none --read-only
#     --tmpfs /tmp:rw,noexec,nosuid,size=64m
#     --memory=256m --cpus=0.5 --pids-limit=64
#     --cap-drop=ALL --security-opt=no-new-privileges
#     -e HOME=/tmp --env-file /dev/null (empty environment, zero secrets)

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/tmp

RUN groupadd -g 10001 sandbox \
    && useradd -u 10001 -g sandbox -d /tmp -s /usr/sbin/nologin sandbox \
    && pip install --no-cache-dir "pandas==2.2.3" "openpyxl==3.1.5" \
    && mkdir -p /work/input /work/output \
    && chown -R sandbox:sandbox /work

WORKDIR /work
USER 10001:10001

ENTRYPOINT ["python", "-I"]
