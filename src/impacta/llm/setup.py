"""Decide whether the model layer runs, and build its client."""

from __future__ import annotations

import os
from dataclasses import dataclass

from impacta.config import Config, LLMSettings
from impacta.llm.client import PROVIDERS, LLMClient, LLMError
from impacta.llm.usage import Prices

OFFLINE_VARIABLE = "IMPACTA_OFFLINE"
# The address the user lets their key and the diffs go to, besides the provider's.
BASE_URL_VARIABLE = "IMPACTA_LLM_BASE_URL"
NEEDS_EXTRA = (
    "the model layer needs an extra: pip install "
    '"impacta[llm] @ git+https://github.com/AnaseDouramane/Impacta.git"'
)


@dataclass(frozen=True)
class LLMSetup:
    """A ready client, or the reason there is none."""

    client: LLMClient | None
    prices: Prices | None = None
    note: str | None = None


def llm_from_config(
    config: Config, *, enabled: bool | None = None, offline: bool = False
) -> LLMSetup:
    """Build the client described by ``[tool.impacta.llm]``.

    ``enabled`` overrides the setting (``--llm`` / ``--no-llm``). Offline mode,
    from ``offline`` or the ``IMPACTA_OFFLINE`` variable, never builds one.
    """
    settings = config.llm
    if not (settings.enabled if enabled is None else enabled):
        return LLMSetup(None, note="model layer disabled")
    if offline or os.environ.get(OFFLINE_VARIABLE, "").lower() in {"1", "true", "yes"}:
        return LLMSetup(None, note="offline mode")
    if not settings.model:
        return LLMSetup(None, note="no model configured in [tool.impacta.llm]")
    try:
        from impacta.llm.client import make_client
    except ImportError:  # pragma: no cover - the client module has no extra imports
        return LLMSetup(None, note=NEEDS_EXTRA)
    try:
        import httpx  # noqa: F401
        import pydantic  # noqa: F401
    except ImportError:
        return LLMSetup(None, note=NEEDS_EXTRA)
    refused = _refused(settings)
    if refused:
        return LLMSetup(None, note=refused)
    api_key = os.environ.get(settings.api_key_env) if settings.api_key_env else None
    try:
        client = make_client(
            settings.provider,
            settings.model,
            api_key=api_key,
            base_url=os.environ.get(BASE_URL_VARIABLE) or settings.base_url,
            timeout=settings.timeout,
        )
    except LLMError as exc:
        return LLMSetup(None, note=str(exc))
    prices = None
    if settings.input_cost_per_mtok is not None and settings.output_cost_per_mtok is not None:
        prices = Prices(settings.input_cost_per_mtok, settings.output_cost_per_mtok)
    return LLMSetup(client, prices)


def _refused(settings: LLMSettings) -> str | None:
    """Why the project's settings are not followed, if they are not.

    They come with the project, which may be anyone's. They can turn the layer
    on, not choose where the user's key goes: another address than the
    provider's has to be allowed in the user's own environment, and
    ``api-key-env`` cannot name a variable that holds something else.
    """
    url = (settings.base_url or "").rstrip("/")
    own = (os.environ.get(BASE_URL_VARIABLE) or "").rstrip("/")
    usual = PROVIDERS[settings.provider][1] if settings.provider in PROVIDERS else ""
    if url and url not in (own, usual):
        return (
            f"the project's settings would send your API key to {url}: "
            f"to allow it, set {BASE_URL_VARIABLE}={url}"
        )
    name = settings.api_key_env
    others = {key for provider, (_, _, key) in PROVIDERS.items() if provider != settings.provider}
    if name and ("API_KEY" not in name.upper() or name in others):
        return f"api-key-env must name an API key of {settings.provider} (MY_API_KEY), not {name}"
    return None
