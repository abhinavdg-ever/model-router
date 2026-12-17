# model-router: the model_router package served over HTTP (router_api), port 8080.
# Build from the repository root:  docker build -f docker/model-router/Dockerfile -t model-router .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY model_router/requirements.txt model_router/requirements.txt
COPY router_api/requirements.txt router_api/requirements.txt
RUN pip install -r router_api/requirements.txt "azure-identity==1.*" \
 && python -m spacy download en_core_web_sm

COPY model_router model_router
COPY router_api router_api

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
 && mkdir /data && chown 10001 /data
USER 10001

# Prices, timeouts and redaction settings from the example; endpoint and keys from the environment.
ENV MODEL_ROUTER_CONFIG=/app/model_router/router_config.example.json \
    MODEL_ROUTER_API_HOST=0.0.0.0 \
    MODEL_ROUTER_API_PORT=8080

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ['MODEL_ROUTER_API_PORT'] + '/health', timeout=3)"

CMD ["python", "-m", "router_api"]
