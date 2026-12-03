"""No secrets vault in the desktop build: secrets live in this computer's data folder.

The monorepo reads a shared deployment's keys from a secrets vault when
``SECRET_BACKEND_URI`` is set. A desktop app has no vault, so the export points those
imports here: ``URI_ENV`` names a variable the app never sets, and ``open_vault`` refuses,
so ``config.load_vault_secrets`` always takes its local branch (the environment and the
0600 keyring file in the data folder).
"""

URI_ENV = "EXHIBIT_DOCK_SECRET_VAULT_UNSUPPORTED"


class SecretError(Exception):
    """A secret could not be read."""


class SecretNotFound(SecretError):
    """The vault has no secret by that name."""


def open_vault(uri: str) -> object:
    raise SecretError("the desktop build has no secrets vault")
