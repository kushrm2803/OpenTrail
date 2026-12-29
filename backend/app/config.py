import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
DEFAULTS = dotenv_values(ROOT / ".env.example", interpolate=False)
LOCAL_SETTINGS = dotenv_values(ROOT / ".env", interpolate=False)


def environment_overrides() -> dict[str, str]:
    return {name: os.environ[name] for name in DEFAULTS if name in os.environ}


def setting(name: str) -> str:
    value = os.environ.get(name, LOCAL_SETTINGS.get(name, DEFAULTS.get(name)))
    if not value or not value.strip():
        raise ValueError(f"Set {name} in the OpenTrail .env file.")
    return value.strip()


def service_url(name: str, value: str) -> str:
    url = urlsplit(value)
    if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None or url.query or url.fragment:
        raise ValueError(f"{name} must be an HTTP or HTTPS URL without credentials, a query or a fragment.")
    return value.rstrip("/")


API_HOST = setting("UVICORN_HOST")
API_PORT = int(setting("UVICORN_PORT"))
if not 1 <= API_PORT <= 65535:
    raise ValueError("UVICORN_PORT must be between 1 and 65535.")
API_ADDRESS = f"[{API_HOST}]" if ":" in API_HOST else API_HOST
API_URL = f"http://{API_ADDRESS}:{API_PORT}"

OLLAMA_HOST = setting("OLLAMA_HOST")
OLLAMA_URL = service_url("OLLAMA_HOST", OLLAMA_HOST if "://" in OLLAMA_HOST else f"http://{OLLAMA_HOST}")
OLLAMA_MODEL = setting("OLLAMA_MODEL")
GITHUB_API_URL = service_url("OPENTRAIL_GITHUB_API_URL", setting("OPENTRAIL_GITHUB_API_URL"))
GITHUB_WEB_URL = service_url("OPENTRAIL_GITHUB_WEB_URL", setting("OPENTRAIL_GITHUB_WEB_URL"))
