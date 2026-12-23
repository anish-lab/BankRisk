"""Bound ASGI request bytes before FastAPI's multipart/JSON parsers buffer them."""

from starlette.datastructures import Headers
from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class RequestBodyLimit:
    def __init__(self, app: ASGIApp, max_upload_bytes: int):
        self.app = app
        self.max_upload_bytes = max_upload_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        # Allow bounded multipart framing overhead; the endpoint also checks
        # exact file bytes. Other endpoints accept smaller regular JSON bodies.
        if headers.get("content-type", "").lower().startswith("multipart/form-data"):
            limit = self.max_upload_bytes + 64 * 1024
        else:
            limit = 1024 * 1024
        error = JSONResponse(
            status_code=413,
            content={
                "error": {
                    "code": "payload_too_large",
                    "message": f"Request exceeds the maximum allowed size of {limit} bytes",
                    "details": None,
                }
            },
        )
        declared = headers.get("content-length")
        try:
            too_large = declared is not None and int(declared) > limit
        except ValueError:
            too_large = False
        if too_large:
            await error(scope, receive, send)
            return

        received = 0
        exceeded = False
        error_sent = False

        async def bounded_receive():
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    # Ensures Starlette's multipart parser closes any spooled
                    # temporary files on the error path.
                    raise MultiPartException("Request body exceeds configured limit")
            return message

        async def bounded_send(message):
            nonlocal error_sent
            # FastAPI may map parser exceptions to 400. Retain precise 413
            # semantics for our exceeded-body condition.
            if exceeded:
                if not error_sent:
                    error_sent = True
                    await error(scope, receive, send)
                return
            await send(message)

        try:
            await self.app(scope, bounded_receive, bounded_send)
        except MultiPartException:
            if not exceeded:
                raise
            if not error_sent:
                await error(scope, receive, send)
