"""
Rate limiting middleware — in-memory fallback (Redis disabled).
Uses a simple per-process dict. Resets on server restart.
Pure ASGI middleware to avoid BaseHTTPMiddleware event-loop conflicts with Motor/Beanie.
"""
import time
from collections import defaultdict
from loguru import logger

# Simple in-memory store: key → (count, window_start)
_rate_store: dict = defaultdict(lambda: [0, 0.0])


class RateLimitMiddleware:
    def __init__(self, app, calls_per_minute: int = 600, path_limits: dict = None):
        self.app = app
        self.calls_per_minute = calls_per_minute
        self.path_limits = path_limits or {
            "/api/auth/login": 5,
            "/api/auth/refresh-token": 5,
            "/api/upload": 10,
        }
        logger.info(f"🔒 RateLimitMiddleware: default={calls_per_minute}/min, overrides={self.path_limits}")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "")
        path = scope.get("path", "")

        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        if path in ["/api/health", "/api/docs", "/api/redoc", "/api/openapi.json"]:
            await self.app(scope, receive, send)
            return

        limit = self.calls_per_minute
        for p, l in self.path_limits.items():
            if path.startswith(p):
                limit = l
                break

        client = scope.get("client")
        client_ip = client[0] if client else "unknown"
        key = f"{client_ip}:{path[:30]}"

        now = time.time()
        entry = _rate_store[key]
        if now - entry[1] > 60:
            entry[0] = 1
            entry[1] = now
        else:
            entry[0] += 1

        if entry[0] > limit:
            logger.warning(f"Rate limit exceeded for {client_ip} on {path}")
            body = b'{"detail": "Rate limit exceeded. Please try again later."}'
            headers = [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ]
            await send({"type": "http.response.start", "status": 429, "headers": headers})
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)