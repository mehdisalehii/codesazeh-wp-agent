"""
config.py - all settings in one place.

Reads the .env file and defines:
  - the WordPress connection
  - the LLM providers (name -> base url -> key name)
  - which model, creativity (temperature) and output limit every agent uses
  - the quality rules and the logging setup
"""
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")


def env(name, default=""):
    return str(os.getenv(name) or default).strip()


# ---------------------------------------------------------------- WordPress
WP_URL = env("WP_URL", "https://codesazeh.ir").rstrip("/")
WP_USER = env("WP_USER")
WP_APP_PASSWORD = env("WP_APP_PASSWORD")
WP_POST_STATUS = env("WP_POST_STATUS", "draft")
WP_CATEGORY = env("WP_CATEGORY", "مقالات")

# ---------------------------------------------------------------- LLM providers
# To add a provider (any service that speaks the OpenAI API): add one line here
# and put its key in .env.
PROVIDERS = {
    "groq":       {"base_url": "https://api.groq.com/openai/v1", "key_env": "GROQ_API_KEY"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1",   "key_env": "OPENROUTER_API_KEY"},
    "openai":     {"base_url": "https://api.openai.com/v1",      "key_env": "OPENAI_API_KEY"},
}
DEFAULT_PROVIDER = env("DEFAULT_PROVIDER", "groq")
DEFAULT_MODEL = env("DEFAULT_MODEL", "openai/gpt-oss-120b")

# Creativity (temperature) and maximum answer length (max_tokens) of every agent.
# Low temperature = stable and predictable, high = more varied.
AGENTS = {
    "topic_finder":   {"temperature": 0.9, "max_tokens": 3000},   # wants varied ideas
    "analyzer":       {"temperature": 0.2, "max_tokens": 1500},   # almost a classification
    "writer":         {"temperature": 0.7, "max_tokens": 10000},   # fluent but controlled
    "reviewer":       {"temperature": 0.1, "max_tokens": 1500},   # scores should be stable
    "image_reviewer": {"temperature": 0.1, "max_tokens": 700},    # free Groq limits output tokens
    "link_picker":    {"temperature": 0.2, "max_tokens": 700},    # free Groq limits output tokens
    "image_prompter": {"temperature": 0.7, "max_tokens": 3000},   # writes the image prompts
}


def agent_config(agent):
    """Provider, model and settings of one agent: its own .env values, otherwise the defaults."""
    prefix = agent.upper()
    provider = env(f"{prefix}_PROVIDER") or DEFAULT_PROVIDER
    # A model name belongs to one provider, so the default model is only used with the default provider.
    model = env(f"{prefix}_MODEL") or (DEFAULT_MODEL if provider == DEFAULT_PROVIDER else "")
    info = PROVIDERS.get(provider, {"base_url": "", "key_env": ""})
    return {
        "agent": agent,
        "provider": provider,
        "model": model,
        "base_url": info["base_url"],
        "api_key": env(info["key_env"]) if info["key_env"] else "",
        "key_env": info["key_env"],
        "custom": bool(env(f"{prefix}_PROVIDER") or env(f"{prefix}_MODEL")),
        **AGENTS[agent],
    }


# ---------------------------------------------------------------- Images
IMAGE_PROVIDER = env("IMAGE_PROVIDER", "pollinations")      # pollinations | cloudflare
CF_ACCOUNT_ID = env("CF_ACCOUNT_ID")
CF_API_TOKEN = env("CF_API_TOKEN")
IMAGE_REVIEW = os.getenv("IMAGE_REVIEW", "0") == "1"
CF_IMAGE_STEPS = int(os.getenv("CF_IMAGE_STEPS", "8"))
IMAGE_CROP = env("IMAGE_CROP", "none")        # none | 4:3 | 16:9
CF_IMAGE_MODEL = env("CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell")
IMAGE_WIDTH = int(env("IMAGE_WIDTH", 1344))    # used only by models that accept width/height
IMAGE_HEIGHT = int(env("IMAGE_HEIGHT", 768))
IMAGE_COUNT = 3              # images per article
MIN_IMAGE_SCORE = 70         # the image reviewer must give at least this score
MAX_IMAGE_TRIES = 2          # tries per image; the best one is used if none passes
LOGO_PATH = ROOT / "assets" / "logo.png"
FONT_PATH = ROOT / "assets" / "fonts" / "Vazirmatn-Bold.ttf"
BRAND_ACCENT = (37, 99, 235)
LOGO_ON_BODY_IMAGES = True

# ---------------------------------------------------------------- Quality rules
MIN_SCORE = int(env("MIN_SCORE", 70))        # reviewer score needed to approve an article
MIN_WORDS = int(env("MIN_WORDS", 700))       # minimum article length
MAX_REWRITES = int(env("MAX_REWRITES", 2))   # how many times the writer may rewrite a rejected article

# External links are allowed ONLY to the home page of these official sites, at most MAX_EXTERNAL_LINKS per article.
TRUSTED_SITES = ["laravel.com", "php.net", "wordpress.org", "nextjs.org", "python.org", "developer.mozilla.org"]
MAX_EXTERNAL_LINKS = 2


# ---------------------------------------------------------------- Logging
log = logging.getLogger("agents")


def setup_logging():
    """Console shows a short summary, logs/app.log keeps everything (including tracebacks)."""
    (ROOT / "logs").mkdir(exist_ok=True)
    log.setLevel(logging.DEBUG)
    log.handlers.clear()
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    logfile = logging.FileHandler(ROOT / "logs" / "app.log", encoding="utf-8")
    logfile.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s"))
    log.addHandler(console)
    log.addHandler(logfile)
