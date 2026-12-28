"""Optional server-side LLM adapter supporting structured JSON and grounded text with strict timeouts."""

import json
import logging
from pathlib import Path

import httpx

from app.config import settings

logger = logging.getLogger(__name__)
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


def load_prompt(name: str) -> str:
    path = PROMPTS_DIR / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


def is_llm_configured() -> bool:
    return bool(
        (settings.llm_provider == "openai" and settings.openai_api_key)
        or (settings.llm_provider == "gemini" and settings.gemini_api_key)
    )


async def _call_provider(prompt: str, json_mode: bool = False, max_tokens: int = 700, timeout_sec: float | None = None) -> str | None:
    limit = min(timeout_sec or settings.model_timeout_sec, settings.model_timeout_sec)

    if settings.llm_provider == "openai" and settings.openai_api_key:
        body: dict = {
            "model": settings.openai_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
            "max_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            async with httpx.AsyncClient(timeout=limit) as client:
                r = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                    json=body,
                )
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"].strip() or None
        except Exception as exc:
            logger.warning("OpenAI call failed; falling back deterministically: %s", type(exc).__name__)
            return None

    if settings.llm_provider == "gemini" and settings.gemini_api_key:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
        gen_cfg: dict = {"temperature": 0.1, "maxOutputTokens": max_tokens}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        try:
            async with httpx.AsyncClient(timeout=limit) as client:
                r = await client.post(
                    url,
                    headers={"x-goog-api-key": settings.gemini_api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": gen_cfg,
                    },
                )
                r.raise_for_status()
                return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip() or None
        except Exception as exc:
            logger.warning("Gemini call failed; falling back deterministically: %s", type(exc).__name__)
            return None

    return None


async def generate_json_with_llm(prompt_name: str, context: dict, timeout_sec: float | None = None) -> tuple[dict | None, bool]:
    """Run a versioned prompt expecting strict JSON. Returns (parsed_dict_or_None, used_llm)."""
    if not is_llm_configured():
        return (None, False)
    prompt = f"{load_prompt(prompt_name)}\n\nINPUT_JSON:\n{json.dumps(context, ensure_ascii=False, indent=2)}"
    raw = await _call_provider(prompt, json_mode=True, max_tokens=1100, timeout_sec=timeout_sec)
    if not raw:
        return (None, False)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return (parsed, True)
    except json.JSONDecodeError:
        logger.warning("LLM returned non-JSON for prompt %s; using deterministic fallback.", prompt_name)
    return (None, False)


async def generate_chat_reply(context: dict, question: str, timeout_sec: float | None = None) -> tuple[str | None, bool]:
    """Grounded chat answer using report_chat_v1.txt when an LLM is configured."""
    if not is_llm_configured():
        return (None, False)
    prompt = (
        f"{load_prompt('report_chat_v1.txt')}\n\n"
        f"REPORT_CONTEXT_JSON:\n{json.dumps(context, ensure_ascii=False, indent=2)}\n\n"
        f"QUESTION: {question}"
    )
    text = await _call_provider(prompt, json_mode=False, max_tokens=320, timeout_sec=timeout_sec)
    return (text, bool(text))


async def maybe_polish_summary(fallback_text: str, facts: list[str], timeout_sec: float | None = None) -> tuple[str, bool]:
    """Optional executive summary polish with strict 20s timeout and deterministic template fallback."""
    if not is_llm_configured():
        return (fallback_text, False)
    prompt = load_prompt("specialist_summary_v1.txt") + "\n\nFacts:\n" + "\n".join(f"- {f}" for f in facts)
    text = await _call_provider(prompt, json_mode=False, max_tokens=200, timeout_sec=timeout_sec)
    return (text or fallback_text, bool(text))
