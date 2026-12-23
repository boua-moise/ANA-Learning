from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import admin, auth, student
from app.database import get_db

app = FastAPI(title="ANA Learning", version="1.1.0", docs_url="/api/docs", redoc_url=None,
              openapi_url="/api/openapi.json")

for router in (auth.router, student.router, admin.router):
    app.include_router(router, prefix="/api/v1")


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/") and not request.url.path.startswith("/api/docs"):
        response.headers["Cache-Control"] = "no-store"
    elif not request.url.path.startswith("/api/"):
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/v1/health")
async def health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("select 1"))
    return {"status": "ok"}


app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent.parent / "frontend", html=True),
          name="frontend")
