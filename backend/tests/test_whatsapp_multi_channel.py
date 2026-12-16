import base64
import hashlib
import hmac
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.dependencies.whatsapp_config import get_whatsapp_config
from app.main import app
from app.models.whatsapp_session import WhatsAppSession
from app.seeds.form_seeder_helper import seed_forms
from app.seeds.spatial_seeder_helper import seed_spatial

client = TestClient(app)

AUTH_TOKEN = "test-auth-token"
LEGACY_NUMBER = "whatsapp:+14155238886"
BI_NUMBER = "whatsapp:+14155238801"
TZ_NUMBER = "whatsapp:+14155238802"
RW_NUMBER = "whatsapp:+14155238803"
UNKNOWN_NUMBER = "whatsapp:+14155239999"


def _sign(url: str, params: dict, token: str = AUTH_TOKEN) -> str:
    s = url
    for k, v in sorted(params.items()):
        s += k + v
    sig = hmac.new(
        key=token.encode(), msg=s.encode(), digestmod=hashlib.sha1
    ).digest()
    return base64.b64encode(sig).decode()


def _post_webhook(payload: dict) -> any:
    url = "http://testserver/api/v1/whatsapp/webhook"
    sig = _sign(url, payload, AUTH_TOKEN)
    return client.post(
        "/api/v1/whatsapp/webhook",
        data=payload,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Twilio-Signature": sig,
        },
    )


@pytest.fixture(autouse=True)
def setup_seeds(db_session: Session):
    seed_forms(
        db_session,
        filename_filter="form_pipeline_a_citizen_reporter_v2.json",
    )
    seed_spatial(db_session)


@pytest.fixture(autouse=True)
def patch_channels_env(monkeypatch):
    channels = (
        f"BI:fr:{BI_NUMBER},"
        f"TZ:sw:{TZ_NUMBER},"
        f"RW:rw:{RW_NUMBER}"
    )
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "ACtest")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", AUTH_TOKEN)
    monkeypatch.setenv("TWILIO_NUMBER", LEGACY_NUMBER)
    monkeypatch.setenv("TWILIO_CHANNELS", channels)


def test_resolve_channel_legacy_and_fail_closed(monkeypatch):
    cfg = get_whatsapp_config()
    bi = cfg.resolve_channel(BI_NUMBER)
    assert bi is not None
    assert bi.country == "Burundi"
    assert bi.basin_code == "KAGERA"
    assert bi.default_language == "fr"
    assert bi.auto_language is True

    # Normalized without whatsapp: prefix
    tz = cfg.resolve_channel("+14155238802")
    assert tz is not None
    assert tz.country == "Tanzania"

    # Legacy number still resolves
    legacy = cfg.resolve_channel(LEGACY_NUMBER)
    assert legacy is not None
    assert legacy.country == "Kenya"
    assert legacy.auto_language is False

    # Unknown number fails closed when TWILIO_CHANNELS is set
    assert cfg.resolve_channel(UNKNOWN_NUMBER) is None

    # Empty TWILIO_CHANNELS falls back to legacy
    monkeypatch.setenv("TWILIO_CHANNELS", "")
    cfg_empty = get_whatsapp_config()
    fb = cfg_empty.resolve_channel(UNKNOWN_NUMBER)
    assert fb is not None
    assert fb.phone_number == LEGACY_NUMBER


def test_unknown_channel_fails_closed_on_webhook(db_session: Session):
    with patch(
        "app.services.whatsapp_service._send_message",
        new_callable=AsyncMock,
    ) as mock_send:
        resp = _post_webhook(
            {
                "From": "whatsapp:+25770000099",
                "To": UNKNOWN_NUMBER,
                "Body": "Hi",
                "NumMedia": "0",
            }
        )
    assert resp.status_code == 200
    mock_send.assert_not_called()
    assert (
        db_session.query(WhatsAppSession)
        .filter(WhatsAppSession.phone_number == "+25770000099")
        .first()
        is None
    )


def test_multi_number_auto_language_and_session_isolation(
    db_session: Session,
):
    with (
        patch(
            "app.services.whatsapp_service.SessionLocal",
            return_value=db_session,
        ),
        patch(
            "app.services.whatsapp_service._send_message",
            new_callable=AsyncMock,
        ) as mock_send,
    ):
        # 1. Citizen contacts Burundi number -> auto DATA_TERMS (fr)
        r_bi = _post_webhook(
            {
                "From": "whatsapp:+25770000001",
                "To": BI_NUMBER,
                "Body": "Bonjour",
                "NumMedia": "0",
            }
        )
        assert r_bi.status_code == 200

        # 2. Same phone contacts Tanzania number -> separate session (sw)
        r_tz = _post_webhook(
            {
                "From": "whatsapp:+25770000001",
                "To": TZ_NUMBER,
                "Body": "Habari",
                "NumMedia": "0",
            }
        )
        assert r_tz.status_code == 200

    sessions = (
        db_session.query(WhatsAppSession)
        .filter(WhatsAppSession.phone_number == "+25770000001")
        .all()
    )
    assert len(sessions) == 2

    s_bi = next(s for s in sessions if s.channel_number == BI_NUMBER)
    assert s_bi.country == "Burundi"
    assert s_bi.language == "fr"
    assert s_bi.state == "DATA_TERMS"

    s_tz = next(s for s in sessions if s.channel_number == TZ_NUMBER)
    assert s_tz.country == "Tanzania"
    assert s_tz.language == "sw"
    assert s_tz.state == "DATA_TERMS"

    # Verify replies used the exact receiving channel number
    assert mock_send.call_count == 2
    assert mock_send.call_args_list[0].kwargs.get("from_number") == BI_NUMBER
    assert mock_send.call_args_list[1].kwargs.get("from_number") == TZ_NUMBER


def test_lang_keyword_manual_override(db_session: Session):
    with (
        patch(
            "app.services.whatsapp_service.SessionLocal",
            return_value=db_session,
        ),
        patch(
            "app.services.whatsapp_service._send_message",
            new_callable=AsyncMock,
        ) as mock_send,
    ):
        # Start on Burundi (auto fr -> DATA_TERMS)
        _post_webhook(
            {
                "From": "whatsapp:+25770000002",
                "To": BI_NUMBER,
                "Body": "Bonjour",
                "NumMedia": "0",
            }
        )
        # Type LANG -> switch to CONSENT menu
        _post_webhook(
            {
                "From": "whatsapp:+25770000002",
                "To": BI_NUMBER,
                "Body": "LANG",
                "NumMedia": "0",
            }
        )
        s = (
            db_session.query(WhatsAppSession)
            .filter(WhatsAppSession.phone_number == "+25770000002")
            .one()
        )
        assert s.state == "CONSENT"

        # Reply "1" -> English -> DATA_TERMS
        _post_webhook(
            {
                "From": "whatsapp:+25770000002",
                "To": BI_NUMBER,
                "Body": "1",
                "NumMedia": "0",
            }
        )
        db_session.expire_all()
        s = (
            db_session.query(WhatsAppSession)
            .filter(WhatsAppSession.phone_number == "+25770000002")
            .one()
        )
        assert s.language == "en"
        assert s.state == "DATA_TERMS"
        assert mock_send.call_count == 3


def test_malformed_twilio_channels_fails_closed(monkeypatch):
    monkeypatch.setenv("TWILIO_CHANNELS", "INVALID_ENTRY_WITHOUT_COLONS")
    monkeypatch.setenv("TWILIO_NUMBER", LEGACY_NUMBER)
    cfg = get_whatsapp_config()
    assert cfg.resolve_channel("whatsapp:+14155239999") is None


def test_terms_rejection_resets_session_for_kagera_channel(
    db_session: Session,
):
    with (
        patch(
            "app.services.whatsapp_service.SessionLocal",
            return_value=db_session,
        ),
        patch(
            "app.services.whatsapp_service._send_message",
            new_callable=AsyncMock,
        ) as mock_send,
    ):
        # Start on RW channel -> auto Kinyarwanda DATA_TERMS
        _post_webhook(
            {
                "From": "whatsapp:+250780000001",
                "To": RW_NUMBER,
                "Body": "Muraho",
                "NumMedia": "0",
            }
        )
        # Reject terms ("2")
        r_rej = _post_webhook(
            {
                "From": "whatsapp:+250780000001",
                "To": RW_NUMBER,
                "Body": "2",
                "NumMedia": "0",
            }
        )
        assert r_rej.status_code == 200
        assert mock_send.call_count == 2

    s = (
        db_session.query(WhatsAppSession)
        .filter(WhatsAppSession.phone_number == "+250780000001")
        .first()
    )
    assert s is None or s.state in {"INIT", "CONSENT", "TERMS_DECLINED"}
