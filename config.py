"""
config.py — Load and save bot configuration from config.json

Secrets can come from environment variables (recommended on Render/Replit):
  BOT_TOKEN, MONGODB_URI, TGMANDI_API_KEY
Env vars override config.json and are never written back to disk.
"""

import copy, json, os

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")

_ENV_MAP = {
    "bot_token":       "BOT_TOKEN",
    "mongodb_uri":     "MONGODB_URI",
    "tgmandi_api_key": "TGMANDI_API_KEY",
}

DEFAULT_CONFIG = {
    "bot_token":         "9089764857:AAE7TmFxbUj81hCOsJxMh2d3bZuwSqW-x7o",
    "owner_id":          8640994947,
    "owner_username":    "@FENIX_ON_PRIME",
    "bot_name":          "ᎬɢᴏɪꜱᴛɪᏟ 𝙽ᴜᴍ 𝚂ᴛᴏʀᴇ !!",
    "support_link":      "https://t.me/TheLordEgo",
    "sales_link":        "https://t.me/Nobelots",
    "upi_id":            "",
    "mongodb_uri":       "",
    "tgmandi_api_key":   "",
    "tgmandi_api_url":   "https://tgmandi.myvipsite.fun/api/v1",
    "pricing": {
        "server1_markup_pct": 15.0,
        "server2_markup_pct": 15.0,
        "manual_markup_pct":  0.0,
        "min_margin":         1.0,
    },
    "force_channels": [
        {"name": "Nobelots",            "username": "@Nobelots",         "link": "https://t.me/Nobelots"},
        {"name": "Nobelots Chat",       "username": "@NoblotsChat",      "link": "https://t.me/NoblotsChat"},
        {"name": "Nobelots Store Logs", "username": "@NoblotsStoreLogs", "link": "https://t.me/NoblotsStoreLogs"},
    ]
}

def _apply_env(cfg: dict) -> dict:
    for key, env in _ENV_MAP.items():
        val = os.environ.get(env)
        if val:
            cfg[key] = val
    return cfg

def load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        save_config(copy.deepcopy(DEFAULT_CONFIG))
        return _apply_env(copy.deepcopy(DEFAULT_CONFIG))
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    for k, v in DEFAULT_CONFIG.items():
        if k not in cfg:
            cfg[k] = copy.deepcopy(v)
        elif isinstance(v, dict) and isinstance(cfg.get(k), dict):
            for sk, sv in v.items():
                cfg[k].setdefault(sk, sv)
    return _apply_env(cfg)

def save_config(cfg: dict):
    out = dict(cfg)
    for key, env in _ENV_MAP.items():
        if os.environ.get(env):
            out[key] = ""
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
