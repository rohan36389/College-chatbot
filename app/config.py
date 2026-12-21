"""Settings, read from .env in the project root."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _s(name, default=""):
    return os.getenv(name, default).strip()


def _path(name, default):
    p = Path(_s(name, default))
    p = p if p.is_absolute() else ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


SITE_URL = _s("SITE_URL", "https://vjit.edu.in/")
REFRESH_INTERVAL_MINUTES = float(_s("REFRESH_INTERVAL_MINUTES", "60"))
FULL_REFRESH_HOURS = float(_s("FULL_REFRESH_HOURS", "24"))
MAX_PDFS = int(_s("MAX_PDFS", "200"))
OCR_MAX_PAGES = int(_s("OCR_MAX_PAGES", "20"))

PROVIDERS = {
    "nvidia": {
        "url": _s("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
        "key": _s("NVIDIA_API_KEY"),
        "model": _s("NVIDIA_MODEL"),
        # Skip the hidden reasoning phase: answers are grounded in retrieved text.
        "extra": {"chat_template_kwargs": {"enable_thinking": False}},
    },
    "groq": {
        "url": "https://api.groq.com/openai/v1",
        "key": _s("GROQ_API_KEY"),
        "model": _s("GROQ_MODEL"),
        # Its models always reason a little before answering; "thinking" is the extra room for that.
        "extra": {"reasoning_effort": "low"},
        "thinking": 400,
    },
    "gemini": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key": _s("GEMINI_API_KEY"),
        "model": _s("GEMINI_MODEL"),
        "extra": {},
    },
}
LLM_PROVIDER = _s("LLM_PROVIDER", "nvidia")
LLM_FALLBACK_PROVIDER = _s("LLM_FALLBACK_PROVIDER", "none")
FIRST_TOKEN_TIMEOUT = float(_s("LLM_FIRST_TOKEN_TIMEOUT_S", "15"))
TEMPERATURE = float(_s("TEMPERATURE", "0.4"))
TOP_P = float(_s("TOP_P", "0.7"))
MAX_TOKENS = int(_s("MAX_OUTPUT_TOKENS") or _s("MAX_TOKENS", "1500"))
TIMEOUT = float(_s("TIMEOUT", "60"))

EMBEDDING_MODEL = _s("EMBEDDING_MODEL", "BAAI/bge-base-en-v1.5")
RERANK_MODEL = _s("RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")
TOP_K = int(_s("TOP_K", "5"))
RERANK_TOP_K = int(_s("RERANK_TOP_K", "3"))
CONFIDENCE_THRESHOLD = float(_s("CONFIDENCE_THRESHOLD", "0.45"))

VECTOR_DB_PATH = _path("VECTOR_DB_PATH", "knowledge/runtime/vector_store.db")
ANALYTICS_DB_PATH = _path("SQLITE_DB_PATH", "analytics.db")
