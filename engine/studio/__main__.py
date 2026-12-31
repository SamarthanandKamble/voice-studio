import uvicorn

from studio.config import get_settings

if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run("studio.main:app", host=settings.host, port=settings.port, ws_max_size=65536)
