"""Expose the existing cookie, CSRF, and typed error contracts to API clients."""

from backend.app.api.deps import SAFE_METHODS
from backend.app.schemas.jobs import JobOptions


def configure_openapi(app, settings):
    generate = app.openapi
    prefix = settings.api_v1_prefix
    public = {f"{prefix}/health", f"{prefix}/auth/register", f"{prefix}/auth/login"}
    logout = f"{prefix}/auth/logout"
    error = {
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/ErrorEnvelope"}
            }
        }
    }

    def openapi():
        schema = generate()
        components = schema["components"]
        components["securitySchemes"] = {
            "SessionCookie": {
                "type": "apiKey",
                "in": "cookie",
                "name": settings.cookie_name,
                "description": "HttpOnly session cookie set by login. Send requests with credentials.",
            },
            "CSRFHeader": {
                "type": "apiKey",
                "in": "header",
                "name": "X-CSRF-Token",
                "description": f"For mutations, copy the readable {settings.csrf_cookie_name} cookie into this header.",
            },
        }
        # The job request retains its existing wire validation and error status;
        # describe exactly the options validated by the worker and submission API.
        options = JobOptions.model_json_schema(
            ref_template="#/components/schemas/{model}"
        )
        components["schemas"].update(options.pop("$defs", {}))
        options["properties"].pop("idempotency_key", None)
        components["schemas"]["JobOptions"] = options
        components["schemas"]["JobCreate"]["properties"]["payload_json"] = {
            "anyOf": [{"$ref": "#/components/schemas/JobOptions"}, {"type": "null"}],
            "title": "Payload Json",
        }
        for path, methods in schema["paths"].items():
            for method, operation in methods.items():
                if method.upper() not in {
                    "GET",
                    "POST",
                    "PATCH",
                    "PUT",
                    "DELETE",
                    "HEAD",
                    "OPTIONS",
                }:
                    continue
                responses = operation["responses"]
                if path not in public:
                    required = {"SessionCookie": []}
                    if method.upper() not in SAFE_METHODS:
                        required["CSRFHeader"] = []
                    operation["security"] = (
                        [required, {}] if path == logout else [required]
                    )
                    responses["401"] = {
                        "description": "Authentication required or expired",
                        **error,
                    }
                    responses["403"] = {
                        "description": "Role or CSRF authorization denied",
                        **error,
                    }
                if "{" in path:
                    responses["404"] = {"description": "Resource not found", **error}
                if (
                    method.upper() not in SAFE_METHODS
                    or path.startswith(f"{prefix}/analysis-runs/")
                    or path.endswith("/result")
                ):
                    responses["409"] = {
                        "description": "Resource or state conflict",
                        **error,
                    }
                if path == f"{prefix}/auth/login":
                    responses["401"] = {"description": "Invalid credentials", **error}
                    responses["429"] = {"description": "Login rate limited", **error}
                if path == f"{prefix}/auth/register":
                    responses["403"] = {"description": "Registration disabled", **error}
        return schema

    app.openapi = openapi
