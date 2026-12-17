"""Minimal provider-agnostic JSON chat call shared by the optional LLM services.

Uses the ``NEWS_LLM_*`` settings: OpenAI-compatible Chat Completions (default) or Google
Gemini, via plain ``httpx``. Callers decide whether the LLM is enabled and handle errors.
"""

from __future__ import annotations

import httpx

from app.config import settings


async def complete_json(client: httpx.AsyncClient, system_prompt: str, user_msg: str) -> str:
    """Send one system+user prompt asking for a JSON object; return the raw response text."""
    provider = (settings.NEWS_LLM_PROVIDER or "openai").lower().strip()
    api_key = settings.NEWS_LLM_API_KEY.strip()

    if provider == "gemini":
        model = (settings.NEWS_LLM_MODEL or "gemini-2.0-flash").strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        resp = await client.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={
                "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_msg}"}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
            },
        )
        resp.raise_for_status()
        data = resp.json()
        candidates = data.get("candidates") or []
        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        return parts[0].get("text", "") if parts else ""

    model = (settings.NEWS_LLM_MODEL or "gpt-4o-mini").strip()
    base_url = (settings.NEWS_LLM_BASE_URL or "https://api.openai.com/v1").rstrip("/")
    resp = await client.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg},
            ],
        },
    )
    resp.raise_for_status()
    data = resp.json()
    choices = data.get("choices") or []
    return ((choices[0].get("message") or {}).get("content") or "") if choices else ""
