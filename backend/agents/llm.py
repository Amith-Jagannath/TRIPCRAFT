"""
Thin LLM wrapper so the rest of the codebase never imports a specific
provider's SDK directly. Swap providers by changing LLM_PROVIDER in .env -
no other file needs to change. Defaults to Gemini (free tier).
"""
from __future__ import annotations
import os

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").lower()


# "gemini-3.5-flash" (the old default) is now redirected by Google to
# gemini-3.6-flash, whose free tier allows only 20 requests a day per
# project and which often answers 503 "high demand". Use a primary model
# plus fallbacks; each model has its own daily free quota, so a 429 or 503
# on one moves on to the next instead of failing the whole step.
# Override with GEMINI_MODELS="model-a,model-b" in the environment.
GEMINI_MODELS = [
    m.strip()
    for m in os.getenv("GEMINI_MODELS", "gemini-3.8-flash,gemini-3.5-flash-lite,gemini-3.6-flash").split(",")
    if m.strip()
]

# Errors worth trying the next model for: quota (429), overload (503),
# deadline (504), or a model name the API no longer serves (404).
_RETRYABLE = ("429", "503", "504", "404", "quota", "high demand", "deadline", "not found")


def _call_gemini(prompt: str, max_tokens: int = 500) -> str:
    import google.generativeai as genai
    genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
    errors = []
    for name in GEMINI_MODELS:
        try:
            model = genai.GenerativeModel(name)
            # Cap each call at 30s with no automatic retries. The SDK default
            # is a 600s timeout plus up to 600s of retries on 503s, which can
            # hold one /plan request open for many minutes.
            resp = model.generate_content(
                prompt,
                generation_config={"max_output_tokens": max_tokens},
                request_options={"timeout": 30, "retry": None},
            )
            return resp.text.strip()
        except Exception as e:  # noqa: BLE001 - we classify by message below
            msg = str(e)
            errors.append(f"{name}: {msg.splitlines()[0][:160]}")
            if not any(k in msg.lower() for k in _RETRYABLE):
                break
    raise RuntimeError(" | ".join(errors))


def gemini_diagnostics(probe: bool = False) -> dict:
    """Safe summary of the LLM setup. Never returns the key. With
    probe=True it sends one tiny prompt (uses one request of quota on the
    first model that answers) and reports which model worked or why not."""
    key = os.getenv("GEMINI_API_KEY", "") or ""
    info = {
        "provider": LLM_PROVIDER,
        "key_set": bool(key.strip()),
        "key_length": len(key.strip()),
        "key_last4": key.strip()[-4:] if len(key.strip()) >= 8 else None,
        "models": GEMINI_MODELS,
    }
    if probe and LLM_PROVIDER == "gemini":
        try:
            info["probe_reply"] = _call_gemini("Reply with the single word: ok", max_tokens=5)[:20]
            info["probe_ok"] = True
        except Exception as e:  # noqa: BLE001
            info["probe_ok"] = False
            info["probe_errors"] = str(e)[:600]
    return info


def _call_claude(prompt: str, max_tokens: int = 500) -> str:
    import anthropic
    client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    resp = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
    )
    return resp.content[0].text.strip()


def _call_cohere(prompt: str, max_tokens: int = 500) -> str:
    import cohere
    client = cohere.Client(os.getenv("COHERE_API_KEY"))
    resp = client.chat(message=prompt, max_tokens=max_tokens)
    return resp.text.strip()


def call_llm(prompt: str, max_tokens: int = 500) -> str:
    try:
        if LLM_PROVIDER == "gemini":
            return _call_gemini(prompt, max_tokens)
        elif LLM_PROVIDER == "claude":
            return _call_claude(prompt, max_tokens)
        elif LLM_PROVIDER == "cohere":
            return _call_cohere(prompt, max_tokens)
        else:
            raise ValueError(f"Unknown LLM_PROVIDER: {LLM_PROVIDER}")
    except Exception as e:
        # Never let a flaky LLM call crash the whole agent graph - degrade
        # gracefully with a visible placeholder instead.
        return f"[LLM call failed: {e}]"
