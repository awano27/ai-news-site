"""Auto-collect configuration."""

import os
import re
from pathlib import Path

# Repo root resolution. Order:
#   1. PROJECT_ROOT env override (lets workflows pin a specific path)
#   2. Two levels above this file (src/auto_collect/config.py → repo root)
# Works for Windows, WSL (/mnt/c/...), and GitHub Actions runners.
_env_root = os.environ.get("PROJECT_ROOT")
if _env_root:
    PROJECT_ROOT = Path(_env_root).resolve()
else:
    PROJECT_ROOT = Path(__file__).resolve().parents[2]

INPUT_DAY_DIR = PROJECT_ROOT / "input" / "day"
LOG_DIR = PROJECT_ROOT / "logs" / "auto_collect"

# Ollama. Use IPv4 loopback, not "localhost": on the owner's Windows PC,
# localhost resolves to [::1], and wslrelay forwards that to an old Ollama
# inside WSL that never answers. The Windows daemon listens on 127.0.0.1.
_DEFAULT_OLLAMA_ORIGIN = "http://127.0.0.1:11434"


def ollama_origin() -> str:
    """Client origin for Ollama. OLLAMA_BASE_URL wins over OLLAMA_HOST."""
    raw = (os.environ.get("OLLAMA_BASE_URL") or os.environ.get("OLLAMA_HOST") or "").strip()
    if not raw:
        return _DEFAULT_OLLAMA_ORIGIN
    if "://" not in raw:
        raw = "http://" + raw
    raw = raw.rstrip("/")
    for suffix in ("/v1/chat/completions", "/api/generate", "/api/tags", "/v1", "/api"):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)].rstrip("/")
            break
    return raw or _DEFAULT_OLLAMA_ORIGIN


def ollama_generate_url() -> str:
    return ollama_origin() + "/api/generate"


def ollama_chat_url() -> str:
    return ollama_origin() + "/v1/chat/completions"


OLLAMA_URL = ollama_generate_url()
OLLAMA_CHAT_URL = ollama_chat_url()
OLLAMA_MODEL = "gemma3:4b"
OLLAMA_TIMEOUT = 120

# A signal that a story is about AI. Feeds with "ai_filter" and the basic
# edition's general feeds must match it in the title or the excerpt.
AI_TOPIC = re.compile(
    r"(?<![a-z])(?:ai|llms?|gpu|ml|agi)(?![a-z])|artificial intelligence|machine learning|"
    r"chatgpt|openai|claude|gemini|gpt[-‑\s]?\d|anthropic|deepseek|qwen|nvidia|"
    r"deepmind|synthid|copilot|mistral|language model|neural network|deep learning|"
    r"人工知能|機械学習|言語モデル|深層学習|生成モデル|ディープラーニング", re.I)

# RSS feeds (English). Optional keys:
#   ai_filter: keep only the rows that match AI_TOPIC.
#   kind "sitemap": the site has no feed. Open its newest pages under `paths`.
EN_RSS_FEEDS = [
    {"name": "OpenAI", "url": "https://openai.com/news/rss.xml", "category": "AI Research", "priority": 1},
    {"name": "Google AI", "url": "https://blog.google/technology/ai/rss/", "category": "AI Research", "priority": 1},
    {"name": "Anthropic", "url": "https://www.anthropic.com/sitemap.xml", "category": "AI Research", "priority": 1,
     "kind": "sitemap", "paths": ("/news/", "/engineering/", "/research/")},
    {"name": "Google DeepMind", "url": "https://deepmind.google/blog/rss.xml", "category": "AI Research", "priority": 1},
    {"name": "Google Research", "url": "https://research.google/blog/rss/", "category": "AI Research", "priority": 1},
    {"name": "Mistral AI", "url": "https://mistral.ai/rss.xml", "category": "AI Research", "priority": 1},
    {"name": "NVIDIA", "url": "https://blogs.nvidia.com/feed/", "category": "AI News", "priority": 1, "ai_filter": True},
    {"name": "GitHub Blog", "url": "https://github.blog/ai-and-ml/feed/", "category": "Open Source", "priority": 1, "ai_filter": True},
    {"name": "GitHub Changelog", "url": "https://github.blog/changelog/feed/", "category": "Open Source", "priority": 1, "ai_filter": True},
    {"name": "Hugging Face", "url": "https://huggingface.co/blog/feed.xml", "category": "Open Source", "priority": 2},
    {"name": "TechCrunch AI", "url": "https://techcrunch.com/category/artificial-intelligence/feed/", "category": "AI News", "priority": 2},
    {"name": "The Verge AI", "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "category": "AI News", "priority": 2},
    {"name": "MIT Tech Review", "url": "https://www.technologyreview.com/feed/", "category": "AI Research", "priority": 2, "ai_filter": True},
    {"name": "Simon Willison", "url": "https://simonwillison.net/atom/entries/", "category": "AI News", "priority": 2, "ai_filter": True},
    {"name": "The Decoder", "url": "https://the-decoder.com/feed/", "category": "AI News", "priority": 2},
    {"name": "Ars Technica AI", "url": "https://arstechnica.com/ai/feed/", "category": "AI News", "priority": 2},
]

# Japanese RSS feeds
JP_RSS_FEEDS = [
    {"name": "Sakana AI", "url": "https://sakana.ai/feed.xml", "category": "AI Research", "priority": 1},
    {"name": "ITmedia AI+", "url": "https://rss.itmedia.co.jp/rss/2.0/aiplus.xml", "category": "AI News", "priority": 2},
    {"name": "Publickey", "url": "https://www.publickey1.jp/atom.xml", "category": "Tech News", "priority": 2, "ai_filter": True},
    {"name": "GIGAZINE", "url": "https://gigazine.net/news/rss_2.0/", "category": "Tech News", "priority": 3},
]

# Japanese AI keywords for filtering GIGAZINE. jp_collector matches the Latin
# ones as whole words, so names that only contain a keyword are listed outright.
JP_AI_KEYWORDS = [
    "AI", "人工知能", "機械学習", "LLM", "ChatGPT", "OpenAI", "Google AI",
    "GPU", "xAI", "ディープラーニング", "Claude", "Gemini", "GPT", "生成AI",
    "大規模言語モデル", "ニューラル", "自動運転", "画像生成", "音声認識",
]

# Hacker News
HN_MIN_SCORE = 50
HN_MAX_STORIES = 50
# Matched as whole words (optionally plural) by hn_collector, so product names
# that only contain a keyword (ChatGPT, vLLM, LiteLLM) are listed outright.
HN_AI_KEYWORDS = [
    "ai", "a.i.", "gpt", "chatgpt", "llm", "vllm", "litellm", "claude", "openai",
    "anthropic", "gemini", "mistral",
    "machine learning", "deep learning", "neural", "transformer", "diffusion",
    "stable diffusion", "midjourney", "copilot", "chatbot", "langchain",
    "rag", "vector", "embedding", "fine-tune", "fine-tuning", "fine-tuned",
    "inference", "nvidia",
    "hugging face", "ollama", "llama", "agent", "agentic", "autonomous",
]

# Collection settings
MAX_ARTICLES_IN_REPORT = 15
DATE_LOOKBACK_HOURS = 28

# X (Twitter) bookmarks via Obsidian vault.
# The vault is synced by C:/develop/obsidian/2026/scripts/x-sync (Playwright)
# every hour from x.com/i/bookmarks → 00 Inbox/X-Bookmarks/*.md.
# We read those .md files directly — no auth, no scraping in this repo.
_default_vault = "C:/develop/obsidian/2026" if os.name == "nt" else os.path.expanduser("~/vault")
OBSIDIAN_VAULT_PATH = Path(os.environ.get("OBSIDIAN_VAULT_PATH", _default_vault))
X_BOOKMARKS_DIR = OBSIDIAN_VAULT_PATH / "00 Inbox" / "X-Bookmarks"
X_LOOKBACK_HOURS = 36
