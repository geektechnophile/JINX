# One image for the five Python services. Setup builds it once, with internet. After that nothing
# is ever downloaded.
#
# Two stages, and the second one only exists for tests: the shipped image is the first stage, so
# there is no compiler, no `pip` cache and no build tooling in it. The base is pinned by digest,
# not by tag, because a tag is a promise Docker Hub can re-point.
ARG BASE=python:3.11-slim-bookworm@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254

FROM ${BASE} AS app
LABEL org.opencontainers.image.title="jinx-app" \
      org.opencontainers.image.description="The five local JINX services: brain, memory, agent, voice, sync." \
      org.opencontainers.image.version="2.0.0" \
      org.opencontainers.image.licenses="proprietary" \
      org.opencontainers.image.base.name="python:3.11-slim-bookworm"

# No .pyc files (the container cannot write them anyway), no buffered output (a log line that waits
# for a buffer is a log line that is missing when the process is killed), and a traceback on a hard
# crash even without the log formatter.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONFAULTHANDLER=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
# Each package must match its SHA-256. --no-deps, so that nothing outside the list can slip in.
RUN pip install --no-deps --require-hashes --only-binary :all: -r requirements.txt
COPY . .
# The containers run without root and cannot write here, so prepare everything now. A secret in the code stops the build.
RUN chmod -R a+rX . && python -m compileall -q . && python -m jinx_runtime.secretscan /app

# Nothing in this image is owned by root when it runs, and nothing in it can be written to: the
# compose file mounts it read-only with a tmpfs for /tmp, and drops every capability.
USER 1000:1000

# SIGTERM is what `docker stop` sends and what uvicorn catches: it stops accepting, finishes the
# answers in flight within five seconds (timeout_graceful_shutdown in jinx_runtime.app), and exits.
STOPSIGNAL SIGTERM

# The same probe the compose file declares, so `docker run` of this image is healthy too.
# HEALTH_PORT picks which process the probe asks (8000 for the five services, 8765 for the avatar).
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=4 \
    CMD ["python", "-m", "jinx_runtime.health"]

# The same image plus pytest and its own dependencies, used by scripts/test.sh. It is a stage, not a
# separate file, so the code under test is byte for byte the code that ships.
FROM app AS test
USER 0
RUN pip install --no-deps --require-hashes --only-binary :all: -r requirements-test.txt
USER 1000:1000
