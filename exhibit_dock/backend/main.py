"""The server: the API, the door routes and the built frontend.

Local mode binds loopback only and has no sign-in. Shared mode (a pod) needs the
perm_weaver door, an https public URL, a session secret and a member list;
``check_settings`` refuses to start without every one of them. In both modes the
Host header must be loopback or an allowed name (against DNS rebinding), and every
write needs the tool's header and an allowed Origin.
"""

import ipaddress
import logging
import os

import fastapi
import uvicorn
from fastapi import responses
from fastapi import staticfiles

from exhibit_dock.backend import api
from exhibit_dock.backend import config
from exhibit_dock.backend import door_auth
from exhibit_dock.backend import no_vault as secret_backend

_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# A plain HTML form POST from the door's confirm page: it carries no custom header,
# and door_auth checks its Origin itself.
_FORM_ROUTES = {"/auth/door/confirm"}
_MIN_SECRET = 32


def _host_name(host_header: str) -> str:
    """The host of a Host header (or an Origin without its scheme), port removed:
    ``name:8070``, ``127.0.0.1:8070``, ``[::1]:8070`` and a bare ``::1`` all work."""
    host = host_header.strip()
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host.lower()


def _is_loopback_host(host_header: str) -> bool:
    host = _host_name(host_header)
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_allowed_host(host_header: str) -> bool:
    return (
        _is_loopback_host(host_header)
        or _host_name(host_header) in config.allowed_hosts()
    )


def check_settings() -> list[str]:
    """What is missing for the configured mode; empty when it may start."""
    problems = []
    if not config.shared_mode():
        if not _is_loopback_host(config.http_host()):
            problems.append(
                "without sign-in this tool binds loopback only: set the door settings "
                "(PERM_WEAVER_DOOR_URL, PERM_WEAVER_DOOR_CLIENT_ID) to serve it beyond this computer"
            )
        return problems
    if not config.public_url().startswith("https://"):
        problems.append(
            "EXHIBIT_DOCK_PUBLIC_URL must be an https origin in shared mode"
        )
    if len(config.session_secret()) < _MIN_SECRET:
        problems.append(
            f"EXHIBIT_DOCK_SESSION_SECRET must be at least {_MIN_SECRET} characters"
        )
    if not config.members():
        problems.append("EXHIBIT_DOCK_MEMBERS must list who may enter")
    if not config.keyring_json():
        problems.append(
            "shared mode needs the keyring from the vault (SECRET_BACKEND_URI) or "
            "EXHIBIT_DOCK_KEYRING; a key file on the pod's disk sits next to the data it opens"
        )
    return problems


def build_app(deps: api.Deps | None = None) -> fastapi.FastAPI:
    app = fastapi.FastAPI(
        title="exhibit_dock", docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.middleware("http")
    async def guard(request: fastapi.Request, call_next):  # noqa: ANN001, ANN202
        if not _is_allowed_host(request.headers.get("host", "")):
            return responses.JSONResponse(
                {"detail": "This address is not served here."}, status_code=421
            )
        if request.method in _WRITE_METHODS and request.url.path not in _FORM_ROUTES:
            origin = request.headers.get("origin", "")
            if origin and not _is_allowed_host(origin.split("://", 1)[-1]):
                return responses.JSONResponse(
                    {"detail": "Cross-site request refused."}, status_code=403
                )
            if request.headers.get("x-exhibit-dock") != "1":
                return responses.JSONResponse(
                    {"detail": "Missing the tool's request header."}, status_code=403
                )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if config.secure_cookies():
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    app.include_router(api.build_router(deps or api.Deps()))
    app.include_router(door_auth.router)

    dist = config.frontend_dist()
    if (dist / "index.html").exists():
        app.mount(
            "/assets", staticfiles.StaticFiles(directory=dist / "assets"), name="assets"
        )

        @app.get("/", include_in_schema=False)
        def index() -> responses.FileResponse:
            return responses.FileResponse(
                dist / "index.html", headers={"Cache-Control": "no-store"}
            )

    return app


class _NoQueryStrings(logging.Filter):
    """Drop the query string from access-log lines.

    The OAuth callback carries Google's one-time ``code`` and our ``state`` in its
    query string; neither belongs in a log.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = (*args[:2], args[2].split("?", 1)[0], *args[3:])
        return True


def main() -> None:
    try:
        config.load_vault_secrets()
    except (config.VaultError, secret_backend.SecretError) as error:
        raise SystemExit(f"exhibit_dock will not start: {error}") from error
    problems = check_settings()
    if problems:
        raise SystemExit("exhibit_dock will not start: " + "; ".join(problems))
    # Everything this process writes (database, sealed natives, exports) is private.
    os.umask(0o077)
    logging.getLogger("uvicorn.access").addFilter(_NoQueryStrings())
    uvicorn.run(
        build_app(), host=config.http_host(), port=config.http_port(), log_level="info"
    )


if __name__ == "__main__":
    main()
