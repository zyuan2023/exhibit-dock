"""Exhibit Dock as a Mac app: the local server plus one native window.

Starts the server on a free 127.0.0.1 port (loopback only: nothing on the network can
reach it), waits until it answers, then shows it in a WebKit window (pywebview). Closing
the window stops the server.

Where things live:

    ~/Library/Application Support/Exhibit Dock/   matters, collected mail (sealed), exports
        google_client.json                        your Google OAuth client (optional):
                                                  {"client_id": "...", "client_secret": "..."}

Google does not allow its sign-in page inside an app window, so connecting Gmail opens
the default browser (``Bridge.open_in_browser``); Google sends it back to this app's
local server, which finishes the connection.
"""

import json
import os
import pathlib
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

APP_NAME = "Exhibit Dock"
GOOGLE_SIGN_IN = ("https", "accounts.google.com")


def _bundle_dir() -> pathlib.Path:
    """Where the packaged resources are (PyInstaller's folder, or this source tree)."""
    frozen = getattr(sys, "_MEIPASS", None)
    return (
        pathlib.Path(frozen)
        if frozen
        else pathlib.Path(__file__).resolve().parent.parent
    )


def _data_dir() -> pathlib.Path:
    path = pathlib.Path.home() / "Library" / "Application Support" / APP_NAME
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _configure(port: int) -> None:
    """The server's settings, before it is imported (it reads them per call)."""
    data = _data_dir()
    bundle = _bundle_dir()
    os.environ["EXHIBIT_DOCK_DATA_DIR"] = str(data)
    os.environ["EXHIBIT_DOCK_HTTP_HOST"] = "127.0.0.1"
    os.environ["EXHIBIT_DOCK_HTTP_PORT"] = str(port)
    os.environ["EXHIBIT_DOCK_FRONTEND_DIST"] = str(bundle / "frontend" / "dist")
    fonts = bundle / "fonts"
    if fonts.is_dir():
        os.environ["EXHIBIT_DOCK_PDF_FONT_DIR"] = str(fonts)
    client_file = data / "google_client.json"
    if client_file.is_file():
        client = json.loads(client_file.read_text())
        os.environ["EXHIBIT_DOCK_GOOGLE_CLIENT_ID"] = str(client.get("client_id", ""))
        os.environ["EXHIBIT_DOCK_GOOGLE_CLIENT_SECRET"] = str(
            client.get("client_secret", "")
        )


def _serve(port: int) -> None:
    import uvicorn

    from exhibit_dock.backend import main

    problems = main.check_settings()
    if problems:
        raise SystemExit("Exhibit Dock will not start: " + "; ".join(problems))
    os.umask(0o077)
    uvicorn.run(main.build_app(), host="127.0.0.1", port=port, log_level="warning")


def _wait_until_up(url: str, seconds: float = 30.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url + "/api/config", timeout=1):  # noqa: S310 - our own loopback server
                return
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    raise SystemExit("Exhibit Dock's server did not start.")


class Bridge:
    """What the page may ask the app to do (``window.pywebview.api``)."""

    def open_in_browser(self, url: str) -> bool:
        """Open Google's sign-in in the default browser; any other address is refused."""
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme, parts.hostname) != GOOGLE_SIGN_IN:
            return False
        return webbrowser.open(url)


def main() -> None:
    import webview

    # A fixed port only for the build's launch test; normally a free one.
    port = int(os.environ.get("EXHIBIT_DOCK_APP_PORT", "0")) or _free_port()
    _configure(port)
    url = f"http://127.0.0.1:{port}"
    threading.Thread(target=_serve, args=(port,), name="server", daemon=True).start()
    _wait_until_up(url)
    webview.create_window(
        APP_NAME, url, js_api=Bridge(), width=1280, height=860, min_size=(420, 600)
    )
    webview.start()


if __name__ == "__main__":
    main()
