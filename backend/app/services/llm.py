"""Optional server-side LLM adapter with strict timeout and deterministic fallback."""

import logging
from pathlib import Path

import httpx

from app.config import settings

logger = logging.getLogger(__name__)
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


def load_prompt(name: str) -> str:
    path = PROMPTS_DIR / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


async def maybe_polish_summary(fallback_text: str, facts: list[str], timeout_sec: float | None = None) -> tuple[str, bool]:
    """
    Calls OpenAI or Gemini strictly server-side if configured; otherwise returns deterministic template.
    Returns (summary_text, used_llm).
    """
    limit = min(timeout_sec or settings.model_timeout_sec, settings.model_timeout_sec)
    if settings.llm_provider == "openai" and settings.openai_api_key:
        prompt = load_prompt("specialist_summary_v1.txt") + "\n\nFacts:\n" + "\n".join(f"- {f}" for f in facts)
        try:
            async with httpx.AsyncClient(timeout=limit) as client:
                r = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                    json={
                        "model": settings.openai_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.1,
                        "max_tokens": 180,
                    },
                )
                r.raise_for_status()
                text = r.json()["choices"][0]["message"]["content"].strip()
                return (text or fallback_text, bool(text))
        except Exception as exc:
            logger.warning("OpenAI summary polish failed; falling back to template: %s", type(exc).__name__)
            return (fallback_text, False)

    if settings.llm_provider == "gemini" and settings.gemini_api_key:
        prompt = load_prompt("specialist_summary_v1.txt") + "\n\nFacts:\n" + "\n".join(f"- {f}" for f in facts)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
        try:
            async with httpx.AsyncClient(timeout=limit) as client:
                r = await client.post(
                    url,
                    headers={"x-goog-api-key": settings.gemini_api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                )
                r.raise_for_status()
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                return (text or fallback_text, bool(text))
        except Exception as exc:
            logger.warning("Gemini summary polish failed; falling back to template: %s", type(exc).__name__)
            return (fallback_text, False)

    return (fallback_text, False)
