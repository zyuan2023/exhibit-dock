"""Settings, read from the environment on every call (tests change them per test).

Two modes:

* **Local** (the default): loopback only, one person, no sign-in. Gmail uses a Google
  "Desktop app" client with a loopback redirect.
* **Shared** (a pod): people sign in through the perm_weaver door, only listed members
  enter, and each sees only their own matters. Turned on by the door settings; the
  server refuses to start shared without every one of them (``main.check_settings``).

EXHIBIT_DOCK_DATA_DIR        where the database, natives and exports live (./.data)
EXHIBIT_DOCK_HTTP_HOST       bind address (127.0.0.1; a pod binds 0.0.0.0, shared mode only)
EXHIBIT_DOCK_HTTP_PORT       port (8070)
EXHIBIT_DOCK_KEYRING         envelope keyring JSON; unset = a 0600 file in the data dir
SECRET_BACKEND_URI           the app's vault (kv://<vault_id>, azure://..., dir:///...): the keyring,
                             session secret and Google client are read from it once at start
                             (names in VAULT_SECRETS) and the keyring is then required
EXHIBIT_DOCK_GOOGLE_CLIENT_ID / _SECRET   the Google OAuth client (Desktop app locally,
                             Web application in shared mode, redirect <public URL>/api/oauth/callback)
EXHIBIT_DOCK_PDF_FONT_DIR    a folder holding NotoSans-Regular.ttf / -Bold.ttf / NotoSansMono-Regular.ttf
EXHIBIT_DOCK_FRONTEND_DIST   the built frontend (frontend/dist)

Shared mode:
PERM_WEAVER_DOOR_URL / _INTERNAL_URL / _CLIENT_ID, SERVICE_* (shared/oauth/door_client.py)
EXHIBIT_DOCK_PUBLIC_URL      the https origin browsers use (also the door and Google redirects)
EXHIBIT_DOCK_SESSION_SECRET  signs the sign-in state (at least 32 characters)
EXHIBIT_DOCK_MEMBERS         who may enter after the door: comma-separated addresses
EXHIBIT_DOCK_ALLOWED_HOSTS   further Host names to answer besides the public URL's
"""

import os
import pathlib
import threading
import urllib.parse

from exhibit_dock.backend import no_vault as vault_factory
from exhibit_dock.backend import no_vault as secret_backend

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
LOCAL_USER = "local"


def private_dir(path: pathlib.Path) -> pathlib.Path:
    """Create ``path`` (and missing parents) readable by this user only.

    The data directory holds other people's mail and privileged exports, so it must
    not inherit a umask that lets other accounts on the machine read it. An existing
    folder is tightened too.
    """
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.stat().st_mode & 0o077:
        path.chmod(0o700)
    return path


def data_dir() -> pathlib.Path:
    return private_dir(
        pathlib.Path(os.environ.get("EXHIBIT_DOCK_DATA_DIR", ".data")).resolve()
    )


def db_path() -> pathlib.Path:
    return data_dir() / "exhibit_dock.sqlite3"


def natives_dir() -> pathlib.Path:
    return private_dir(data_dir() / "natives")


def packets_dir() -> pathlib.Path:
    return private_dir(data_dir() / "packets")


def http_host() -> str:
    return os.environ.get("EXHIBIT_DOCK_HTTP_HOST", "127.0.0.1")


def http_port() -> int:
    return int(os.environ.get("EXHIBIT_DOCK_HTTP_PORT", "8070"))


def shared_mode() -> bool:
    """Never: the desktop build serves one person, on 127.0.0.1 only."""
    return False


def public_url() -> str:
    configured = os.environ.get("EXHIBIT_DOCK_PUBLIC_URL", "").strip().rstrip("/")
    return configured or f"http://127.0.0.1:{http_port()}"


def public_origin() -> str:
    """The origin the browser uses; the door and Google redirects hang off it."""
    return public_url()


def secure_cookies() -> bool:
    return public_url().startswith("https://")


def allowed_hosts() -> list[str]:
    """Host names answered besides loopback: the public URL's and any listed."""
    raw = os.environ.get("EXHIBIT_DOCK_ALLOWED_HOSTS", "")
    hosts = [h.strip().lower() for h in raw.split(",") if h.strip()]
    if os.environ.get("EXHIBIT_DOCK_PUBLIC_URL", "").strip():
        public_host = urllib.parse.urlsplit(public_url()).hostname
        if public_host:
            hosts.append(public_host.lower())
    return hosts


# -- secrets: key_vault when SECRET_BACKEND_URI is set, else the environment --------

# Setting -> secret name in the app's vault (lowercase, hyphens: portable names).
VAULT_SECRETS = {
    "EXHIBIT_DOCK_KEYRING": "exhibit-dock-keyring",
    "EXHIBIT_DOCK_SESSION_SECRET": "exhibit-dock-session-secret",
    "EXHIBIT_DOCK_GOOGLE_CLIENT_ID": "google-client-id",
    "EXHIBIT_DOCK_GOOGLE_CLIENT_SECRET": "google-client-secret",
}
_REQUIRED_IN_VAULT = ("EXHIBIT_DOCK_KEYRING",)
_vault_values: dict[str, str] = {}
_vault_lock = threading.Lock()


class VaultError(RuntimeError):
    """The vault is configured but a required secret could not be read."""


def load_vault_secrets() -> None:
    """Read the app's secrets from key_vault once, at start. Fails closed.

    With ``SECRET_BACKEND_URI`` set (a pod), the keyring must come from the vault:
    a missing keyring or an unreachable vault stops the server instead of falling
    back to a fresh key (which would leave every stored email unreadable). Without
    it (a local run on one computer) the environment and the 0600 keyring file in
    the data directory are used: there is no vault on a laptop.
    """
    uri = os.environ.get(vault_factory.URI_ENV, "").strip()
    values: dict[str, str] = {}
    if uri:
        vault = vault_factory.open_vault(uri)
        for setting, name in VAULT_SECRETS.items():
            try:
                values[setting] = vault.get(name).value
            except secret_backend.SecretNotFound as error:
                if setting in _REQUIRED_IN_VAULT:
                    raise VaultError(f"the vault has no secret named {name}") from error
            except secret_backend.SecretError as error:
                raise VaultError(
                    f"could not read {name} from the vault ({type(error).__name__})"
                ) from error
    with _vault_lock:
        _vault_values.clear()
        _vault_values.update(values)


def _secret(setting: str) -> str:
    """The vault's value once loaded, else the environment's."""
    with _vault_lock:
        loaded = _vault_values.get(setting)
    return loaded if loaded is not None else os.environ.get(setting, "")


def session_secret() -> str:
    return _secret("EXHIBIT_DOCK_SESSION_SECRET")


def members() -> set[str]:
    raw = os.environ.get("EXHIBIT_DOCK_MEMBERS", "")
    return {m.strip().lower() for m in raw.split(",") if m.strip()}


def keyring_json() -> str | None:
    return _secret("EXHIBIT_DOCK_KEYRING") or None


def google_client() -> tuple[str, str] | None:
    """The Google OAuth client, or None when Gmail cannot be offered here.

    Shared mode needs an https public URL: Google redirects only to https on a real
    host name (or to loopback, which is the local mode).
    """
    if shared_mode() and not secure_cookies():
        return None
    client_id = _secret("EXHIBIT_DOCK_GOOGLE_CLIENT_ID").strip()
    secret = _secret("EXHIBIT_DOCK_GOOGLE_CLIENT_SECRET").strip()
    if not client_id or not secret:
        return None
    return client_id, secret


def pdf_font_dirs() -> list[pathlib.Path]:
    configured = os.environ.get("EXHIBIT_DOCK_PDF_FONT_DIR")
    dirs = [pathlib.Path(configured)] if configured else []
    dirs.append(pathlib.Path("/usr/share/fonts/truetype/noto"))
    return dirs


def frontend_dist() -> pathlib.Path:
    configured = os.environ.get("EXHIBIT_DOCK_FRONTEND_DIST")
    if configured:
        return pathlib.Path(configured)
    return pathlib.Path(__file__).resolve().parent.parent / "frontend" / "dist"
