"""Minimal multi-provider text client.

Follows the conventions of the fleet's `tools/genkit` wrapper (same env var
names, same provider-qualified model ids) but is self-contained so this repo
runs on its own. Credentials are read from the environment and never written
anywhere.

    gemini:<model>   needs GEMINI_API_KEY
    ollama:<model>   needs a reachable OLLAMA_HOST, default http://localhost:11434
    openrouter:<model> needs OPENROUTER_API_KEY

An unreachable provider raises. Nothing here invents an answer, because a
fabricated response in a fabrication study would be beyond parody.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
OPENROUTER_BASE = "https://openrouter.ai/api/v1/chat/completions"


def ollama_base() -> str:
    return os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


class ModelError(RuntimeError):
    pass


def split_spec(spec: str) -> tuple[str, str]:
    provider, _, model = spec.partition(":")
    if not model:
        raise ModelError(f"model spec must be provider:model, got {spec!r}")
    provider = {"or": "openrouter", "local": "ollama"}.get(provider, provider)
    if provider not in ("gemini", "ollama", "openrouter"):
        raise ModelError(f"unknown provider {provider!r}")
    return provider, model


def _post(url: str, payload: dict, headers: dict | None = None, timeout: float = 300.0) -> dict:
    data = json.dumps(payload).encode()
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode()[:400]
        raise ModelError(f"HTTP {exc.code} from {url.split('?')[0]}: {body}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise ModelError(f"{url.split('?')[0]}: {exc}") from None


def generate(spec: str, prompt: str, system: str = "", temperature: float = 0.0,
             timeout: float = 300.0) -> str:
    provider, model = split_spec(spec)

    if provider == "gemini":
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise ModelError("GEMINI_API_KEY is not set")
        body: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        out = _post(f"{GEMINI_BASE}/{model}:generateContent?key={key}", body, timeout=timeout)
        cands = out.get("candidates") or []
        if not cands:
            raise ModelError(f"gemini returned no candidates: {json.dumps(out)[:300]}")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
        if not text.strip():
            raise ModelError(f"gemini returned empty text, finish="
                             f"{cands[0].get('finishReason')}")
        return text

    if provider == "ollama":
        msgs = ([{"role": "system", "content": system}] if system else []) + \
               [{"role": "user", "content": prompt}]
        body = {"model": model, "messages": msgs, "stream": False,
                "think": False, "options": {"temperature": temperature}}
        out = _post(f"{ollama_base()}/api/chat", body, timeout=timeout)
        text = (out.get("message") or {}).get("content", "")
        if not text.strip():
            raise ModelError(f"ollama returned empty text: {json.dumps(out)[:300]}")
        return text

    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise ModelError("OPENROUTER_API_KEY is not set")
    msgs = ([{"role": "system", "content": system}] if system else []) + \
           [{"role": "user", "content": prompt}]
    body = {"model": model, "messages": msgs, "temperature": temperature}
    out = _post(OPENROUTER_BASE, body,
                headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
    choices = out.get("choices") or []
    if not choices:
        raise ModelError(f"openrouter returned no choices: {json.dumps(out)[:300]}")
    text = (choices[0].get("message") or {}).get("content", "")
    if not text.strip():
        raise ModelError("openrouter returned empty text")
    return text
