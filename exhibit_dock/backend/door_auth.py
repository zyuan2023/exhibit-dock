"""Who is calling: in the open-source desktop build, always the one local person.

The desktop build has no sign-in. It serves 127.0.0.1 only, for the person at this
computer, so every request is theirs (``config.LOCAL_USER``). This file replaces the
monorepo's ``door_auth.py`` (which signs people in through a single-sign-on door when the
tool is shared in a pod) and keeps the same names, so ``api`` and ``main`` need no change.
"""

import fastapi

from exhibit_dock.backend import config

router = fastapi.APIRouter()


def current_user(request: fastapi.Request) -> str:
    return config.LOCAL_USER


def end_session(request: fastapi.Request, response: fastapi.Response) -> None:
    """Nothing to end: there is no session without sign-in."""


def reset_client() -> None:
    """Nothing to reset: there is no sign-in client."""
