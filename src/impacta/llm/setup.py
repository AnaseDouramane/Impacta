"""Decide whether the model layer runs, and build its client."""

from __future__ import annotations

import os
from dataclasses import dataclass

from impacta.config import Config
from impacta.llm.client import LLMClient, LLMError
from impacta.llm.usage import Prices

OFFLINE_VARIABLE = "IMPACTA_OFFLINE"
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
    api_key = os.environ.get(settings.api_key_env) if settings.api_key_env else None
    try:
        client = make_client(
            settings.provider,
            settings.model,
            api_key=api_key,
            base_url=settings.base_url,
            timeout=settings.timeout,
        )
    except LLMError as exc:
        return LLMSetup(None, note=str(exc))
    prices = None
    if settings.input_cost_per_mtok is not None and settings.output_cost_per_mtok is not None:
        prices = Prices(settings.input_cost_per_mtok, settings.output_cost_per_mtok)
    return LLMSetup(client, prices)
