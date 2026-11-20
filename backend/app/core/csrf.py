"""CSRF protection (SEC-POLICY-18).

Every state-changing request (POST/PUT/PATCH/DELETE) must carry the header `X-Rentory-CSRF: 1`.
Browsers cannot attach a custom header to a cross-site request without a CORS preflight, and
the API allows no cross-origin requests, so a forged form/link from another site is rejected.
Together with SameSite cookies this is the "custom request header" defense.

The frontend API client (frontend/src/api/client.ts) adds the header automatically.
With curl: `curl -X POST -H 'X-Rentory-CSRF: 1' ...`
"""

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.core.config import settings

CSRF_HEADER = "x-rentory-csrf"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class CSRFMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if (
            settings.csrf_enforce
            and request.method in UNSAFE_METHODS
            and request.headers.get(CSRF_HEADER) != "1"
        ):
            return JSONResponse(status_code=403, content={"detail": "Missing CSRF header"})
        return await call_next(request)
