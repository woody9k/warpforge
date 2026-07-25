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
COPY schemas ./schemas
COPY metrics ./metrics
# SAGE role prompts. These are hashed into every ModelRun (prompt_hash), so
# they are load-bearing, not documentation: without them sage_gateway fails
# loud on the first hypothesize step.
COPY prompts ./prompts
COPY apps ./apps
COPY alembic.ini ./
COPY migrations ./migrations
COPY scripts ./scripts
COPY docker/requirements-agent.txt ./docker/requirements-agent.txt
RUN pip install --no-cache-dir --no-deps -e .

# capture the source commit at build time for provenance
ARG FORGE_SOURCE_COMMIT=unknown
ENV FORGE_SOURCE_COMMIT=${FORGE_SOURCE_COMMIT}
ENV PYTHONPATH=/app
ENV EXPERIMENTS_DIR=/data/experiments

# the experiments volume mounts at /data; it must be writable by the
# unprivileged user (named volumes inherit ownership from the image path).
# The fabric data dir (CA key, artifact secret, staging) lives here too.
ENV FORGE_DATA_DIR=/data/fabric
RUN mkdir -p /data/experiments /data/fabric && chown -R forge:forge /data

USER forge
