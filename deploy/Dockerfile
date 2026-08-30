# One application image. Tenant isolation is still the Warden (unshare view), not one container per user.
# Build from repo root: docker build -f deploy/Dockerfile -t tenantview:latest .
#
#   --target runtime  control plane + Warden (no Hermes; fast smoke)
#   --target release   + Hermes at /opt/hermes (needs git/uv; Debian mirrors)
#
# python:3.11-slim already ships unshare. Do not apt-get in the runtime
# target: some build networks hang on Debian mirrors. slirp4netns is
# optional — without it Hermes uses host-net of this container.

ARG PYTHON_IMAGE=python:3.11-slim-bookworm
ARG HERMES_REF=v0.20.6

FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/tenantview \
    TENANTVIEW_DATA=/data \
    TENANTVIEW_HERMES_HOME=/opt/hermes \
    PATH="/opt/hermes/.venv/bin:/usr/local/bin:/usr/bin:/bin"

COPY tenantview /opt/tenantview/tenantview
COPY fsagent /opt/tenantview/fsagent
COPY pyproject.toml /opt/tenantview/pyproject.toml
COPY deploy/entrypoint.sh /usr/local/bin/tenantview-entrypoint
RUN chmod 0755 /usr/local/bin/tenantview-entrypoint \
    && find /opt/tenantview/tenantview -name jail_inner.sh -exec chmod 0755 {} \; \
    && mkdir -p /data /opt/hermes \
    && command -v unshare >/dev/null

WORKDIR /opt/tenantview
EXPOSE 8787
ENTRYPOINT ["/usr/local/bin/tenantview-entrypoint"]
CMD []

FROM runtime AS hermes-build
COPY --from=ghcr.io/astral-sh/uv:0.11.6 /uv /usr/local/bin/uv
# Source tarball is prepared by deploy/build-release.sh (local Hermes tree,
# no .venv). GitHub ADD is unreliable on this network.
COPY deploy/.cache/hermes-src.tar.gz /tmp/hermes.tar.gz
RUN tar -xzf /tmp/hermes.tar.gz -C /tmp \
    && src="$(find /tmp -maxdepth 2 -type d -name 'hermes-agent' | head -1)" \
    && mkdir -p /opt/hermes \
    && cp -a "$src"/. /opt/hermes/ \
    && rm -rf /tmp/hermes.tar.gz /tmp/hermes-agent /tmp/hermes \
    && cd /opt/hermes \
    && UV_PYTHON=/usr/local/bin/python3 uv sync --frozen --no-dev

FROM runtime AS release
COPY --from=hermes-build /opt/hermes /opt/hermes
ENV TENANTVIEW_HERMES_HOME=/opt/hermes
