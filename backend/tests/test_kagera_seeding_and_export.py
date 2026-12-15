import uuid

import openpyxl

from app.models.form import Form, FormType
from app.seeds.form_seeder_helper import seed_forms
from app.seeds.spatial_seeder_helper import seed_spatial
from app.services.form_export import FormExportService


def test_seed_kagera_master_form_and_export_three_countries(db_session):
    seed_spatial(db_session)
    seed_forms(
        db_session,
        filename_filter="form_pipeline_b_kagera_wetland_v1.json",
    )
    master = (
        db_session.query(Form)
        .filter(
            Form.uuid == uuid.UUID("a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d")
        )
        .first()
    )
    assert master is not None
    assert master.name == "Kagera Wetland Monitoring"
    assert master.type == FormType.CITIZEN_SCIENTIST.value
    assert set(master.languages) == {"en", "sw", "fr", "rw"}

    for country, lang, expected_sites in [
        ("Burundi", "fr", {"NBD-KAG-001", "NBD-KAG-002"}),
        (
            "Rwanda",
            "rw",
            {"NBD-KAG-003", "NBD-KAG-004", "NBD-KAG-005", "NBD-KAG-006"},
        ),
        ("Tanzania", "sw", {"NBD-KAG-007", "NBD-KAG-008"}),
    ]:
        xlsx_stream = FormExportService.generate_xlsform(
            db_session,
            master.id,
            False,
            country=country,
            default_lang=lang,
        )
        wb = openpyxl.load_workbook(xlsx_stream)
        choices_ws = wb["choices"]
        site_vals = {
            row[1]
            for row in choices_ws.iter_rows(min_row=2, values_only=True)
            if row and row[1] and str(row[1]).startswith("NBD-KAG-")
        }
        assert site_vals == expected_sites


def test_seed_pollution_form_has_fr_and_rw_translations(db_session):
    seed_forms(
        db_session,
        filename_filter="form_pipeline_a_citizen_reporter_v2.json",
    )
    form = (
        db_session.query(Form)
        .filter(Form.type == FormType.CITIZEN_REPORTER.value)
        .first()
    )
    assert form is not None
    assert "fr" in (form.languages or [])
    assert "rw" in (form.languages or [])
