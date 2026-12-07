"""Health-only application. No data or write endpoints are exposed."""

from fastapi import FastAPI
from brainhub import __version__

app = FastAPI(title="BrainHub", version=__version__, docs_url=None, redoc_url=None)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__, "stage": "scaffold"}
