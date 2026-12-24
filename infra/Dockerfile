FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c AS deps
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY infra/requirements.lock.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install --timeout 120 -r /tmp/requirements.txt && pip check

FROM node:22.15.0-bookworm-slim@sha256:557e52a0fcb928ee113df7e1fb5d4f60c1341dbda53f55e3d815ca10807efdce AS web
WORKDIR /web
COPY apps/web/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY apps/web/ ./
RUN npm run build

FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && \
    echo 'Acquire::https::Timeout "180"; Acquire::Retries "3";' > /etc/apt/apt.conf.d/90zrd && \
    apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ffmpeg libchromaprint-tools icecast2 && rm -rf /var/lib/apt/lists/*
COPY --from=deps /usr/local /usr/local
WORKDIR /app
COPY services/ services/
COPY migrations/ migrations/
COPY config/ config/
COPY alembic.ini .
# Only source files enter these directories. Keep ownership with root and normalize
# permissions independently of root's extraction umask and the Docker frontend.
RUN find services migrations config -type d -exec chmod 0755 {} + && \
    find services migrations config -type f -exec chmod 0644 {} + && chmod 0644 alembic.ini
RUN install -d -o 10001 -g 10001 -m 0700 /run/zrd-telegram /var/lib/zrd-start
USER 10001:10001
RUN python -B -c "import services.api.main, services.bot.membership; open('config/defaults.json').close(); open('migrations/versions/0005_membership.py').close()"
CMD ["python", "-m", "services.api"]

FROM runtime AS staging
COPY --from=web /web/dist apps/web/dist

FROM runtime AS lab
COPY scripts/station_load.py scripts/station_profile_check.py scripts/gar-seed.py scripts/
COPY infra/access/bundle.py infra/access/manage.py infra/access/probe.py infra/access/
COPY tests/ tests/
COPY pyproject.toml .
COPY infra/secrets.py infra/live-activate.py infra/closed-policy.py infra/
COPY infra/live/main.liq infra/live/compose.yaml infra/live/
COPY infra/connect-telegram.py infra/test-connect-telegram.py infra/telegram-setup.py infra/closed-launch.py infra/grant-wizard.py infra/stage-test-audio.py infra/closed-site.py infra/private-menu.py infra/
CMD ["python", "-m", "pytest", "-q"]

FROM lab AS panel
COPY --from=web /web/dist apps/web/dist
