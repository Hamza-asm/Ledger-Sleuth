"""
agents/model_factory.py
=======================
Ledger Sleuth — Shared Model Factory

Supports two backends:

  1. Gemini API (default)
     Set LEDGER_MODEL to a Gemini model name, e.g.:
       LEDGER_MODEL=gemini-2.5-flash
       LEDGER_MODEL=gemini-2.0-flash
     Free-tier calls are throttled and retried automatically.

  2. Local Ollama (no API key required)
     Set LEDGER_MODEL to an ollama/ prefixed name, e.g.:
       LEDGER_MODEL=ollama/gemma4:e4b
       LEDGER_MODEL=ollama/gemma3:27b
     Ollama must be running locally (ollama serve).
     No throttling is applied since there are no rate limits.
     Requires: pip install google-adk[extensions]

Optional env vars:
  LEDGER_OLLAMA_BASE_URL      Ollama server URL (default: http://localhost:11434)
  LEDGER_MIN_LLM_INTERVAL     Override inter-call spacing in seconds (Gemini only)
"""

import os
import time
import asyncio
import logging

logger = logging.getLogger("ledger-sleuth.model")


# ── Gemini throttled backend ───────────────────────────────────────────────────

_throttle_lock = asyncio.Lock()
_last_call_ts = 0.0


def _default_interval(model_name: str) -> float:
    """Pick a safe spacing between calls based on the model's free-tier RPM."""
    override = os.environ.get("LEDGER_MIN_LLM_INTERVAL")
    if override:
        return float(override)
    if "2.5" in model_name:
        return 13.0   # 5 RPM free tier → 1 call every 12 s, +1 s margin
    return 4.5        # gemini-2.0-flash free tier allows ~15 RPM


def _build_gemini(model_name: str):
    from google.adk.models.google_llm import Gemini

    class ThrottledGemini(Gemini):
        """Gemini model that rate-limits calls and retries 429s in-place."""

        async def generate_content_async(self, llm_request, stream: bool = False):
            global _last_call_ts
            interval = _default_interval(self.model)
            max_429_retries = 4

            for attempt in range(max_429_retries + 1):
                # 1. Global throttle: space out calls across ALL agents
                async with _throttle_lock:
                    elapsed = time.monotonic() - _last_call_ts
                    wait = interval - elapsed
                    if wait > 0:
                        logger.info(
                            "Throttling LLM call for %.1fs (rate limit protection).", wait
                        )
                        await asyncio.sleep(wait)
                    _last_call_ts = time.monotonic()

                # 2. Call the real model; retry on quota errors
                yielded = False
                try:
                    async for response in super().generate_content_async(llm_request, stream):
                        yielded = True
                        yield response
                    return
                except Exception as e:
                    blob = str(e)
                    is_quota = "429" in blob or "RESOURCE_EXHAUSTED" in blob
                    if is_quota and not yielded and attempt < max_429_retries:
                        delay = 30.0 * (attempt + 1)
                        logger.warning(
                            "Hit 429 quota limit (attempt %d/%d). Waiting %.0fs for reset.",
                            attempt + 1, max_429_retries, delay,
                        )
                        await asyncio.sleep(delay)
                        continue
                    raise

    return ThrottledGemini(model=model_name)


# ── Ollama / LiteLLM backend ───────────────────────────────────────────────────

def _build_ollama(model_name: str):
    """
    Build a LiteLlm wrapper for a local Ollama model.

    model_name must be in the form  ollama/<tag>  e.g. ollama/gemma4:e4b
    Ollama base URL defaults to http://localhost:11434 but can be overridden
    via the LEDGER_OLLAMA_BASE_URL environment variable.
    """
    try:
        from google.adk.models.lite_llm import LiteLlm
    except ImportError:
        raise ImportError(
            "Ollama support requires LiteLLM. Run:\n"
            "  pip install google-adk[extensions]"
        )

    base_url = os.environ.get("LEDGER_OLLAMA_BASE_URL", "http://localhost:11434")

    # LiteLlm expects the model string in the litellm ollama format:
    # "ollama/<model_tag>"  with api_base pointing at the Ollama server.
    logger.info("Using local Ollama model '%s' at %s", model_name, base_url)
    return LiteLlm(model=model_name, api_base=base_url)


# ── Public factory ─────────────────────────────────────────────────────────────

def build_model():
    """
    Return the appropriate model object for all Ledger Sleuth agents.

    Reads LEDGER_MODEL from the environment:
      - If it starts with 'ollama/'  → local Ollama via LiteLLM (no throttle)
      - Otherwise                    → Gemini API with throttle + 429 retry
    """
    model_name = os.environ.get("LEDGER_MODEL", "gemini-2.0-flash")

    if model_name.startswith("ollama/"):
        return _build_ollama(model_name)

    return _build_gemini(model_name)
