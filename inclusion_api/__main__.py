"""python -m inclusion_api: serve on INCLUSION_API_HOST:INCLUSION_API_PORT (127.0.0.1:8081)."""
import logging

import uvicorn

from model_router.common.envfile import load_env_file
from inclusion_api.app import PREFIX, create_app
from router_api.settings import ApiSettings


def main() -> None:
    load_env_file()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = ApiSettings.from_env(PREFIX, port=8081)
    uvicorn.run(create_app(settings=settings), host=settings.host, port=settings.port, proxy_headers=True)


if __name__ == "__main__":
    main()
