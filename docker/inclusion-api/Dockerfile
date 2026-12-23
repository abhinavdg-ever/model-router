# inclusion-api: service note + SOPs in, documents to include and exclude out. Port 8081.
# Build from the repository root:  docker build -f docker/inclusion-api/Dockerfile -t inclusion-api .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# antiword reads old Word .doc SOPs
RUN apt-get update && apt-get install -y --no-install-recommends antiword && rm -rf /var/lib/apt/lists/*

COPY model_router/requirements.txt model_router/requirements.txt
COPY router_api/requirements.txt router_api/requirements.txt
COPY inclusion_api/requirements.txt inclusion_api/requirements.txt
RUN pip install -r inclusion_api/requirements.txt "azure-identity==1.*" \
 && python -m spacy download en_core_web_sm

# router_api provides the shared service shell (key auth, Swagger login, file reading)
COPY model_router model_router
COPY router_api router_api
COPY inclusion_api inclusion_api
# The SOP folder; docker compose mounts ./sops over it, so SOPs can be added without a rebuild
COPY sops sops

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
 && mkdir /data && chown 10001 /data
USER 10001

ENV MODEL_ROUTER_CONFIG=/app/model_router/router_config.example.json \
    INCLUSION_API_HOST=0.0.0.0 \
    INCLUSION_API_PORT=8081 \
    INCLUSION_API_SOP_DIR=/app/sops

EXPOSE 8081

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ['INCLUSION_API_PORT'] + '/health', timeout=3)"

CMD ["python", "-m", "inclusion_api"]
