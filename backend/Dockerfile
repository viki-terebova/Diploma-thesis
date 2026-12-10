# One image for the backend and the worker; they differ only in the command.

# The frontend is built here and served by the backend.
FROM node:22-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/vite.config.ts frontend/tsconfig.json frontend/components.json ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY backend/pyproject.toml /app/pyproject.toml
COPY backend/src /app/src
COPY --from=frontend /frontend/dist /app/src/ariadne_doc_assistant/frontend
RUN pip install --no-cache-dir --no-deps /app && pip check

# Ariadne runs as its own user. The clone storage is readable only by this user.
RUN useradd --create-home --uid 10001 ariadne \
    && mkdir -p /var/lib/ariadne/clones \
    && chown ariadne:ariadne /var/lib/ariadne/clones \
    && chmod 700 /var/lib/ariadne/clones
USER ariadne
# Repositories mounted from the host belong to another user; git refuses them without this.
RUN git config --global --add safe.directory '*'

ENTRYPOINT ["ariadne"]
CMD ["serve", "--host", "0.0.0.0"]
