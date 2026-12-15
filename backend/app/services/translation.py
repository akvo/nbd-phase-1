import json
import os
from functools import lru_cache
from typing import Any, Dict, List


@lru_cache(maxsize=1)
def _load_translations_config() -> Dict[str, Any]:
    config_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "config",
        "whatsapp_translations.json",
    )
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


_DATA = _load_translations_config()
SWAHILI_TRANSLATIONS: Dict[str, str] = _DATA.get("swahili_fallbacks", {})
BOT_MESSAGES: Dict[str, Dict[str, str]] = _DATA.get("bot_messages", {})


def get_translation(
    translations: List[Dict[str, Any]] | None, lang: str, fallback: str
) -> str:
    """Find text for 'lang' in translations list, else return fallback."""
    if translations:
        for entry in translations:
            if entry.get("language") == lang:
                val = entry.get("name")
                if val:
                    return val
    # Fallback to local dict for Swahili if missing in DB list
    if lang == "sw" and fallback in SWAHILI_TRANSLATIONS:
        return SWAHILI_TRANSLATIONS[fallback]
    return fallback


def get_bot_message(key: str, lang: str, **kwargs: Any) -> str:
    """Return localized bot message for `key` and `lang` (fallback: en)."""
    lang_map = BOT_MESSAGES.get(lang) or BOT_MESSAGES.get("en", {})
    template = lang_map.get(key) or BOT_MESSAGES.get("en", {}).get(key, key)
    if kwargs:
        return template.format(**kwargs)
    return template
