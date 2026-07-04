"""
agents/model_factory.py
=======================
Ledger Sleuth — Shared Model Factory

Supports two backends:

  1. Vertex AI (default)
     Set LEDGER_MODEL to a vertex/ prefixed Gemini model name, e.g.:
       LEDGER_MODEL=vertex/gemini-2.5-flash
       LEDGER_MODEL=vertex/gemini-2.0-flash
     Required env vars:
       GOOGLE_CLOUD_PROJECT=your-gcp-project-id
       GOOGLE_CLOUD_LOCATION=us-central1   (or your region)
       GOOGLE_GENAI_USE_VERTEXAI=true
     Authentication:
       - Uses Application Default Credentials (ADC) by default. (Run: gcloud auth application-default login)
       - OR set GOOGLE_API_KEY=your_vertex_api_key in .env to use a Vertex AI API key.
     Quota errors are retried automatically.

  2. Local Ollama (no cloud credentials required)
     Set LEDGER_MODEL to an ollama/ prefixed name, e.g.:
       LEDGER_MODEL=ollama/gemma4:e4b
       LEDGER_MODEL=ollama/gemma3:27b
     Ollama must be running locally (ollama serve).
     No throttling is applied since there are no rate limits.
     Requires: pip install google-adk[extensions]

Required env vars (Vertex AI):
  GOOGLE_CLOUD_PROJECT        GCP project ID
  GOOGLE_CLOUD_LOCATION       GCP region (default: us-central1)
  GOOGLE_GENAI_USE_VERTEXAI   Must be 'true'

Optional env vars:
  LEDGER_OLLAMA_BASE_URL      Ollama server URL (default: http://localhost:11434)
  LEDGER_MIN_LLM_INTERVAL     Override inter-call spacing in seconds (Vertex only)
"""

import os
import time
import asyncio
import logging

logger = logging.getLogger("ledger-sleuth.model")


# ── Shared throttle state (used by Vertex AI backend) ─────────────────────────

_throttle_lock = asyncio.Lock()
_last_call_ts = 0.0


def _default_interval(model_name: str) -> float:
    """Inter-call spacing to avoid quota exhaustion on Vertex AI."""
    override = os.environ.get("LEDGER_MIN_LLM_INTERVAL")
    if override:
        return float(override)
    # Vertex AI quotas are generous — 1 s spacing is safe for most projects.
    # Increase LEDGER_MIN_LLM_INTERVAL if you hit RESOURCE_EXHAUSTED errors.
    return 1.0


# ── Vertex AI backend ──────────────────────────────────────────────────────────

def _build_vertex(model_name: str):
    """
    Build a Gemini model routed through Vertex AI Agent Engine.

    model_name must be in the form  vertex/<gemini-model>
    e.g. vertex/gemini-2.5-flash  or  vertex/gemini-2.0-flash.

    Required env vars:
      GOOGLE_CLOUD_PROJECT   — GCP project ID
      GOOGLE_CLOUD_LOCATION  — region (default: us-central1)

    Authentication uses Application Default Credentials (ADC) OR an API key
    if GOOGLE_API_KEY is present in the environment.
    """
    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project:
        raise EnvironmentError(
            "Vertex AI backend requires GOOGLE_CLOUD_PROJECT in your .env.\n"
            "Set it to your GCP project ID, e.g. GOOGLE_CLOUD_PROJECT=my-project-123"
        )

    location = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")

    # Strip 'vertex/' prefix → underlying Gemini model name
    gemini_model = model_name[len("vertex/"):]

    # Tell the ADK / google-genai SDK to route through Vertex AI
    os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "true"
    os.environ["GOOGLE_CLOUD_PROJECT"] = project
    os.environ["GOOGLE_CLOUD_LOCATION"] = location

    # If the user provided a Vertex AI API key, ensure the SDK picks it up
    api_key = os.environ.get("GOOGLE_API_KEY")
    if api_key:
        os.environ["GEMINI_API_KEY"] = api_key
        logger.info("Using Vertex AI backend with API Key authentication.")
    else:
        logger.info("Using Vertex AI backend with ADC authentication.")

    logger.info(
        "Vertex config: model='%s', project='%s', location='%s'",
        gemini_model, project, location,
    )

    from google.adk.models.google_llm import Gemini

    class VertexGemini(Gemini):
        """Gemini-on-Vertex that retries RESOURCE_EXHAUSTED / 429 errors."""

        async def generate_content_async(self, llm_request, stream: bool = False):
            global _last_call_ts
            interval = _default_interval(self.model)
            max_retries = 4

            for attempt in range(max_retries + 1):
                # Gentle inter-call spacing to avoid burst quota hits
                async with _throttle_lock:
                    elapsed = time.monotonic() - _last_call_ts
                    wait = interval - elapsed
                    if wait > 0:
                        await asyncio.sleep(wait)
                    _last_call_ts = time.monotonic()

                yielded = False
                try:
                    async for response in super().generate_content_async(llm_request, stream):
                        yielded = True
                        yield response
                    return
                except Exception as e:
                    blob = str(e)
                    is_quota = "429" in blob or "RESOURCE_EXHAUSTED" in blob
                    if is_quota and not yielded and attempt < max_retries:
                        delay = 15.0 * (attempt + 1)
                        logger.warning(
                            "Vertex AI quota error (attempt %d/%d). Retrying in %.0fs.",
                            attempt + 1, max_retries, delay,
                        )
                        await asyncio.sleep(delay)
                        continue
                    raise

    return VertexGemini(model=gemini_model)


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
    logger.info("Using local Ollama model '%s' at %s", model_name, base_url)
    return LiteLlm(model=model_name, api_base=base_url)


# ── Public factory ─────────────────────────────────────────────────────────────

def build_model():
    """
    Return the appropriate model object for all Ledger Sleuth agents.

    Reads LEDGER_MODEL from the environment:
      - If it starts with 'ollama/'  → local Ollama via LiteLLM (no quota limits)
      - If it starts with 'vertex/'  → Vertex AI Agent Engine (default)
      - Anything else                → raises ValueError (Gemini API removed)
    """
    model_name = os.environ.get("LEDGER_MODEL", "vertex/gemini-2.5-flash")

    if model_name.startswith("ollama/"):
        return _build_ollama(model_name)

    if model_name.startswith("vertex/"):
        return _build_vertex(model_name)

    raise ValueError(
        f"Unrecognised LEDGER_MODEL='{model_name}'.\n"
        "Use 'vertex/<model>' for Vertex AI (e.g. vertex/gemini-2.5-flash)\n"
        "or 'ollama/<model>' for local Ollama (e.g. ollama/gemma4:e4b)."
    )
