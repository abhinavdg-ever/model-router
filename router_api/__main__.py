"""python -m router_api: serve on MODEL_ROUTER_API_HOST:MODEL_ROUTER_API_PORT (127.0.0.1:8080)."""
import uvicorn

from router_api.app import create_app
from router_api.settings import ApiSettings


def main() -> None:
    settings = ApiSettings.from_env()
    uvicorn.run(create_app(settings=settings), host=settings.host, port=settings.port, proxy_headers=True)


if __name__ == "__main__":
    main()
