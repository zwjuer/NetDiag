"""Host and origin restrictions for the campus listener."""

import os

from fastapi.responses import JSONResponse


def configure_access(app):
    hosts = os.environ.get("NETDIAG_CAMPUS_HOSTS")
    if not hosts:
        return
    authorities = frozenset(host.strip().lower() for host in hosts.split(",") if host.strip())
    if not authorities:
        raise ValueError("Invalid NetInsight campus hosts")

    @app.middleware("http")
    async def restrict_campus_access(request, call_next):
        host = request.headers.get("host", "").lower()
        if host not in authorities:
            return JSONResponse({"error":"访问地址不在允许范围内。"}, status_code=400)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if request.headers.get("sec-fetch-site") == "cross-site" or (
                origin is not None and origin != f"{request.url.scheme}://{host}"
            ):
                return JSONResponse({"error":"仅允许从当前站点发起诊断操作。"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response
