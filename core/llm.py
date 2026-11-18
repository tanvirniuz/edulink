"""
EduLink brain: one LLM client that survives free-tier problems.

Why this exists
---------------
Free APIs change their model lists and rate limits often. Your old code called a
single hard-coded model and swallowed every error (`except Exception: sleep`),
so a removed model or a 429 looked like "the robot just stops answering".

This client tries, in order: OpenAI -> Groq -> Gemini -> local Ollama (optional)
and inside each provider it tries several models. Rate-limited or broken
providers/models are skipped for a cooldown period. Everything goes through the
OpenAI-compatible endpoints, so there is only one code path.

Configure in .env (all optional except at least one provider):
    OPENAI_API_KEY=...
    OPENAI_MODELS=gpt-5.6-luna
    GROQ_API_KEY=...
    GROQ_MODELS=openai/gpt-oss-20b,openai/gpt-oss-120b,llama-3.3-70b-versatile,llama-3.1-8b-instant
    GEMINI_API_KEY=...
    GEMINI_MODELS=gemini-flash-lite-latest,gemini-flash-latest
    OLLAMA_MODEL=llama3.2:3b          # set this to enable the offline fallback
    STT_MODELS=whisper-large-v3-turbo,whisper-large-v3
Check each provider's current model list before your demo.
"""

import os
import time
import logging

from openai import OpenAI

try:
    import openai
    _RATE = openai.RateLimitError
    _CONN = (openai.APIConnectionError, openai.APITimeoutError)
    _STATUS = openai.APIStatusError
except Exception:  # pragma: no cover
    _RATE, _CONN, _STATUS = (Exception,), (Exception,), Exception


class LLMUnavailable(RuntimeError):
    pass


def _split(value, default):
    raw = os.getenv(value, default)
    return [m.strip() for m in raw.split(",") if m.strip()]


class LLMClient:
    def __init__(self, timeout=15.0, verbose=True):
        self.verbose = verbose
        self.timeout = timeout
        self.cooldown_until = {}      # (provider, model) -> time
        self.last_failure = {}
        self.providers = []           # (name, client, [models])

        if os.getenv("OPENAI_API_KEY"):
            self.providers.append((
                "openai",
                OpenAI(api_key=os.environ["OPENAI_API_KEY"],
                       timeout=timeout, max_retries=0),
                _split("OPENAI_MODELS", "gpt-5.6-luna"),
            ))
        if os.getenv("GROQ_API_KEY"):
            self.providers.append((
                "groq",
                OpenAI(api_key=os.environ["GROQ_API_KEY"],
                       base_url="https://api.groq.com/openai/v1",
                       timeout=timeout, max_retries=0),
                _split("GROQ_MODELS",
                       "openai/gpt-oss-20b,openai/gpt-oss-120b,"
                       "llama-3.3-70b-versatile,llama-3.1-8b-instant"),
            ))
        if os.getenv("GEMINI_API_KEY"):
            self.providers.append((
                "gemini",
                OpenAI(api_key=os.environ["GEMINI_API_KEY"],
                       base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
                       timeout=timeout, max_retries=0),
                _split("GEMINI_MODELS", "gemini-flash-lite-latest,gemini-flash-latest"),
            ))
        if os.getenv("OLLAMA_MODEL"):
            self.providers.append((
                "ollama",
                OpenAI(api_key="ollama",
                       base_url=os.getenv("OLLAMA_URL", "http://localhost:11434/v1"),
                       timeout=60.0, max_retries=0),
                [os.environ["OLLAMA_MODEL"]],
            ))
        if not self.providers:
            raise LLMUnavailable(
                "No LLM provider configured. Put OPENAI_API_KEY or GROQ_API_KEY "
                "(and optionally GEMINI_API_KEY / OLLAMA_MODEL) in your .env file.")

    def _log(self, msg):
        logging.getLogger(__name__).info('%s', msg)
        if self.verbose:
            print("[LLM]", msg)

    def chat(self, messages, tools=None, max_tokens=400, json_mode=False, temperature=0.4):
        """Return (message, 'provider/model'). Raises LLMUnavailable if all fail."""
        errors = []
        for name, client, models in self.providers:
            for model in models:
                key = (name, model)
                if time.time() < self.cooldown_until.get(key, 0):
                    wait = max(1, int(self.cooldown_until[key] - time.time()) + 1)
                    errors.append(f"{name}/{model}: retry in {wait}s; "
                                  + self.last_failure.get(key, 'temporary provider cooldown'))
                    continue
                kwargs = dict(model=model, messages=messages, temperature=temperature)
                if name == "openai":
                    kwargs["max_completion_tokens"] = max_tokens
                    if model.startswith(("gpt-5", "gpt-6")):
                        kwargs["reasoning_effort"] = "none"
                else:
                    kwargs["max_tokens"] = max_tokens
                    if name == 'groq' and model.startswith('openai/gpt-oss-'):
                        kwargs['reasoning_effort'] = 'low'
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"
                if json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                try:
                    try:
                        resp = client.chat.completions.create(**kwargs)
                    except _STATUS as exc:
                        body = getattr(exc, 'body', {})
                        detail = body.get('error', body) if isinstance(body, dict) else {}
                        # Groq JSON object mode can reject generated JSON. Retry
                        # once without relaxing validation or exposing raw output.
                        if (name == 'groq' and json_mode and getattr(exc, 'status_code', None) == 400
                                and isinstance(detail, dict) and detail.get('code') == 'json_validate_failed'):
                            resp = client.chat.completions.create(**kwargs)
                        else:
                            raise
                    return resp.choices[0].message, f"{name}/{model}"
                except _RATE as e:
                    # Daily limits last long, per-minute limits are short. Be conservative.
                    self.cooldown_until[key] = time.time() + 60
                    errors.append(f"{name}/{model}: rate limited")
                    self.last_failure[key] = 'rate limited; check provider usage/quota'
                    self._log(f"{name}/{model} rate limited, trying next")
                except _CONN as e:
                    self.cooldown_until[key] = time.time() + 20
                    errors.append(f"{name}/{model}: connection problem")
                    self.last_failure[key] = 'connection problem; check internet/provider availability'
                    self._log(f"{name}/{model} connection problem, trying next")
                    break                      # whole provider is probably unreachable
                except _STATUS as e:
                    code = getattr(e, "status_code", "?")
                    # 400/403/404 usually means model removed or feature unsupported
                    self.cooldown_until[key] = time.time() + (600 if code in (403, 404) else 30)
                    guidance = {400: 'request or generated JSON rejected; retry preparation',
                                401: 'credential rejected; update the local provider key',
                                403: 'access denied; check provider account/model permissions',
                                404: 'model unavailable; check configured model name'}.get(code, 'provider request failed')
                    self.last_failure[key] = f'HTTP {code}: {guidance}'
                    errors.append(f"{name}/{model}: " + self.last_failure[key])
                    self._log(f"{name}/{model} HTTP {code}, trying next")
                except Exception as e:
                    self.cooldown_until[key] = time.time() + 30
                    errors.append(f"{name}/{model}: {type(e).__name__}")
                    self.last_failure[key] = type(e).__name__
                    self._log(f"{name}/{model} {type(e).__name__}, trying next")
        raise LLMUnavailable("All providers failed: " + "; ".join(errors[-6:]))


# ------------------------------------------------------------ speech to text
def transcribe(path, language="en", verbose=True):
    """Try OpenAI, Groq, then local faster-whisper for a recorded audio file."""
    openai_key = os.getenv("OPENAI_API_KEY")
    if openai_key:
        try:
            client = OpenAI(api_key=openai_key, timeout=30.0, max_retries=0)
            with open(path, "rb") as audio_file:
                out = client.audio.transcriptions.create(
                    model=os.getenv("OPENAI_STT_MODEL", "gpt-transcribe"),
                    file=audio_file,
                )
            text = getattr(out, "text", "")
            if text.strip():
                return text.strip()
            if verbose:
                print("[STT] OpenAI returned an empty transcript.")
        except Exception as e:
            if verbose:
                print(f"[STT] OpenAI transcription failed: {type(e).__name__}")

    key = os.getenv("GROQ_API_KEY")
    if key:
        try:
            from groq import Groq
            client = Groq(api_key=key, timeout=20.0, max_retries=0)
            for model in _split("STT_MODELS", "whisper-large-v3-turbo,whisper-large-v3"):
                try:
                    with open(path, "rb") as f:
                        out = client.audio.transcriptions.create(
                            file=(os.path.basename(path), f.read()),
                            model=model, response_format="text", language=language)
                    return (out if isinstance(out, str) else getattr(out, "text", "")).strip()
                except Exception as e:
                    if verbose:
                        print(f"[STT] {model} failed: {type(e).__name__}")
        except ImportError:
            pass
    try:                                       # offline fallback (pip install faster-whisper)
        from faster_whisper import WhisperModel
        global _LOCAL_WHISPER
        if "_LOCAL_WHISPER" not in globals():
            _LOCAL_WHISPER = WhisperModel("base.en", compute_type="int8")
        segments, _ = _LOCAL_WHISPER.transcribe(path, language=language)
        return " ".join(s.text for s in segments).strip()
    except ImportError:
        if verbose:
            print("[STT] No cloud transcription succeeded and faster-whisper is not installed.")
    except Exception as e:
        if verbose:
            print("[STT] local whisper failed:", type(e).__name__)
    return ""
