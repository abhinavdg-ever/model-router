# The test UI: built with Node, served by nginx, which also forwards /router and /inclusion to the services.
# Build from the repository root (the sample requests are in inclusion_api/samples):
#   docker build -f frontend-test/Dockerfile -t model-router-ui .
FROM node:20-alpine AS build
WORKDIR /app/frontend-test
COPY frontend-test/package.json frontend-test/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend-test/ ./
COPY inclusion_api/samples/ /app/inclusion_api/samples/
RUN npm run build

FROM nginx:1.27-alpine
# ROUTER_URL and INCLUSION_URL are filled into the config when the container starts
ENV ROUTER_URL=http://model-router:8080 \
    INCLUSION_URL=http://inclusion-api:8081
COPY frontend-test/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/frontend-test/dist /usr/share/nginx/html
EXPOSE 80
