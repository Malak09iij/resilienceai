# Stage 1: build the web interface.
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: install the application and train the models from the published recordings.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements-tested.txt pyproject.toml README.md LICENSE ./
RUN pip install --no-cache-dir -r requirements-tested.txt
COPY src/ src/
RUN pip install --no-cache-dir --no-deps .
COPY config/ config/
COPY data/ data/
COPY results/ results/
RUN resilienceai --results /tmp/train train && resilienceai --results /tmp/train train-phase2 \
    && rm -rf /tmp/train data \
    && useradd --system --uid 10001 --no-create-home lab
COPY --from=web /web/dist frontend/dist
USER lab
ENV RESILIENCEAI_DEMO=1 RESILIENCEAI_DATABASE=/tmp/live.db
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", \
    "import urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:8000/api/status', headers={'Host': 'localhost'}))"]
CMD ["resilienceai", "serve", "--host", "0.0.0.0", "--port", "8000"]
