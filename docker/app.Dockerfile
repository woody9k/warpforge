# Shared image for API, symbolic worker, and numerical worker.
# The service command is selected in docker-compose.yml, so one image build
# serves all three roles and their environments cannot drift apart.
FROM python:3.12-slim

RUN useradd --create-home --shell /usr/sbin/nologin forge
WORKDIR /app

COPY docker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY pyproject.toml README.md ./
COPY packages ./packages
# SAGE role prompts now live under apps/prompts as package data, so they
# arrive with the apps COPY below rather than needing their own line.
COPY apps ./apps
COPY alembic.ini ./
# migrations/ lives under apps/ (and arrives with the apps COPY above) so it
# ships as package data — an installed platform must be able to migrate its
# own database.
COPY scripts ./scripts
COPY docker/requirements-agent.txt ./docker/requirements-agent.txt
RUN pip install --no-cache-dir --no-deps -e .

# Experiment plugins. The platform ships no physics, so a stack gets its
# domains from wheels dropped in docker/plugins/ (see that README, and
# scripts/forge-plugins.sh which builds one from a sibling checkout).
# Installed *with* dependencies: a plugin brings its own science stack.
# An empty directory is a valid "platform only" build and says so; a wheel
# that will not install fails the build rather than yielding an image whose
# domains are silently missing.
COPY docker/plugins ./docker/plugins
RUN set -eu; \
    wheels="$(find ./docker/plugins -name '*.whl' -o -name '*.tar.gz' | sort)"; \
    if [ -n "$wheels" ]; then \
        echo "installing bundled experiment plugins:"; echo "$wheels"; \
        pip install --no-cache-dir $wheels; \
    else \
        echo "no plugin wheels in docker/plugins — building a platform-only image"; \
    fi

# capture the source commit at build time for provenance
ARG FORGE_SOURCE_COMMIT=unknown
ENV FORGE_SOURCE_COMMIT=${FORGE_SOURCE_COMMIT}
ENV PYTHONPATH=/app
ENV EXPERIMENTS_DIR=/data/experiments

# the experiments volume mounts at /data; it must be writable by the
# unprivileged user (named volumes inherit ownership from the image path).
# The fabric data dir (CA key, artifact secret, staging) lives here too, and
# /data/agent holds the local agent's own identity and scratch. Every one of
# these is a named volume, so every one needs its directory to exist here
# with the right owner *before* the volume inherits it.
ENV FORGE_DATA_DIR=/data/fabric
RUN mkdir -p /data/experiments /data/fabric /data/agent \
    && chown -R forge:forge /data

USER forge
