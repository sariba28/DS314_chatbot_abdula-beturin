"""Minimal client for any OpenAI-compatible chat-completions API (standard library only).

Configure with environment variables:
  LLM_API_KEY    secret key for the provider (without it the chatbot runs in offline mode)
  LLM_BASE_URL   e.g. https://api.openai.com/v1 or another provider's OpenAI-compatible URL
  LLM_MODEL      model name offered by that provider
Optional:
  LLM_MAX_TOKENS        reply limit (default 1500; "thinking" models spend part of it on reasoning)
  LLM_REASONING_EFFORT  low | medium | high, sent as reasoning_effort if the provider supports it
"""
import json
import os
import urllib.error
import urllib.request

TIMEOUT = 25


class LLMError(Exception):
    pass


def enabled():
    return bool(os.environ.get("LLM_API_KEY") and os.environ.get("LLM_BASE_URL") and os.environ.get("LLM_MODEL"))


def complete(messages, tools=None):
    """Send one chat-completions request and return the assistant message dict."""
    url = os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions"
    payload = {"model": os.environ["LLM_MODEL"], "messages": messages, "temperature": 0.2,
               "max_tokens": int(os.environ.get("LLM_MAX_TOKENS") or 1500)}
    if os.environ.get("LLM_REASONING_EFFORT"):
        payload["reasoning_effort"] = os.environ["LLM_REASONING_EFFORT"]
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST", headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + os.environ["LLM_API_KEY"]})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.load(resp)
        return data["choices"][0]["message"]
    except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as e:
        raise LLMError(type(e).__name__) from e
