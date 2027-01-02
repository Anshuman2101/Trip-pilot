# One Dockerfile for every service. Build from the repository root, e.g.
#   docker build --build-arg SERVICE=booking --target service -t trippilot-booking .
# Targets: service (booking, payment, ticketing), agent (adds the embedding model),
# live (adds the built web app).

FROM node:26.15.1-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12.16-slim AS build
ARG SERVICE
WORKDIR /src
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH
COPY backend/constraints.txt ./
COPY backend/libs/common libs/common
COPY backend/services/${SERVICE} services/${SERVICE}
RUN pip install --no-cache-dir -c constraints.txt \
    ./libs/common "./services/${SERVICE}" uvicorn uvloop httptools

FROM python:3.12.16-slim AS service
ARG SERVICE
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=build /venv /venv
ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    APP_MODE=full \
    UVICORN_APP=trippilot_${SERVICE}.main:create_app \
    UVICORN_FACTORY=true \
    UVICORN_HOST=0.0.0.0 \
    UVICORN_PORT=8000 \
    UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=5
USER app
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --start-period=60s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
CMD ["uvicorn"]

FROM build AS model
RUN python -c "from pathlib import Path; from trippilot_agent.fare_rules.embeddings import MODEL_NAME, download_model; download_model(Path('/models') / MODEL_NAME)" \
    && chmod -R a+rX /models

FROM service AS agent
COPY --from=model /models /app/models

FROM service AS live
COPY --from=web /web/dist /app/web
ENV FRONTEND_DIST=/app/web
