import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.models.form import (
    Form,
    FormNames,
    FormType,
    Question,
    QuestionGroup,
    QuestionType,
)
from app.models.spatial import Basin, BoundaryLevel, SpatialBoundary
from app.models.whatsapp_session import WhatsAppSession
from app.services.spatial_service import (
    advance_through_single_children,
    fuzzy_search_leaf_boundaries,
    get_root_boundaries,
    resolve_location_input_mode,
)
from app.services.whatsapp_service import process_whatsapp_message


def _seed_kagera_hierarchy(db_session):
    basin = Basin(
        code="KAGERA",
        name="Kagera River",
        geom="SRID=4326;MULTIPOLYGON(((29 -2, 30 -2, 30 -1, 29 -1, 29 -2)))",
    )
    db_session.add(basin)
    db_session.flush()

    tz_root = SpatialBoundary(
        id=str(uuid.uuid4()),
        name="Tanzania",
        level=BoundaryLevel.REGION,
        basin_id=basin.id,
        country="Tanzania",
    )
    kagera = SpatialBoundary(
        id=str(uuid.uuid4()),
        name="Kagera",
        level=BoundaryLevel.DISTRICT,
        parent_id=tz_root.id,
        basin_id=basin.id,
        country="Tanzania",
    )
    ngara = SpatialBoundary(
        id=str(uuid.uuid4()),
        name="Ngara",
        level=BoundaryLevel.SUB_COUNTY,
        parent_id=kagera.id,
        basin_id=basin.id,
        country="Tanzania",
    )
    db_session.add_all([tz_root, kagera, ngara])
    db_session.flush()

    wards = []
    ward_names = [
        "Murusagamba",
        "Muganza",
        "Mabawe",
        "Mbuba",
        "Murukulazo",
        "Ntobeye",
        "Nyamiyaga",
        "Rulenge",
        "Rusumo",
        "Keza",
        "Kibimba",
        "Gìhárò",
    ]
    for wname in ward_names:
        w = SpatialBoundary(
            id=str(uuid.uuid4()),
            name=wname,
            level=BoundaryLevel.WARD,
            parent_id=ngara.id,
            basin_id=basin.id,
            country="Tanzania",
        )
        wards.append(w)
    db_session.add_all(wards)
    db_session.commit()
    return basin, tz_root, kagera, ngara, wards


def test_resolve_location_input_mode():
    # Level < 3 always uses LIST even when > 10 (e.g. Burundi 13 counties)
    assert resolve_location_input_mode(1, 13, threshold=10) == "LIST"
    assert resolve_location_input_mode(2, 13, threshold=10) == "LIST"
    # Level >= 3 with <= threshold uses LIST
    assert resolve_location_input_mode(3, 10, threshold=10) == "LIST"
    # Level >= 3 with > threshold uses FUZZY
    assert resolve_location_input_mode(3, 11, threshold=10) == "FUZZY"


def test_get_root_boundaries_unwraps_single_root_and_filters_country(
    db_session,
):
    _seed_kagera_hierarchy(db_session)
    roots = get_root_boundaries(db_session, country="TZ")
    assert [r.name for r in roots] == ["Kagera"]


def test_advance_through_single_children_auto_skips_ngara(db_session):
    _, _, kagera, ngara, wards = _seed_kagera_hierarchy(db_session)
    target, skipped_chain, children = advance_through_single_children(
        db_session, kagera
    )
    assert target.id == ngara.id
    assert [b.name for b in skipped_chain] == ["Kagera", "Ngara"]
    assert len(children) == len(wards)


def test_fuzzy_search_leaf_boundaries_accent_insensitive_and_limit(
    db_session,
):
    _, _, kagera, _, _ = _seed_kagera_hierarchy(db_session)
    # Accent-insensitive match
    hits = fuzzy_search_leaf_boundaries(db_session, kagera.id, "giharo")
    assert len(hits) == 1
    assert hits[0].name == "Gìhárò"

    # Top-5 limit + long query safety
    hits_m = fuzzy_search_leaf_boundaries(db_session, kagera.id, "m")
    assert len(hits_m) <= 5
    long_q = "m" * 150
    hits_long = fuzzy_search_leaf_boundaries(db_session, kagera.id, long_q)
    assert hits_long == []


@pytest.mark.asyncio
async def test_whatsapp_fuzzy_location_flow_and_retype(
    db_session, monkeypatch
):
    monkeypatch.setenv("TWILIO_CHANNELS", "TZ:sw:+14155238802")
    _, _, kagera, ngara, _ = _seed_kagera_hierarchy(db_session)
    kagera_id = str(kagera.id)
    ngara_id = str(ngara.id)

    form = Form(
        name=FormNames.POLLUTION_REPORTING,
        type=FormType.CITIZEN_REPORTER.value,
        languages=["en", "sw", "fr", "rw"],
    )
    db_session.add(form)
    db_session.flush()
    grp = QuestionGroup(form_id=form.id, name="Details", order=1)
    db_session.add(grp)
    db_session.flush()
    loc_q = Question(
        form_id=form.id,
        question_group_id=grp.id,
        name="location_id",
        label="Location",
        type=QuestionType.cascade,
        required=True,
        order=1,
    )
    db_session.add(loc_q)
    db_session.flush()

    session = WhatsAppSession(
        phone_number="+255712000111",
        channel_number="whatsapp:+14155238802",
        country="Tanzania",
        language="sw",
        state="DYNAMIC_QUESTION",
        current_question_id=loc_q.id,
        answers={},
    )
    db_session.add(session)
    db_session.commit()

    sent = []

    async def fake_send(to, body, from_number=None):
        sent.append(body)

    def _msg(body: str) -> dict:
        return {
            "From": "whatsapp:+255712000111",
            "To": "whatsapp:+14155238802",
            "Body": body,
            "NumMedia": "0",
        }

    with (
        patch(
            "app.services.whatsapp_service.SessionLocal",
            return_value=db_session,
        ),
        patch(
            "app.services.whatsapp_service._send_message",
            new=AsyncMock(side_effect=fake_send),
        ),
    ):
        # Step 1: pick 1 (Kagera) -> auto-skips Ngara -> enters FUZZY mode
        await process_whatsapp_message(_msg("1"))
        db_session.expire_all()
        s = (
            db_session.query(WhatsAppSession)
            .filter_by(phone_number="+255712000111")
            .first()
        )
        assert s.location == f"{kagera_id}|{ngara_id}"
        assert "_loc_search" in (s.answers or {})
        assert "Ngara" in sent[-1]

        # Step 2: type "muru" -> shows Top matches + "0:" re-type
        await process_whatsapp_message(_msg("muru"))
        assert "Murusagamba" in sent[-1]
        assert "0:" in sent[-1]

        # Step 3: type "0" -> re-prompts fuzzy search
        await process_whatsapp_message(_msg("0"))
        assert "Ngara" in sent[-1]

        # Step 4: type "giharo" -> pick "1" -> completes location
        await process_whatsapp_message(_msg("giharo"))
        await process_whatsapp_message(_msg("1"))
        db_session.expire_all()
        s2 = (
            db_session.query(WhatsAppSession)
            .filter_by(phone_number="+255712000111")
            .first()
        )
        assert s2.state == "CONFIRMATION"
        assert "_loc_search" not in (s2.answers or {})


def test_advance_through_single_children_cycle_guard(db_session):
    basin = Basin(
        code="KAGERA_CYCLE",
        name="Kagera Cycle",
        geom="SRID=4326;MULTIPOLYGON(((29 -2, 30 -2, 30 -1, 29 -1, 29 -2)))",
    )
    db_session.add(basin)
    db_session.flush()

    a = SpatialBoundary(
        id=str(uuid.uuid4()),
        name="NodeA",
        level=BoundaryLevel.DISTRICT,
        basin_id=basin.id,
        country="Tanzania",
    )
    b = SpatialBoundary(
        id=str(uuid.uuid4()),
        name="NodeB",
        level=BoundaryLevel.SUB_COUNTY,
        parent_id=a.id,
        basin_id=basin.id,
        country="Tanzania",
    )
    db_session.add_all([a, b])
    db_session.flush()
    a.parent_id = b.id
    db_session.commit()

    target, chain, children = advance_through_single_children(db_session, a)
    assert target.id in {a.id, b.id}
    assert len(chain) <= 2
    assert len(children) == 1


@pytest.mark.asyncio
async def test_whatsapp_fuzzy_no_match_and_invalid_disambiguation(
    db_session, monkeypatch
):
    monkeypatch.setenv("TWILIO_CHANNELS", "TZ:sw:+14155238802")
    _, _, kagera, ngara, _ = _seed_kagera_hierarchy(db_session)

    form = Form(
        name=FormNames.POLLUTION_REPORTING,
        type=FormType.CITIZEN_REPORTER.value,
        languages=["en", "sw", "fr", "rw"],
    )
    db_session.add(form)
    db_session.flush()
    grp = QuestionGroup(form_id=form.id, name="Details", order=1)
    db_session.add(grp)
    db_session.flush()
    loc_q = Question(
        form_id=form.id,
        question_group_id=grp.id,
        name="location_id",
        label="Location",
        type=QuestionType.cascade,
        required=True,
        order=1,
    )
    db_session.add(loc_q)
    db_session.flush()

    session = WhatsAppSession(
        phone_number="+255712000222",
        channel_number="whatsapp:+14155238802",
        country="Tanzania",
        language="sw",
        state="DYNAMIC_QUESTION",
        current_question_id=loc_q.id,
        answers={},
    )
    db_session.add(session)
    db_session.commit()

    sent = []

    async def fake_send(to, body, from_number=None):
        sent.append(body)

    def _msg(body: str) -> dict:
        return {
            "From": "whatsapp:+255712000222",
            "To": "whatsapp:+14155238802",
            "Body": body,
            "NumMedia": "0",
        }

    with (
        patch(
            "app.services.whatsapp_service.SessionLocal",
            return_value=db_session,
        ),
        patch(
            "app.services.whatsapp_service._send_message",
            new=AsyncMock(side_effect=fake_send),
        ),
    ):
        # Enter FUZZY mode
        await process_whatsapp_message(_msg("1"))

        # No match -> stays in _loc_search with no-match prompt
        await process_whatsapp_message(_msg("zzzzz"))
        db_session.expire_all()
        s = (
            db_session.query(WhatsAppSession)
            .filter_by(phone_number="+255712000222")
            .one()
        )
        assert "_loc_search" in (s.answers or {})
        assert s.state == "DYNAMIC_QUESTION"
        assert "Ngara" in sent[-1] or "Hakuna" in sent[-1]

        # Multiple matches -> invalid choice "99" re-prompts list
        await process_whatsapp_message(_msg("muru"))
        await process_whatsapp_message(_msg("99"))
        db_session.expire_all()
        s2 = (
            db_session.query(WhatsAppSession)
            .filter_by(phone_number="+255712000222")
            .one()
        )
        assert s2.state == "DYNAMIC_QUESTION"
        assert "Murusagamba" in sent[-1]
