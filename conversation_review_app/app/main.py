from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse

from app.db import connect, run_migrations
from app.web.routes import router


app = FastAPI()
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost", "testserver"],
)
app.mount("/static", StaticFiles(directory="app/web/static"), name="static")
app.include_router(router)


@app.middleware("http")
async def security_headers_and_mutation_guard(request: Request, call_next):
    if request.method in {"PUT", "POST", "DELETE", "PATCH"}:
        origin = request.headers.get("origin")
        if origin:
            from urllib.parse import urlparse

            parsed = urlparse(origin)
            host = request.headers.get("host", "")
            allowed_origin_hosts = {"127.0.0.1", "localhost", "testserver"}
            origin_host = parsed.hostname
            if parsed.scheme not in {"http", "https"} or origin_host not in allowed_origin_hosts:
                return JSONResponse({"detail": "Cross-origin request rejected."}, status_code=403)
            if host and origin_host and host.split(":", 1)[0].lower() != origin_host.lower():
                return JSONResponse({"detail": "Cross-origin request rejected."}, status_code=403)

        if request.method in {"PUT", "DELETE", "PATCH"}:
            content_type = request.headers.get("content-type", "")
            if request.method == "DELETE" and not content_type:
                pass
            elif "application/json" not in content_type:
                return JSONResponse({"detail": "Content-Type must be application/json."}, status_code=415)

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    path = request.url.path
    if path.startswith("/conversations") or path.startswith("/settings") or path.startswith("/notes") or path == "/health":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.on_event("startup")
def startup() -> None:
    connection = connect()
    run_migrations(connection)
    connection.close()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
