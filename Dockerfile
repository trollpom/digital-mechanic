# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim AS web
WORKDIR /build
COPY web/package.json web/package-lock.json ./
RUN --mount=type=secret,id=build_trust,mode=0444 \
    if [ -f /run/secrets/build_trust ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/build_trust; fi \
    && npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN --mount=type=secret,id=build_trust,mode=0444 \
    if [ -f /run/secrets/build_trust ]; then export PIP_CERT=/run/secrets/build_trust; fi \
    && pip install --no-cache-dir -r requirements.txt
COPY app/ app/
COPY scripts/ scripts/
COPY data/research/ data/research/
COPY --from=web /build/dist web/dist
RUN chmod -R a+rX app scripts data web/dist
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
