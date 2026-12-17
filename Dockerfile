# One image, two services: SERVICE=router_api (port 8080) or SERVICE=inclusion_api (port 8081).
# Secrets come from the environment at run time; none are baked in.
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
COPY inclusion_api inclusion_api

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

# Prices, timeouts and redaction settings from the example; endpoint and keys from the environment.
ENV SERVICE=router_api \
    MODEL_ROUTER_CONFIG=/app/model_router/router_config.example.json \
    MODEL_ROUTER_API_HOST=0.0.0.0 \
    INCLUSION_API_HOST=0.0.0.0

EXPOSE 8080 8081

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import os, urllib.request; p = os.environ.get('INCLUSION_API_PORT', '8081') if os.environ['SERVICE'] == 'inclusion_api' else os.environ.get('MODEL_ROUTER_API_PORT', '8080'); urllib.request.urlopen(f'http://127.0.0.1:{p}/health', timeout=3)"

CMD ["sh", "-c", "exec python -m \"$SERVICE\""]
