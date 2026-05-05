from __future__ import annotations
from typing import Any, Dict, Iterable, List, Optional
import os

import litellm

from core.utils.logging import get_logger


logger = get_logger(__name__)

DEFAULT_MODEL = os.getenv("LLM_MODEL", "gpt-5-nano")
DEFAULT_PROVIDER = os.getenv("LLM_PROVIDER", "openai")


def _ensure_provider_credentials(provider: str) -> None:
    """Validate that required credentials for the provider are present."""
    if provider == "openai" and not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY not configured")


def _sanitize_params(model_name: str, temperature: float) -> float:
    if model_name.startswith("gpt-5") and temperature != 1.0:
        logger.info("Adjusting temperature to 1.0 for %s", model_name)
        return 1.0
    return temperature


def chat_completion(
    messages: List[Dict[str, str]],
    model: Optional[str] = None,
    temperature: float = 0.0,
    max_tokens: int = 512,
    provider: Optional[str] = None,
    **kwargs: Any,
) -> str:
    """Call LiteLLM completion compatible with OpenAI chat format."""
    model_name = model or DEFAULT_MODEL
    provider_name = provider or DEFAULT_PROVIDER

    _ensure_provider_credentials(provider_name)

    safe_temp = _sanitize_params(model_name, temperature)

    response = litellm.completion(
        model=model_name,
        messages=messages,
        temperature=safe_temp,
        max_tokens=max_tokens,
        api_base=os.getenv("LITELLM_API_BASE"),
        **kwargs,
    )

    try:
        choice = response["choices"][0]["message"].get("content", "")
    except (KeyError, IndexError):
        logger.error("LiteLLM: unexpected response format: %s", response)
        raise RuntimeError("LLM response missing content")

    return choice.strip()


def chat_completion_stream(
    messages: List[Dict[str, str]],
    model: Optional[str] = None,
    temperature: float = 0.0,
    max_tokens: int = 512,
    provider: Optional[str] = None,
    **kwargs: Any,
) -> Iterable[str]:
    """Yield chunks from LiteLLM streaming completion."""
    model_name = model or DEFAULT_MODEL
    provider_name = provider or DEFAULT_PROVIDER

    _ensure_provider_credentials(provider_name)

    safe_temp = _sanitize_params(model_name, temperature)

    stream = litellm.completion(
        model=model_name,
        messages=messages,
        temperature=safe_temp,
        max_tokens=max_tokens,
        api_base=os.getenv("LITELLM_API_BASE"),
        stream=True,
        **kwargs,
    )

    for chunk in stream:
        try:
            delta = chunk["choices"][0]["delta"]
            content = delta.get("content")
        except (KeyError, IndexError, AttributeError):
            logger.debug("LiteLLM stream chunk in unexpected format: %s", chunk)
            continue

        if content:
            yield content
