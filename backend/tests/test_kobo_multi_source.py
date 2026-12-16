import io
import csv
import uuid
import jwt
from unittest.mock import patch
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session
from geoalchemy2.shape import from_shape
from shapely.geometry import MultiPolygon, Point, Polygon

from app.main import app
from app.config.auth import JWT_ALGORITHM, JWT_SECRET
from app.models.dead_letter import DeadLetter
from app.models.form import (
    Form,
    FormKoboSource,
    FormType,
    Option,
    Question,
    QuestionGroup,
    QuestionType,
)
from app.models.spatial import (
    Basin,
    Site,
    SpatialBoundary,
    WaterbodyType,
    Wetland,
)
from app.models.submission import Answer, Datapoint
from app.models.sync_watermark import SyncWatermark
from app.models.user import User
from app.services.kobo import sync_kobo_submissions

client = TestClient(app)


def _token(email: str) -> str:
    return jwt.encode({"email": email}, JWT_SECRET, algorithm=JWT_ALGORITHM)


def _poly(lon: float, lat: float) -> MultiPolygon:
    return MultiPolygon(
        [
            Polygon(
                [
                    (lon, lat),
                    (lon + 0.5, lat),
                    (lon + 0.5, lat + 0.5),
                    (lon, lat + 0.5),
                    (lon, lat),
                ]
            )
        ]
    )


def test_kobo_sources_crud_and_permissions(db_session: Session):
    admin = User(email="admin_ks@nbd.org", role="Admin", is_active=True)
    reviewer = User(email="rev_ks@nbd.org", role="Reviewer", is_active=True)
    db_session.add_all([admin, reviewer])

    form = Form(
        name="Kagera Master Form CRUD",
        type=FormType.CITIZEN_SCIENTIST.value,
    )
    db_session.add(form)
    db_session.flush()

    admin_hdrs = {"Authorization": f"Bearer {_token(admin.email)}"}
    rev_hdrs = {"Authorization": f"Bearer {_token(reviewer.email)}"}

    # Non-admin denied
    r_denied = client.post(
        f"/api/v1/forms/{form.id}/kobo-sources",
        json={"kobo_asset_id": "uid-bi-1", "country": "BI"},
        headers=rev_hdrs,
    )
    assert r_denied.status_code == 403

    # Create
    r_create = client.post(
        f"/api/v1/forms/{form.id}/kobo-sources",
        json={
            "kobo_asset_id": "uid-bi-1",
            "country": "BI",
            "label": "Burundi FR",
            "field_map": {"ph_eau": "ph"},
        },
        headers=admin_hdrs,
    )
    assert r_create.status_code == 201
    created = r_create.json()
    assert created["country"] == "Burundi"
    assert created["field_map"] == {"ph_eau": "ph"}
    src_id = created["id"]

    # Duplicate kobo_asset_id rejected
    r_dup = client.post(
        f"/api/v1/forms/{form.id}/kobo-sources",
        json={"kobo_asset_id": "uid-bi-1", "country": "Burundi"},
        headers=admin_hdrs,
    )
    assert r_dup.status_code == 400

    # List
    r_list = client.get(
        f"/api/v1/forms/{form.id}/kobo-sources", headers=admin_hdrs
    )
    assert r_list.status_code == 200
    assert len(r_list.json()) == 1

    # Update
    r_patch = client.patch(
        f"/api/v1/forms/{form.id}/kobo-sources/{src_id}",
        json={"is_active": False, "label": "Burundi Updated"},
        headers=admin_hdrs,
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["is_active"] is False
    assert r_patch.json()["label"] == "Burundi Updated"

    # Delete
    r_del = client.delete(
        f"/api/v1/forms/{form.id}/kobo-sources/{src_id}",
        headers=admin_hdrs,
    )
    assert r_del.status_code == 204


def test_sync_kobo_multi_source_field_map_and_dlq(
    db_session: Session, monkeypatch
):
    monkeypatch.setenv("KOBO_FORM_NAME_PREFIX", "[STAGING] ")

    mara = Basin(
        code="MARA",
        name="Mara Basin",
        geom=from_shape(_poly(34.0, -2.0), srid=4326),
    )
    kagera = Basin(
        code="KAGERA",
        name="Kagera River",
        geom=from_shape(_poly(29.5, -3.0), srid=4326),
    )
    db_session.add_all([mara, kagera])
    db_session.flush()

    river = Wetland(
        code="AKANYARU",
        basin_id=kagera.id,
        name="Akanyaru",
        waterbody_type=WaterbodyType.RIVER.value,
        geom=from_shape(_poly(29.8, -2.6), srid=4326),
    )
    db_session.add(river)
    db_session.flush()

    site_bi = Site(
        code="NBD-KAG-001",
        wetland_id=river.id,
        name="Site 2 Bu",
        country="Burundi",
        geom=from_shape(Point(30.1, -2.5), srid=4326),
    )
    db_session.add(site_bi)
    db_session.flush()

    form = Form(
        name="Kagera Wetland Monitoring",
        type=FormType.CITIZEN_SCIENTIST.value,
    )
    db_session.add(form)
    db_session.flush()

    grp = QuestionGroup(form_id=form.id, name="Water Quality", order=1)
    db_session.add(grp)
    db_session.flush()

    q_site = Question(
        form_id=form.id,
        question_group_id=grp.id,
        name="site_id",
        label="Select Site",
        type=QuestionType.option,
        order=1,
    )
    q_ph = Question(
        form_id=form.id,
        question_group_id=grp.id,
        name="ph",
        label="pH Level",
        type=QuestionType.number,
        order=2,
    )
    db_session.add_all([q_site, q_ph])
    db_session.flush()

    src_bi = FormKoboSource(
        form_id=form.id,
        kobo_asset_id="kobo-bi-uid",
        country="Burundi",
        basin_id=kagera.id,
        field_map={"ph_eau": "ph"},
        is_active=True,
    )
    db_session.add(src_bi)
    db_session.flush()

    valid_uuid = str(uuid.uuid4())
    invalid_uuid = str(uuid.uuid4())

    with patch("app.services.kobo.KoboService") as MockKobo:
        inst = MockKobo.return_value
        inst.get_forms.return_value = [
            # Notice: name does NOT start with "[STAGING] "
            {"uid": "kobo-bi-uid", "name": "Suivi Kagera - Burundi"}
        ]
        inst.get_submissions.return_value = [
            {
                "_uuid": valid_uuid,
                "_id": 1001,
                "_submission_time": "2026-12-15T10:00:00Z",
                "site_id": "NBD-KAG-001",
                "ph_eau": "7.2",
            },
            {
                "_uuid": invalid_uuid,
                "_id": 1002,
                "_submission_time": "2026-12-15T10:05:00Z",
                "site_id": "UNKNOWN-SITE",
                "ph_eau": "7.0",
            },
        ]

        res = sync_kobo_submissions(db_session)

    assert res["processed_forms"] == 1
    assert res["ingested_records"] == 1

    dp = db_session.query(Datapoint).filter(Datapoint.uuid == valid_uuid).one()
    assert dp.form_id == form.id
    assert dp.site_id == site_bi.id

    ph_ans = (
        db_session.query(Answer)
        .filter(Answer.datapoint_id == dp.id, Answer.question_id == q_ph.id)
        .one()
    )
    assert ph_ans.value == 7.2

    # Missing site_id on CITIZEN_SCIENTIST must go to DLQ, NOT Mara
    bad_dp = (
        db_session.query(Datapoint)
        .filter(Datapoint.uuid == invalid_uuid)
        .first()
    )
    assert bad_dp is None
    dlq = db_session.query(DeadLetter).all()
    assert any(d.raw_payload.get("_uuid") == invalid_uuid for d in dlq)

    wm = (
        db_session.query(SyncWatermark)
        .filter(SyncWatermark.form_id == "kobo-bi-uid")
        .one()
    )
    assert wm is not None


def test_export_xlsform_and_cascade_csv_country_filter(db_session: Session):
    admin = User(email="admin_exp@nbd.org", role="Admin", is_active=True)
    db_session.add(admin)

    kagera = Basin(
        code="KAGERA",
        name="Kagera River",
        geom=from_shape(_poly(29.5, -3.0), srid=4326),
    )
    mara = Basin(
        code="MARA",
        name="Mara Basin",
        geom=from_shape(_poly(34.0, -2.0), srid=4326),
    )
    db_session.add_all([kagera, mara])
    db_session.flush()

    river = Wetland(
        code="AKANYARU",
        basin_id=kagera.id,
        name="Akanyaru",
        waterbody_type=WaterbodyType.RIVER.value,
        geom=from_shape(_poly(29.8, -2.6), srid=4326),
    )
    db_session.add(river)
    db_session.flush()

    s_bi = Site(
        code="NBD-KAG-001",
        wetland_id=river.id,
        name="Site 2 Bu",
        country="Burundi",
        geom=from_shape(Point(30.1, -2.5), srid=4326),
    )
    s_rw = Site(
        code="NBD-KAG-003",
        wetland_id=river.id,
        name="Site 1 Rw",
        country="Rwanda",
        geom=from_shape(Point(30.2, -2.2), srid=4326),
    )
    db_session.add_all([s_bi, s_rw])

    sb_bi = SpatialBoundary(
        name="Bujumbura Rural",
        level=2,
        basin_id=kagera.id,
        country="Burundi",
    )
    sb_rw = SpatialBoundary(
        name="Amajyaruguru",
        level=2,
        basin_id=kagera.id,
        country="Rwanda",
    )
    db_session.add_all([sb_bi, sb_rw])

    form = Form(
        name="Kagera Export Test",
        type=FormType.CITIZEN_SCIENTIST.value,
        languages=["en", "fr", "rw"],
    )
    db_session.add(form)
    db_session.flush()

    grp = QuestionGroup(form_id=form.id, name="Site Details", order=1)
    db_session.add(grp)
    db_session.flush()

    q_site = Question(
        form_id=form.id,
        question_group_id=grp.id,
        name="site_id",
        label="Select Site",
        type=QuestionType.option,
        order=1,
    )
    q_ph = Question(
        form_id=form.id,
        question_group_id=grp.id,
        name="ph",
        label="pH Level",
        type=QuestionType.number,
        rule={"min": 0, "max": 14},
        order=2,
    )
    db_session.add_all([q_site, q_ph])
    db_session.flush()

    db_session.add_all(
        [
            Option(
                question_id=q_site.id,
                label="Site 2 Bu",
                value="nbd-kag-001",
                order=1,
            ),
            Option(
                question_id=q_site.id,
                label="Site 1 Rw",
                value="nbd-kag-003",
                order=2,
            ),
        ]
    )
    db_session.flush()

    hdrs = {"Authorization": f"Bearer {_token(admin.email)}"}

    # XLSForm filtered to Burundi + default_lang=fr
    r_xls = client.get(
        f"/api/v1/forms/{form.id}/export/xlsform"
        "?country=BI&basin=KAGERA&default_lang=fr",
        headers=hdrs,
    )
    assert r_xls.status_code == 200
    wb = load_workbook(io.BytesIO(r_xls.content))
    settings_rows = list(wb["settings"].iter_rows(values_only=True))
    assert settings_rows[1][3] == "French (fr)"

    survey_headers = list(wb["survey"].iter_rows(values_only=True))[0]
    assert "label::Kinyarwanda (rw)" in survey_headers
    assert "constraint_message::Kinyarwanda (rw)" in survey_headers

    choice_rows = list(wb["choices"].iter_rows(values_only=True))[1:]
    site_choices = [r[1] for r in choice_rows if r[0] == "option_site_id"]
    assert site_choices == ["nbd-kag-001"]

    # Cascade CSV filtered to Burundi + KAGERA
    r_csv = client.get(
        "/api/v1/reference/spatial-cascade/csv?country=BI&basin=KAGERA",
        headers=hdrs,
    )
    assert r_csv.status_code == 200
    rows = list(csv.reader(io.StringIO(r_csv.text)))
    labels = [r[2] for r in rows[1:]]
    assert "Kagera River" in labels
    assert "Mara Basin" not in labels
    assert "Bujumbura Rural" in labels
    assert "Amajyaruguru" not in labels
    assert "Site 2 Bu" in labels
    assert "Site 1 Rw" not in labels


def test_inactive_kobo_source_skips_ingestion(db_session: Session):
    basin = Basin(
        code="KAGERA",
        name="Kagera River",
        geom=from_shape(_poly(29.5, -3.0), srid=4326),
    )
    db_session.add(basin)
    form = Form(
        name="Kagera Wetland Monitoring",
        type=FormType.CITIZEN_SCIENTIST.value,
    )
    db_session.add(form)
    db_session.flush()

    inactive_src = FormKoboSource(
        form_id=form.id,
        kobo_asset_id="kobo-disabled-uid",
        country="Burundi",
        is_active=False,
    )
    db_session.add(inactive_src)
    db_session.flush()

    with patch("app.services.kobo.KoboService") as MockKobo:
        inst = MockKobo.return_value
        inst.get_forms.return_value = [
            {
                "uid": "kobo-disabled-uid",
                "name": "Kagera Wetland Monitoring",
            }
        ]
        res = sync_kobo_submissions(db_session)

    assert res["processed_forms"] == 0
    assert res["ingested_records"] == 0


def test_kobo_multi_source_partial_failure_isolates_countries(
    db_session: Session,
):
    basin = Basin(
        code="KAGERA",
        name="Kagera River",
        geom=from_shape(_poly(29.5, -3.0), srid=4326),
    )
    db_session.add(basin)
    form = Form(
        name="Kagera Wetland Monitoring",
        type=FormType.CITIZEN_SCIENTIST.value,
    )
    db_session.add(form)
    db_session.flush()

    grp = QuestionGroup(form_id=form.id, name="Water", order=1)
    db_session.add(grp)
    db_session.flush()
    q_site = Question(
        form_id=form.id,
        question_group_id=grp.id,
        name="site_id",
        label="Site",
        type=QuestionType.option,
        order=1,
    )
    q = Question(
        form_id=form.id,
        question_group_id=grp.id,
        name="ph",
        label="pH",
        type=QuestionType.number,
        order=2,
    )
    db_session.add_all([q_site, q])

    river = Wetland(
        code="KAGERA-RIVER-TEST",
        basin_id=basin.id,
        name="Kagera Test River",
        waterbody_type=WaterbodyType.RIVER.value,
        geom=from_shape(_poly(29.8, -2.6), srid=4326),
    )
    db_session.add(river)
    db_session.flush()

    rw_site = Site(
        code="NBD-KAG-RW1",
        name="Site 1 Rw",
        country="Rwanda",
        wetland_id=river.id,
        geom=from_shape(Point(30.1, -1.9), srid=4326),
    )
    db_session.add(rw_site)

    sources = [
        FormKoboSource(
            form_id=form.id,
            kobo_asset_id="kobo-bi-fail",
            country="Burundi",
            basin_id=basin.id,
            is_active=True,
        ),
        FormKoboSource(
            form_id=form.id,
            kobo_asset_id="kobo-rw-ok",
            country="Rwanda",
            basin_id=basin.id,
            is_active=True,
        ),
    ]
    db_session.add_all(sources)
    db_session.flush()

    def _fake_submissions(uid, **kwargs):
        if uid == "kobo-bi-fail":
            raise RuntimeError("Upstream Kobo 500")
        return [
            {
                "_uuid": str(uuid.uuid4()),
                "_id": 9001,
                "_submission_time": "2026-12-15T10:00:00Z",
                "site_id": "NBD-KAG-RW1",
                "ph": 7.1,
            }
        ]

    with patch("app.services.kobo.KoboService") as MockKobo:
        inst = MockKobo.return_value
        inst.get_forms.return_value = [
            {"uid": "kobo-bi-fail", "name": "Kagera BI"},
            {"uid": "kobo-rw-ok", "name": "Kagera RW"},
        ]
        inst.get_submissions.side_effect = _fake_submissions
        res = sync_kobo_submissions(db_session)

    assert res["ingested_records"] == 1
    assert len(res["errors"]) >= 1
    dp = (
        db_session.query(Datapoint)
        .filter(Datapoint.site_id == rw_site.id)
        .first()
    )
    assert dp is not None
    assert dp.site_id == rw_site.id


def test_submissions_filter_by_basin_id_and_reported_country(
    db_session: Session,
):
    admin = User(email="sub_filter@nbd.org", role="Admin", is_active=True)
    db_session.add(admin)
    kagera = Basin(
        code="KAGERA",
        name="Kagera River",
        geom=from_shape(_poly(29.5, -3.0), srid=4326),
    )
    mara = Basin(
        code="MARA",
        name="Mara Basin",
        geom=from_shape(_poly(34.5, -1.5), srid=4326),
    )
    db_session.add_all([kagera, mara])
    db_session.flush()

    kagera_river = Wetland(
        code="KAGERA-FILTER-RIVER",
        basin_id=kagera.id,
        name="Kagera Filter River",
        waterbody_type=WaterbodyType.RIVER.value,
        geom=from_shape(_poly(29.8, -2.6), srid=4326),
    )
    mara_wetland = Wetland(
        code="MARA-FILTER-WETLAND",
        basin_id=mara.id,
        name="Mara Filter Wetland",
        waterbody_type=WaterbodyType.WETLAND.value,
        geom=from_shape(_poly(34.5, -1.5), srid=4326),
    )
    db_session.add_all([kagera_river, mara_wetland])
    db_session.flush()

    site_bi = Site(
        code="NBD-KAG-BI1",
        name="Site BI",
        country="Burundi",
        wetland_id=kagera_river.id,
        geom=from_shape(Point(29.8, -3.2), srid=4326),
    )
    site_rw = Site(
        code="NBD-KAG-RW2",
        name="Site RW",
        country="Rwanda",
        wetland_id=kagera_river.id,
        geom=from_shape(Point(30.2, -1.9), srid=4326),
    )
    site_mara = Site(
        code="NBD-MARA-TZ1",
        name="Site Mara",
        country="Tanzania",
        wetland_id=mara_wetland.id,
        geom=from_shape(Point(34.6, -1.6), srid=4326),
    )
    db_session.add_all([site_bi, site_rw, site_mara])

    form = Form(
        name="Filter Test Form",
        type=FormType.CITIZEN_REPORTER.value,
    )
    db_session.add(form)
    db_session.flush()

    dp_bi = Datapoint(
        form_id=form.id,
        site_id=site_bi.id,
        status="APPROVED",
    )
    dp_rw = Datapoint(
        form_id=form.id,
        site_id=site_rw.id,
        status="APPROVED",
    )
    dp_mara = Datapoint(
        form_id=form.id,
        site_id=site_mara.id,
        status="APPROVED",
    )
    dp_basin_kagera = Datapoint(
        form_id=form.id,
        basin_id=kagera.id,
        status="APPROVED",
    )
    db_session.add_all([dp_bi, dp_rw, dp_mara, dp_basin_kagera])
    db_session.commit()

    hdrs = {"Authorization": f"Bearer {_token(admin.email)}"}
    r_all = client.get("/api/v1/submissions", headers=hdrs)
    assert r_all.status_code == 200
    by_id = {item["id"]: item for item in r_all.json()}
    assert by_id[dp_bi.id]["reported_country"] == "Burundi"
    assert by_id[dp_rw.id]["reported_country"] == "Rwanda"
    assert by_id[dp_mara.id]["reported_country"] == "Tanzania"

    r_kagera = client.get(
        f"/api/v1/submissions?basin_id={kagera.id}",
        headers=hdrs,
    )
    assert r_kagera.status_code == 200
    kagera_ids = [item["id"] for item in r_kagera.json()]
    assert dp_basin_kagera.id in kagera_ids
    assert dp_bi.id in kagera_ids
    assert dp_rw.id in kagera_ids
    assert dp_mara.id not in kagera_ids

    r_admin_kagera = client.get(
        f"/api/v1/admin/submissions?basin_id={kagera.id}",
        headers=hdrs,
    )
    assert r_admin_kagera.status_code == 200
    admin_kagera_ids = [item["id"] for item in r_admin_kagera.json()]
    assert dp_basin_kagera.id in admin_kagera_ids
    assert dp_bi.id in admin_kagera_ids
    assert dp_rw.id in admin_kagera_ids
    assert dp_mara.id not in admin_kagera_ids
