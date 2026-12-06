"""ASGI entrypoint: `uvicorn director.main:app`."""

from director.app import create_app

app = create_app()
