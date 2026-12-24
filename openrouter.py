"""OpenRouter client for explicit generation and visual review requests."""

import json
import re
from dataclasses import dataclass, field
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


@dataclass(frozen=True)
class Config:
    base_url: str
    api_key: str = field(repr=False)
    models: tuple[str, ...]
    judge_model: str = ""


def read_config(path: Path) -> Config:
    if not path.is_file():
        raise ValueError("Copy .env.example to .env and set the API key and model IDs.")
    config = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not name or name in config:
            raise ValueError("Use one unique KEY=value entry per line in .env.")
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise ValueError("Unclosed quotation mark in .env.")
            value = value[1:-1].strip()
        config[name] = value

    for name in ("OPENROUTER_BASE_URL", "OPENROUTER_API_KEY", "OPENROUTER_MODEL"):
        if not config.get(name):
            raise ValueError(f"Set {name} in .env.")
    base = urlsplit(config["OPENROUTER_BASE_URL"])
    if (base.scheme != "https" or not base.hostname or base.username is not None
            or base.query or base.fragment):
        raise ValueError("Use an HTTPS base URL without credentials, a query or a fragment.")
    key = config["OPENROUTER_API_KEY"]
    if not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("Invalid OPENROUTER_API_KEY format.")

    # Validate the entire list before making the first billable request.
    models = [item.strip() for item in config["OPENROUTER_MODEL"].split(",")]
    judge = config.get("OPENROUTER_JUDGE_MODEL", "")
    model_id = re.compile(r"[a-zA-Z0-9_~-][a-zA-Z0-9._~-]*/[a-zA-Z0-9_~-][a-zA-Z0-9._~:+-]*")
    if judge and not model_id.fullmatch(judge):
        raise ValueError("Set OPENROUTER_JUDGE_MODEL to one provider/model ID or leave it blank.")
    for index, model in enumerate(models, 1):
        if not model_id.fullmatch(model):
            raise ValueError(f"Invalid OPENROUTER_MODEL entry {index}. Use comma-separated provider/model IDs.")
    return Config(config["OPENROUTER_BASE_URL"].rstrip("/"), key, tuple(dict.fromkeys(models)), judge)


def complete(prompt: str, config: Config, model: str) -> tuple[str, dict]:
    return chat([{"role": "user", "content": prompt}], config, model, timeout=1200)


def chat(messages: list[dict], config: Config, model: str, *, effort: str | None = None,
         timeout: int = 300, response_format: dict | None = None) -> tuple[str, dict]:
    payload = {"model": model, "messages": messages, "stream": False}
    if effort:
        payload["reasoning"] = {"effort": effort}
    if response_format:
        payload["response_format"] = response_format
    request = Request(
        config.base_url + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + config.api_key,
        },
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            result = json.load(response)
    except HTTPError as exc:
        exc.close()
        hint = {401: "Check your API key.", 402: "Check your credits.", 429: "Rate limit exceeded."}.get(
            exc.code, "Check the endpoint, model ID and provider status."
        )
        raise RuntimeError(f"OpenRouter HTTP {exc.code}. {hint}") from None
    except (URLError, OSError, HTTPException, ValueError):
        raise RuntimeError("OpenRouter connection failed, timed out or returned invalid JSON.") from None

    # Never print provider error bodies or persist headers, credentials or reasoning.
    try:
        if result.get("error"):
            raise RuntimeError("OpenRouter reported an error. Check the model and account status.")
        choice = result["choices"][0]
        if choice.get("error") or choice.get("finish_reason") == "error":
            raise RuntimeError("The provider reported an error during generation.")
        content = choice["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError
        usage = result.get("usage") or {}
        return content, {
            "model": result.get("model") or model,
            "finish_reason": choice.get("finish_reason"),
            "usage": {k: usage[k] for k in ("prompt_tokens", "completion_tokens",
                                           "total_tokens", "cost") if k in usage},
        }
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise RuntimeError("OpenRouter returned no usable text response.") from None
