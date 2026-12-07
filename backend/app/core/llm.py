"""One text-completion call to whichever model provider is configured.

Gemini with GEMINI_API_KEY (or Vertex AI when FABRIC7_VERTEX_PROJECT_ID is set), or Claude with
ANTHROPIC_API_KEY. The provider is chosen in app.core.config (Settings.provider).
"""

from __future__ import annotations

import time
from functools import lru_cache

from app.core.config import get_settings

ATTEMPT_TIMEOUT_S = 45.0
ATTEMPTS = 3


@lru_cache
def _gemini():
    """One long-lived client per process (a temporary client closes its HTTP pool mid-request)."""
    from google import genai

    s = get_settings()
    options = {"timeout": int(ATTEMPT_TIMEOUT_S * 1000)}
    if s.gemini_api_key and not s.vertex_project_id:
        return genai.Client(api_key=s.gemini_api_key, http_options=options)
    import google.auth

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"],
                                   quota_project_id=s.vertex_project_id)
    return genai.Client(vertexai=True, project=s.vertex_project_id, location=s.vertex_region, credentials=creds,
                        http_options=options)


@lru_cache
def _anthropic():
    from anthropic import Anthropic, AnthropicVertex

    s = get_settings()
    if s.provider == "vertex":
        return AnthropicVertex(project_id=s.vertex_project_id, region=s.vertex_region)
    return Anthropic(api_key=s.anthropic_api_key, timeout=ATTEMPT_TIMEOUT_S)


def complete(system: str, prompt: str) -> str:
    """The model's text answer. Retries a rate limit, a busy model or a timeout, then raises with a clear message."""
    s = get_settings()
    for attempt in range(1, ATTEMPTS + 1):
        try:
            if s.provider == "gemini":
                res = _gemini().models.generate_content(
                    model=s.gemini_model, contents=prompt,
                    config={"system_instruction": system, "thinking_config": {"thinking_level": "low"}})
                return res.text or ""
            res = _anthropic().messages.create(model=s.anthropic_model, max_tokens=2000, system=system,
                                               messages=[{"role": "user", "content": prompt}])
            return "".join(b.text for b in res.content if b.type == "text")
        except Exception as exc:
            text = f"{type(exc).__name__} {exc}"
            limited = "RESOURCE_EXHAUSTED" in text or "rate_limit" in text.lower() or "429" in text
            # A busy model (Gemini 503 UNAVAILABLE, Claude 529 overloaded) usually answers a few seconds later.
            busy = "UNAVAILABLE" in text or "503" in text or "overloaded" in text.lower() or "529" in text
            if (limited or busy) and attempt < ATTEMPTS:
                time.sleep((5, 15)[attempt - 1])
                continue
            if "timeout" in text.lower() and attempt < ATTEMPTS:
                continue
            raise
    raise RuntimeError(f"{s.model_name} did not answer in {ATTEMPTS} tries")
