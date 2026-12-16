import pytest
from app.services.translation import BOT_MESSAGES, get_bot_message


REQUIRED_KEYS = [
    "welcome_lang_menu",
    "terms_prompt",
    "terms_declined",
    "thank_you",
    "report_reset",
    "review_header",
    "review_invalid_header",
    "choose_location_under",
    "invalid_number_prompt",
    "ward_missing_error",
    "media_or_skip",
    "media_uploaded",
    "media_failed",
    "media_skipped",
    "none_value",
    "region_label",
    "fuzzy_prompt",
    "fuzzy_no_match",
    "fuzzy_pick_header",
    "fuzzy_retype_option",
    "unexpected_error",
]


@pytest.mark.parametrize("lang", ["en", "sw", "fr", "rw"])
def test_all_bot_messages_present_for_all_languages(lang: str):
    assert lang in BOT_MESSAGES
    for key in REQUIRED_KEYS:
        val = BOT_MESSAGES[lang].get(key)
        assert isinstance(val, str) and val.strip() != "", (
            f"Missing or empty '{key}' for '{lang}'"
        )


def test_get_bot_message_formatting_and_fallback():
    fr_terms = get_bot_message("terms_prompt", "fr")
    assert "Bienvenue" in fr_terms

    rw_under = get_bot_message(
        "choose_location_under", "rw", parent="Burera", menu="1: Butaro"
    )
    assert "Burera" in rw_under
    assert "1: Butaro" in rw_under

    # Unknown lang falls back to English
    en_thanks = get_bot_message("thank_you", "xx")
    assert "Thank you" in en_thanks
