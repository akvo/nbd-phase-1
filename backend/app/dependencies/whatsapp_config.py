"""WhatsApp Twilio API dependency settings."""

import logging
from typing import Optional
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.services.spatial_service import normalize_country_name

logger = logging.getLogger(__name__)


def normalize_wa_number(raw: Optional[str]) -> str:
    """Normalize a WhatsApp number to 'whatsapp:+...' format."""
    if not raw or not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if not cleaned.startswith("whatsapp:"):
        return f"whatsapp:{cleaned}"
    return cleaned


class WhatsAppChannelConfig(BaseModel):
    phone_number: str
    country: Optional[str] = None
    basin_code: Optional[str] = None
    default_language: Optional[str] = None
    auto_language: bool = False


class WhatsAppConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # Field names must match env var names (case-insensitive)
    twilio_account_sid: str = Field(...)
    twilio_auth_token: str = Field(...)
    twilio_number: str = Field(...)
    twilio_channels: str = Field(default="")
    wa_location_list_threshold: int = Field(default=10)

    def _parse_channels(self) -> list[WhatsAppChannelConfig]:
        """Parse TWILIO_CHANNELS ('COUNTRY:LANG:whatsapp:+...,...')."""
        raw = (self.twilio_channels or "").strip()
        if not raw:
            return []

        channels: list[WhatsAppChannelConfig] = []
        for item in raw.split(","):
            entry = item.strip()
            if not entry:
                continue
            parts = entry.split(":", 2)
            if len(parts) != 3:
                logger.warning(
                    "Ignoring invalid TWILIO_CHANNELS entry: %s", entry
                )
                continue
            country_raw, lang_raw, num_raw = parts
            norm_num = normalize_wa_number(num_raw)
            norm_country = normalize_country_name(country_raw)
            lang = lang_raw.strip().lower() or None
            if not norm_num or not norm_country:
                continue
            basin_code = (
                "KAGERA"
                if norm_country in ("Burundi", "Tanzania", "Rwanda")
                else None
            )
            channels.append(
                WhatsAppChannelConfig(
                    phone_number=norm_num,
                    country=norm_country,
                    basin_code=basin_code,
                    default_language=lang,
                    auto_language=bool(lang),
                )
            )
        return channels

    def resolve_channel(
        self, to_number: Optional[str]
    ) -> Optional[WhatsAppChannelConfig]:
        """Resolve incoming Twilio 'To' number to a channel config.

        Parses TWILIO_CHANNELS ('BI:fr:whatsapp:+...,TZ:sw:whatsapp:+...').
        Falls back to legacy TWILIO_NUMBER (Kenya) only when TWILIO_CHANNELS
        is empty/unset or when to_number matches TWILIO_NUMBER. Returns None
        (fail closed) for unknown numbers when TWILIO_CHANNELS is active.
        """
        legacy_num = normalize_wa_number(self.from_number)
        legacy_cfg = WhatsAppChannelConfig(
            phone_number=legacy_num,
            country="Kenya",
            basin_code=None,
            default_language=None,
            auto_language=False,
        )

        if not (self.twilio_channels or "").strip():
            return legacy_cfg

        channels = self._parse_channels()
        norm_to = normalize_wa_number(to_number)
        for ch in channels:
            if ch.phone_number == norm_to:
                return ch

        if norm_to and norm_to == legacy_num:
            return legacy_cfg

        return None

    @property
    def account_sid(self) -> str:
        return self.twilio_account_sid

    @property
    def auth_token(self) -> str:
        return self.twilio_auth_token

    @property
    def from_number(self) -> str:
        return self.twilio_number


def get_whatsapp_config() -> WhatsAppConfig:
    return WhatsAppConfig()
