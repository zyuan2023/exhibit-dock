"""Bring-your-own AI: an optional helper for search and review, never a decision maker.

The person picks a provider and gives their own key: Anthropic, OpenAI, or any server
that speaks the OpenAI chat API (Ollama, LM Studio, vLLM: a model on their own computer).
It is off until they set it up, works only in the desktop (local) mode, and each matter
must consent separately, at one of two levels:

1. **Questions only** (``LEVEL_QUESTIONS``): the AI turns a plain-language question into
   a keyword search and pattern detectors (``plan_search``). It sees the question and the
   list of detectors, never any mail.
2. **May read documents** (``LEVEL_DOCUMENTS``): the text of documents the person picks
   is sent to the provider, and the AI says for each whether it bears on the question,
   with quotes, and which phrases may need redaction (``review_documents``).

What the AI says is checked, not trusted: every quote and every redaction phrase must
appear verbatim in the document's text (``_verbatim``); anything else is dropped and
counted. The AI never decides, redacts or produces anything: its suggestions become a
search the person runs, or notes the person reads.

This module is the ONLY one that talks to an AI provider. The SDKs (``anthropic``,
``openai``) are imported when a provider is used, so the rest of the app runs without
them. Settings live in the data folder (``ai_settings.json``, mode 0600); the key is
never sent back to the page.
"""

import dataclasses
import json
import os
import ipaddress
import re
import socket
import typing
import urllib.parse

from exhibit_dock.backend import config
from exhibit_dock.backend import search

if typing.TYPE_CHECKING:
    from openai.types import chat as openai_chat
    from openai.types import shared_params as openai_shared

LEVEL_OFF, LEVEL_QUESTIONS, LEVEL_DOCUMENTS = 0, 1, 2
PROVIDERS = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "openai_compatible": "OpenAI-compatible server (Ollama, LM Studio, vLLM)",
}
DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "openai": "", "openai_compatible": ""}
# Models that take Anthropic's server-side refusal fallback ("default" routing).
_FALLBACK_MODELS = {
    "claude-fable-5-2",
    "claude-fable-5-1",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
}
MAX_DOCUMENTS = 20
MAX_DOCUMENT_CHARS = 30_000
MAX_QUESTION = 1_000
MAX_TOKENS = 16_000


class AIError(RuntimeError):
    """The provider could not answer; the message is safe to show."""


# -- settings ----------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Settings:
    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""


def _settings_path() -> str:
    return str(config.data_dir() / "ai_settings.json")


def load_settings() -> Settings | None:
    try:
        with open(_settings_path(), encoding="utf-8") as handle:
            raw = json.load(handle)
        return Settings(
            **{f.name: str(raw.get(f.name, "")) for f in dataclasses.fields(Settings)}
        )
    except (OSError, ValueError, TypeError):
        return None


def save_settings(settings: Settings) -> None:
    path = _settings_path()
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(dataclasses.asdict(settings), handle)
    os.chmod(path, 0o600)


def clear_settings() -> None:
    try:
        os.remove(_settings_path())
    except FileNotFoundError:
        pass


def check_settings(provider: str, model: str, api_key: str, base_url: str) -> str:
    """What is wrong with these settings, or '' when they can be saved."""
    if provider not in PROVIDERS:
        return "Pick a provider."
    if not model.strip() or len(model) > 200:
        return "Type the model's name, as the provider spells it."
    if provider in ("anthropic", "openai") and not api_key.strip():
        return "Paste the API key from your account with the provider."
    if provider == "openai_compatible":
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return "Give the server's address, like http://127.0.0.1:11434/v1."
    elif base_url:
        return "Only an OpenAI-compatible server takes an address."
    return ""


# -- where the model runs (it decides what the law cares about) ---------------------

THIS_COMPUTER, LOCAL_NETWORK, INTERNET = "this_computer", "local_network", "internet"
PLACES = (THIS_COMPUTER, LOCAL_NETWORK, INTERNET)  # nearest first
PLACE_LABELS = {
    THIS_COMPUTER: "on this computer",
    LOCAL_NETWORK: "on another computer on your network",
    INTERNET: "at an outside provider, over the internet",
}
# Ollama "cloud" models (gpt-oss:120b-cloud) are served by Ollama's hosted service,
# even through a server on 127.0.0.1.
_CLOUD_MODEL = re.compile(r"(^|[-:/])cloud($|[-:/])", re.IGNORECASE)


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_private(host: str) -> bool:
    if host.endswith((".local", ".lan", ".home.arpa")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_link_local


def place(settings: Settings) -> str:
    """Where the documents go when the AI reads them."""
    if settings.provider != "openai_compatible":
        return INTERNET
    host = (urllib.parse.urlsplit(settings.base_url).hostname or "").lower()
    if _CLOUD_MODEL.search(settings.model):
        return INTERNET
    if _is_loopback(host):
        return THIS_COMPUTER
    if _is_private(host):
        return LOCAL_NETWORK
    return INTERNET


def farther(a: str, b: str) -> bool:
    """True when place ``a`` is farther from this computer than place ``b``."""
    return PLACES.index(a) > PLACES.index(b)


def _lan_address() -> str | None:
    """This computer's address on its network (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1: routing lookup only
            address = probe.getsockname()[0]
    except OSError:
        return None
    return None if address.startswith("127.") else address


def _answers(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def probe(settings: Settings) -> dict:
    """What can be checked about a self-hosted server, as notes for the person.

    Whether the server forwards requests elsewhere (a proxy, a hosted model) cannot be
    seen from here: the person confirms it in the consent step.
    """
    if settings.provider != "openai_compatible":
        return {"notes": []}
    parts = urllib.parse.urlsplit(settings.base_url)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    notes: list[str] = []
    reachable = _answers(host, port)
    if not reachable:
        notes.append(
            f"Nothing answers at {host}:{port} right now: start the model server."
        )
    if _CLOUD_MODEL.search(settings.model):
        notes.append(
            f"The model name {settings.model} is a hosted ('cloud') model: the server "
            "forwards requests to an outside service, so documents leave this computer."
        )
    exposed = False
    if reachable and _is_loopback(host):
        lan = _lan_address()
        exposed = bool(lan) and _answers(lan, port)
        if exposed:
            notes.append(
                f"The model server also answers on your network ({lan}:{port}): others "
                "on the network could use it. Set it to listen on 127.0.0.1 only."
            )
    return {"reachable": reachable, "network_exposed": exposed, "notes": notes}


def public_view(settings: Settings | None) -> dict:
    """The settings as the page may see them: the key only as its last four characters."""
    if settings is None:
        return {"configured": False}
    key = settings.api_key
    return {
        "configured": True,
        "provider": settings.provider,
        "model": settings.model,
        "base_url": settings.base_url,
        "key_hint": f"…{key[-4:]}" if len(key) >= 8 else ("set" if key else ""),
        "place": place(settings),
        "place_label": PLACE_LABELS[place(settings)],
        "local": place(settings) == THIS_COMPUTER,
    }


# -- providers -----------------------------------------------------------------------


class Provider(typing.Protocol):
    def complete_json(self, system: str, user: str, schema: dict) -> dict: ...


class _Anthropic:
    def __init__(self, settings: Settings) -> None:
        import anthropic  # type: ignore[import-not-found]  # noqa: PLC0415 - optional, only with this provider

        self._sdk = anthropic
        self._client = anthropic.Anthropic(
            api_key=settings.api_key, max_retries=2, timeout=300.0
        )
        self._model = settings.model

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        sdk = self._sdk
        request: dict[str, typing.Any] = {
            "model": self._model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"format": {"type": "json_schema", "schema": schema}},
        }
        try:
            if self._model in _FALLBACK_MODELS:
                # On a policy decline the API re-runs the request on a fallback model.
                response = self._client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                    **request,
                )
            else:
                response = self._client.messages.create(**request)
        except sdk.AuthenticationError as error:
            raise AIError("Anthropic refused the API key.") from error
        except sdk.PermissionDeniedError as error:
            raise AIError("The API key may not use this model.") from error
        except sdk.NotFoundError as error:
            raise AIError(f"Anthropic has no model named {self._model}.") from error
        except sdk.RateLimitError as error:
            raise AIError(
                "Anthropic is rate limiting this key: try again shortly."
            ) from error
        except sdk.APIStatusError as error:
            raise AIError(
                f"Anthropic answered with an error ({error.status_code})."
            ) from error
        except sdk.APIConnectionError as error:
            raise AIError(
                "Could not reach Anthropic: check the internet connection."
            ) from error
        if response.stop_reason == "refusal":
            raise AIError("The model declined this request.")
        if response.stop_reason == "max_tokens":
            raise AIError("The answer was too long: ask about fewer documents.")
        text = "".join(b.text for b in response.content if b.type == "text")
        return _parse(text)


class _OpenAI:
    def __init__(self, settings: Settings) -> None:
        import openai  # noqa: PLC0415 - optional, only with this provider

        self._sdk = openai
        self._client = openai.OpenAI(
            api_key=settings.api_key or "not-needed",
            base_url=settings.base_url or None,
            max_retries=2,
            timeout=300.0,
        )
        self._model = settings.model
        self._compatible = settings.provider == "openai_compatible"

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        sdk = self._sdk

        def messages(extra: str = "") -> "list[openai_chat.ChatCompletionMessageParam]":
            return [
                {"role": "system", "content": system + extra},
                {"role": "user", "content": user},
            ]

        strict: "openai_shared.ResponseFormatJSONSchema" = {
            "type": "json_schema",
            "json_schema": {"name": "answer", "schema": schema, "strict": True},
        }
        plain: "openai_shared.ResponseFormatJSONObject" = {"type": "json_object"}
        try:
            try:
                response = self._client.chat.completions.create(
                    model=self._model, messages=messages(), response_format=strict
                )
            except sdk.BadRequestError:
                if not self._compatible:
                    raise
                # Some local servers take only plain JSON mode: the schema is in the prompt.
                response = self._client.chat.completions.create(
                    model=self._model,
                    messages=messages(
                        "\n\nAnswer with JSON matching:\n" + json.dumps(schema)
                    ),
                    response_format=plain,
                )
        except sdk.AuthenticationError as error:
            raise AIError("The provider refused the API key.") from error
        except sdk.NotFoundError as error:
            raise AIError(f"The provider has no model named {self._model}.") from error
        except sdk.RateLimitError as error:
            raise AIError(
                "The provider is rate limiting this key: try again shortly."
            ) from error
        except sdk.APIStatusError as error:
            raise AIError(
                f"The provider answered with an error ({error.status_code})."
            ) from error
        except sdk.APIConnectionError as error:
            raise AIError(
                "Could not reach the provider: check its address and that it is running."
            ) from error
        choice = response.choices[0]
        if getattr(choice.message, "refusal", None):
            raise AIError("The model declined this request.")
        if choice.finish_reason == "length":
            raise AIError("The answer was too long: ask about fewer documents.")
        return _parse(choice.message.content or "")


def provider_for(settings: Settings) -> Provider:
    try:
        if settings.provider == "anthropic":
            return _Anthropic(settings)
        return _OpenAI(settings)
    except ImportError as error:
        raise AIError(
            "This copy of the app was built without the AI provider's library."
        ) from error


def _parse(text: str) -> dict:
    try:
        value = json.loads(text)
    except ValueError as error:
        raise AIError(
            "The model's answer was not the JSON it was asked for."
        ) from error
    if not isinstance(value, dict):
        raise AIError("The model's answer was not the JSON it was asked for.")
    return value


# -- task 1: a question becomes a search (no mail is sent) ---------------------------

_PLAN_SYSTEM = """You help a person search their own email for evidence in a legal matter.
Turn their question into a search the app can run. You never see the email.

The search has two parts:
- "query": keywords in this syntax. Words match whole words, case-insensitive; "quoted
  phrases" match exactly; word* matches word endings; -word excludes; OR separates
  alternatives (each alternative needs all of its words). Keep it short: the person will
  read and edit it. Use "" when only patterns are needed.
- "detectors": kinds from this list, only when the question is about that kind of
  thing: {detectors}.

Also give a one-sentence "explanation" of what the search looks for. Do not give legal
advice and do not guess facts about the matter."""

_PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "detectors": {"type": "array", "items": {"type": "string"}},
        "explanation": {"type": "string"},
    },
    "required": ["query", "detectors", "explanation"],
    "additionalProperties": False,
}


def plan_search(provider: Provider, question: str) -> dict:
    """``{query, detectors, explanation, dropped}``: a search the person can run or edit."""
    catalog = ", ".join(f"{d.kind} ({d.label})" for d in search.DETECTORS)
    answer = provider.complete_json(
        _PLAN_SYSTEM.replace("{detectors}", catalog), question.strip(), _PLAN_SCHEMA
    )
    query = str(answer.get("query", ""))[: search.MAX_QUERY].strip()
    dropped = []
    try:
        search.parse_query(query)
    except search.QueryError:
        dropped.append(f"query: {query}")
        query = ""
    kinds = []
    for kind in answer.get("detectors") or []:
        if kind in search.BY_KIND and kind not in kinds:
            kinds.append(kind)
        else:
            dropped.append(f"detector: {kind}")
    return {
        "query": query,
        "detectors": kinds,
        "explanation": str(answer.get("explanation", ""))[:500],
        "dropped": dropped,
    }


# -- task 2: reading chosen documents (their text is sent) ---------------------------

_REVIEW_SYSTEM = """You assist a person reviewing their own email before handing it to their
lawyer. For each document, say whether it bears on their question.

Rules:
- "assessment": "relevant", "not_relevant" or "unsure". When in doubt, "unsure".
- "reason": one or two sentences, based only on the document's text.
- "quotes": up to three passages copied EXACTLY, character for character, from the
  document that support the assessment. Never paraphrase inside a quote.
- "redaction_phrases": exact words or numbers in the document that may need redaction
  (personal data such as account numbers, identity numbers, home addresses, health
  details; or third parties' private information). Copy them exactly. Use [] if none.
  Whether to redact, and whether something is privileged, is for the lawyer to decide.
- Use each document's "id" exactly as given. Do not give legal advice."""

_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "documents": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "assessment": {
                        "type": "string",
                        "enum": ["relevant", "not_relevant", "unsure"],
                    },
                    "reason": {"type": "string"},
                    "quotes": {"type": "array", "items": {"type": "string"}},
                    "redaction_phrases": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "id",
                    "assessment",
                    "reason",
                    "quotes",
                    "redaction_phrases",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["documents"],
    "additionalProperties": False,
}


@dataclasses.dataclass(frozen=True)
class DocumentText:
    id: str
    title: str
    text: str
    truncated: bool


def document_text(
    doc_id: str, title: str, parts: tuple[search.PartText, ...]
) -> DocumentText:
    """The text the AI reads: every part, page by page, cut at ``MAX_DOCUMENT_CHARS``."""
    chunks = []
    for part in parts:
        label = "Email" if part.kind == "email" else f"Attachment: {part.filename}"
        for number, page in enumerate(part.pages, 1):
            chunks.append(f"--- {label}, page {number} ---\n{page}")
    text = "\n".join(chunks)
    return DocumentText(
        doc_id, title, text[:MAX_DOCUMENT_CHARS], len(text) > MAX_DOCUMENT_CHARS
    )


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _verbatim(candidates: object, text: str, limit: int) -> tuple[list[str], int]:
    """The candidates that appear in ``text`` (whitespace-insensitive), and how many did not."""
    haystack = _squash(text)
    kept: list[str] = []
    missed = 0
    for candidate in candidates if isinstance(candidates, list) else []:
        phrase = _squash(str(candidate))
        if not phrase or phrase in kept:
            continue
        if phrase in haystack and len(kept) < limit:
            kept.append(phrase)
        elif phrase not in haystack:
            missed += 1
    return kept, missed


def review_documents(
    provider: Provider, question: str, documents: list[DocumentText]
) -> list[dict]:
    """Per document: assessment, reason, verified quotes and redaction phrases."""
    payload = json.dumps(
        {
            "question": question.strip(),
            "documents": [
                {"id": d.id, "title": d.title, "text": d.text} for d in documents
            ],
        },
        ensure_ascii=False,
    )
    answer = provider.complete_json(_REVIEW_SYSTEM, payload, _REVIEW_SCHEMA)
    by_id = {d.id: d for d in documents}
    results: dict[str, dict] = {}
    for item in answer.get("documents") or []:
        if (
            not isinstance(item, dict)
            or item.get("id") not in by_id
            or item["id"] in results
        ):
            continue
        doc = by_id[item["id"]]
        quotes, bad_quotes = _verbatim(item.get("quotes"), doc.text, 3)
        phrases, bad_phrases = _verbatim(item.get("redaction_phrases"), doc.text, 20)
        assessment = item.get("assessment")
        results[doc.id] = {
            "id": doc.id,
            "assessment": assessment
            if assessment in ("relevant", "not_relevant", "unsure")
            else "unsure",
            "reason": str(item.get("reason", ""))[:600],
            "quotes": quotes,
            "redaction_phrases": phrases,
            "unverified": bad_quotes + bad_phrases,
            "truncated": doc.truncated,
        }
    return [
        results.get(
            d.id,
            {
                "id": d.id,
                "assessment": "unsure",
                "reason": "The model gave no answer for this document.",
                "quotes": [],
                "redaction_phrases": [],
                "unverified": 0,
                "truncated": d.truncated,
            },
        )
        for d in documents
    ]


# -- what the person must read before turning a level on -----------------------------

_STILL = (
    " The model can still be wrong: its answers are suggestions, every quote it gives is "
    "checked against the document, and nothing is decided, redacted or produced by it. "
    "Its licence applies, and you remain responsible for keeping this computer and the "
    "data on it secure. This is not legal advice."
)

WARNINGS: dict[int, dict[str, str]] = {
    LEVEL_QUESTIONS: {
        THIS_COMPUTER: (
            "Your questions go to the model server on this computer. No email is sent at "
            "this level, and nothing leaves this computer, as long as the server runs the "
            "model itself and does not forward requests."
        ),
        LOCAL_NETWORK: (
            "Your questions go to a model server on another computer on your network. No "
            "email is sent at this level, but whoever runs that computer can read the "
            "questions, and a question can reveal facts or strategy about the matter."
        ),
        INTERNET: (
            "Your questions are sent to the AI provider you chose. No email or attachment "
            "is sent at this level, but a question can itself reveal facts or strategy "
            "about the matter, so write questions as if the provider could read them. The "
            "AI only suggests a search; you run and check it."
        ),
    },
    LEVEL_DOCUMENTS: {
        THIS_COMPUTER: (
            "The text of the documents you pick goes to the model server on this computer "
            "and nowhere else. Because no one outside receives it, this is like using any "
            "other software on your computer: it does not by itself disclose the material "
            "to a third party, so the concerns that come with sending it to an outside "
            "provider (waiving attorney-client privilege or work-product protection, "
            "breaching a protective order or confidentiality agreement, transferring "
            "personal data to another company) do not arise from this step. That holds "
            "only if the server really runs the model here: some tools forward requests "
            "to a hosted service (Ollama 'cloud' models, proxies such as LiteLLM), and a "
            "server listening on your network can be used by others." + _STILL
        ),
        LOCAL_NETWORK: (
            "The text of the documents you pick goes to a model server on another "
            "computer on your network. Whoever runs that computer can read it. If it is "
            "yours, or your firm's under the same confidentiality obligations, this is "
            "much like keeping the files on your own file server. If someone else runs it "
            "(a landlord's or shared office network, a friend's machine, a vendor), treat "
            "it as sending the documents to a third party: that can waive privilege or "
            "breach a protective order or confidentiality agreement. Check, too, that it "
            "does not forward requests to a hosted service." + _STILL
        ),
        INTERNET: (
            "The full text of the documents you pick is sent to the AI provider you chose, "
            "outside this computer. Sending privileged or confidential communications to "
            "a third party can waive attorney-client privilege or work-product protection, "
            "breach a protective order, a confidentiality agreement or a duty to a client, "
            "and may break data-protection laws (for example GDPR or HIPAA) for personal "
            "data in the mail. The provider's terms decide whether it keeps or trains on "
            "what you send. Ask your lawyer before using this, prefer a model running on "
            "this computer, and never send documents you may not share." + _STILL
        ),
    },
}
