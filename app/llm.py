"""Chat over any OpenAI-compatible provider (NVIDIA, Groq, Gemini)."""
import asyncio
import json
import logging
import time

import httpx

from . import config

log = logging.getLogger("llm")


_client = None
PATIENCE = 12  # seconds for a whole answer before the backup is asked instead
BUSY_WAITS = (1, 3, 6)  # seconds between tries when the provider says it is busy


def client():
    """One connection pool, so each call skips the connection setup."""
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=config.TIMEOUT, limits=httpx.Limits(keepalive_expiry=120))
    return _client


class LLMError(Exception):
    pass


class Busy(LLMError):
    pass


async def _stream(name, model, messages, max_tokens, temperature):
    p = config.PROVIDERS[name]
    body = {"model": model, "messages": messages, "stream": True, "max_tokens": max_tokens + p.get("thinking", 0),
            "temperature": temperature, "top_p": config.TOP_P, **p["extra"]}
    async with client().stream("POST", p["url"].rstrip("/") + "/chat/completions", json=body,
                               headers={"Authorization": f"Bearer {p['key']}"}) as r:
        if r.status_code != 200:
            raise (Busy if r.status_code in (429, 502, 503) else LLMError)(f"HTTP {r.status_code}")
        async for line in r.aiter_lines():
            if not line.startswith("data:") or line[5:].strip() in ("", "[DONE]"):
                continue
            for choice in json.loads(line[5:]).get("choices") or []:
                if text := (choice.get("delta") or {}).get("content"):
                    yield text


def _models(name):
    """(provider, model) pairs; a provider may list several models, separated by commas, to try in order."""
    p = config.PROVIDERS.get(name)
    return [(name, m.strip()) for m in p["model"].split(",") if m.strip()] if p and p["key"] else []


async def stream(messages, max_tokens=None, temperature=None, first_token_timeout=None):
    """Yield the finished text of the first model that answers. If the main one is busy, failing or stalled, the backup is
    asked at once; if that cannot answer either, they are tried again after a short wait."""
    main = _models(config.LLM_PROVIDER)
    backup = _models(config.LLM_FALLBACK_PROVIDER) if config.LLM_FALLBACK_PROVIDER != config.LLM_PROVIDER else []
    queue = main + backup
    for wait in (*BUSY_WAITS, None):
        again = []
        patience = PATIENCE if wait == BUSY_WAITS[0] and backup else config.TIMEOUT
        for name, model in queue:
            started, text = time.time(), ""
            gen = _stream(name, model, messages, max_tokens or config.MAX_TOKENS,
                          config.TEMPERATURE if temperature is None else temperature)
            try:
                async with asyncio.timeout(patience):
                    text = await asyncio.wait_for(anext(gen), first_token_timeout or config.FIRST_TOKEN_TIMEOUT)
                    async for more in gen:
                        text += more
            except (LLMError, httpx.HTTPError, TimeoutError, StopAsyncIteration, json.JSONDecodeError) as e:
                log.info("%s (%s) could not answer: %s %s", name, model, type(e).__name__, e)
                await gen.aclose()
                if isinstance(e, (Busy, TimeoutError)):
                    again.append((name, model))
                continue
            log.info("%s (%s): %d characters in %.1fs", name, model, len(text), time.time() - started)
            yield text
            return
        if not again or wait is None:
            break
        queue = again  # only a busy or slow model is worth asking again
        await asyncio.sleep(wait)
    log.warning("No language model could answer")
    raise LLMError("No language model is available")


async def complete(messages, max_tokens, timeout):
    async def run():
        return "".join([t async for t in stream(messages, max_tokens, 0.0, timeout)])
    return (await asyncio.wait_for(run(), timeout)).strip()
