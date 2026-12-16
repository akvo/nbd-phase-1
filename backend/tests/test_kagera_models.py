import uuid
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from geoalchemy2.shape import from_shape
from shapely.geometry import LineString, MultiPolygon, Point, Polygon

from app.models.form import Form, FormKoboSource, FormType
from app.models.spatial import (
    Basin,
    Site,
    SpatialBoundary,
    WaterbodyType,
    Wetland,
)
from app.models.whatsapp_session import WhatsAppSession
from app.schemas import spatial as spatial_schemas


def test_wetland_waterbody_type_and_geometry_variants(db_session: Session):
    basin = Basin(
        code="KAGERA-TEST",
        name="Kagera River",
        geom=from_shape(
            MultiPolygon(
                [
                    Polygon(
                        [
                            (29.5, -3.0),
                            (30.5, -3.0),
                            (30.5, -2.0),
                            (29.5, -2.0),
                            (29.5, -3.0),
                        ]
                    )
                ]
            ),
            srid=4326,
        ),
    )
    db_session.add(basin)
    db_session.flush()

    river = Wetland(
        code="RUVUBU-TEST",
        basin_id=basin.id,
        name="Ruvubu",
        waterbody_type=WaterbodyType.RIVER.value,
        geom=from_shape(
            LineString([(29.6, -2.9), (30.1, -2.5)]),
            srid=4326,
        ),
    )
    db_session.add(river)
    db_session.flush()

    assert river.waterbody_type == WaterbodyType.RIVER.value
    schema_obj = spatial_schemas.Wetland.model_validate(river)
    assert schema_obj.waterbody_type == WaterbodyType.RIVER
    assert schema_obj.geom["type"] == "LineString"


def test_site_and_spatial_boundary_country_and_basin_code(db_session: Session):
    basin = Basin(
        code="KAGERA-TEST-2",
        name="Kagera River",
        geom=from_shape(
            MultiPolygon(
                [
                    Polygon(
                        [
                            (29.5, -3.0),
                            (30.5, -3.0),
                            (30.5, -2.0),
                            (29.5, -2.0),
                            (29.5, -3.0),
                        ]
                    )
                ]
            ),
            srid=4326,
        ),
    )
    db_session.add(basin)
    db_session.flush()

    wetland = Wetland(
        code="AKANYARU-TEST",
        basin_id=basin.id,
        name="Akanyaru",
        waterbody_type="RIVER",
        geom=from_shape(
            MultiPolygon(
                [
                    Polygon(
                        [
                            (29.8, -2.6),
                            (30.1, -2.6),
                            (30.1, -2.4),
                            (29.8, -2.4),
                            (29.8, -2.6),
                        ]
                    )
                ]
            ),
            srid=4326,
        ),
    )
    db_session.add(wetland)
    db_session.flush()

    site = Site(
        code="NBD-KAG-001",
        wetland_id=wetland.id,
        name="Site 2 Bu",
        country="Burundi",
        geom=from_shape(Point(30.100856, -2.538329), srid=4326),
    )
    db_session.add(site)
    db_session.flush()

    site_schema = spatial_schemas.Site.model_validate(site)
    assert site_schema.country == "Burundi"
    assert site_schema.basin_code == "KAGERA-TEST-2"

    sb = SpatialBoundary(
        name="Bujumbura Rural",
        level=2,
        basin_id=basin.id,
        country="Burundi",
    )
    db_session.add(sb)
    db_session.flush()

    sb_schema = spatial_schemas.SpatialBoundary.model_validate(sb)
    assert sb_schema.country == "Burundi"


def test_form_kobo_sources_relationship(db_session: Session):
    basin = Basin(
        code="KAGERA-TEST-3",
        name="Kagera River",
        geom=from_shape(
            MultiPolygon(
                [
                    Polygon(
                        [
                            (29.5, -3.0),
                            (30.5, -3.0),
                            (30.5, -2.0),
                            (29.5, -2.0),
                            (29.5, -3.0),
                        ]
                    )
                ]
            ),
            srid=4326,
        ),
    )
    db_session.add(basin)
    db_session.flush()

    form = Form(
        name="Kagera Wetland Monitoring Test",
        type=FormType.CITIZEN_SCIENTIST.value,
    )
    db_session.add(form)
    db_session.flush()

    src_bi = FormKoboSource(
        form_id=form.id,
        kobo_asset_id=f"asset-bi-{uuid.uuid4()}",
        country="Burundi",
        basin_id=basin.id,
        label="Kagera Burundi (FR)",
        field_map={"ph_eau": "ph"},
        is_active=True,
    )
    src_tz = FormKoboSource(
        form_id=form.id,
        kobo_asset_id=f"asset-tz-{uuid.uuid4()}",
        country="Tanzania",
        basin_id=basin.id,
        label="Kagera Tanzania (SW)",
        is_active=True,
    )
    db_session.add_all([src_bi, src_tz])
    db_session.flush()
    db_session.refresh(form)

    assert len(form.kobo_sources) == 2
    assert src_bi.field_map == {"ph_eau": "ph"}


def test_whatsapp_session_channel_and_unique_constraint(db_session: Session):
    s1 = WhatsAppSession(
        phone_number="+25770000001",
        channel_number="whatsapp:+14155238801",
        country="Burundi",
        state="DATA_TERMS",
        language="fr",
    )
    s2 = WhatsAppSession(
        phone_number="+25770000001",
        channel_number="whatsapp:+14155238802",
        country="Tanzania",
        state="DATA_TERMS",
        language="sw",
    )
    db_session.add_all([s1, s2])
    db_session.flush()

    dup = WhatsAppSession(
        phone_number="+25770000001",
        channel_number="whatsapp:+14155238801",
        country="Burundi",
        state="DATA_TERMS",
        language="fr",
    )
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()
