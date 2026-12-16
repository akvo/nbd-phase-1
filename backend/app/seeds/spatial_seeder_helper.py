import os
import json
import logging
import csv
from sqlalchemy.orm import Session
from geoalchemy2.shape import from_shape
from shapely.geometry import shape, Polygon, MultiPolygon, Point
from app.models.spatial import (
    Basin,
    Wetland,
    Site,
    SpatialBoundary,
    WaterbodyType,
)
from app.services.spatial_service import normalize_country_name

logger = logging.getLogger(__name__)


def load_geojson_geometry(filename: str) -> MultiPolygon:
    geojson_path = os.path.join(os.path.dirname(__file__), "spatial", filename)
    with open(geojson_path, "r") as file:
        gj_data = json.load(file)

    if gj_data.get("type") == "FeatureCollection":
        geom_data = gj_data["features"][0]["geometry"]
    elif gj_data.get("type") == "GeometryCollection":
        geom_data = [
            g
            for g in gj_data["geometries"]
            if g["type"] in ("Polygon", "MultiPolygon")
        ][0]
    else:
        geom_data = gj_data

    geom_shape = shape(geom_data)

    if isinstance(geom_shape, Polygon):
        geom_shape = MultiPolygon([geom_shape])

    return geom_shape


def load_ward_geojson_index(filename: str) -> dict:
    """
    Load a Ward GeoJSON file and index centroids.
    Keyed by (County, Sub-County, Ward) tuple.
    """
    spatial_dir = os.path.join(os.path.dirname(__file__), "spatial")
    geojson_path = os.path.join(spatial_dir, filename)
    if not os.path.exists(geojson_path):
        logger.warning("Ward GeoJSON not found at %s", geojson_path)
        return {}

    with open(geojson_path, "r", encoding="utf-8") as file:
        gj_data = json.load(file)

    index = {}
    features = gj_data.get("features", [])
    for feat in features:
        props = feat.get("properties", {})
        county = (props.get("County") or "").strip()
        sub_county = (props.get("Sub-County") or "").strip()
        ward = (props.get("Ward") or "").strip()
        if not (county and sub_county and ward):
            continue

        geom_data = feat.get("geometry")
        if not geom_data:
            continue

        try:
            sh_geom = shape(geom_data)
            index[(county, sub_county, ward)] = sh_geom.centroid
        except Exception as e:
            logger.error(
                "Error computing centroid for ward %s (%s, %s): %s",
                ward,
                county,
                sub_county,
                e,
            )

    return index


def seed_spatial(db: Session):
    logger.info("Starting spatial seeding from JSON and GeoJSON data...")

    json_path = os.path.join(
        os.path.dirname(__file__), "spatial", "spatial_data.json"
    )
    if not os.path.exists(json_path):
        logger.error("Spatial seed data file not found at %s", json_path)
        return

    with open(json_path, "r") as file:
        data = json.load(file)

    geojson_basins = {
        "MARA": "mara-basin.geojson",
        "SIO_SITEKO": "sio-basin.geojson",
        "KAGERA": "kagera-basin.geojson",
    }

    geojson_wetlands = {
        "Mara_Wetland": "mara-wetland.geojson",
        "Sio_Siteko_Wetland": "sio-siteko-wetland.geojson",
    }

    # 1. Seed Basins
    for b_data in data.get("basins", []):
        basin_id = b_data["basin_id"]

        geojson_file = geojson_basins.get(basin_id)
        if geojson_file:
            try:
                geom_shape = load_geojson_geometry(geojson_file)
                geom_val = from_shape(geom_shape, srid=4326)
            except Exception as e:
                logger.error(
                    "Failed to load GeoJSON for basin %s: %s", basin_id, e
                )
                geom_val = from_shape(shape(b_data["geom"]), srid=4326)
        else:
            geom_val = from_shape(shape(b_data["geom"]), srid=4326)

        basin = db.query(Basin).filter(Basin.code == basin_id).first()
        if not basin:
            basin = Basin(
                code=basin_id,
                name=b_data["name"],
                geom=geom_val,
            )
            db.add(basin)
            db.flush()
            logger.info("Created Basin: %s", basin_id)
        else:
            basin.geom = geom_val
            db.flush()
            logger.info("Updated Basin geometry: %s", basin_id)

    # 2. Seed Wetlands
    for w_data in data.get("wetlands", []):
        wetland_id = w_data["wetland_id"]

        # Resolve parent basin string ID to UUID
        parent_basin = (
            db.query(Basin).filter(Basin.code == w_data["basin_id"]).first()
        )
        if not parent_basin:
            logger.error(
                "Parent Basin %s not found for Wetland %s",
                w_data["basin_id"],
                wetland_id,
            )
            continue

        geojson_file = geojson_wetlands.get(wetland_id)
        if geojson_file:
            try:
                geom_shape = load_geojson_geometry(geojson_file)
                geom_val = from_shape(geom_shape, srid=4326)
            except Exception as e:
                logger.error(
                    "Failed to load GeoJSON for wetland %s: %s",
                    wetland_id,
                    e,
                )
                geom_val = from_shape(shape(w_data["geom"]), srid=4326)
        else:
            geom_shape = shape(w_data["geom"])
            if isinstance(geom_shape, Polygon):
                geom_shape = MultiPolygon([geom_shape])
            geom_val = from_shape(geom_shape, srid=4326)

        wetland = db.query(Wetland).filter(Wetland.code == wetland_id).first()
        if not wetland:
            wetland = Wetland(
                code=wetland_id,
                basin_id=parent_basin.id,
                name=w_data["name"],
                geom=geom_val,
            )
            db.add(wetland)
            db.flush()
            logger.info("Created Wetland: %s", wetland_id)
        else:
            wetland.name = w_data["name"]
            wetland.basin_id = parent_basin.id
            wetland.geom = geom_val
            db.flush()
            logger.info("Updated Wetland: %s", wetland_id)

    # 2.1 Migrate and clean up legacy deprecated wetland codes
    legacy_map = {
        "LOWER_MARA_WETLAND": "Mara_Wetland",
        "SIO_ESTUARY_WETLAND": "Sio_Siteko_Wetland",
    }
    for old_code, new_code in legacy_map.items():
        old_w = db.query(Wetland).filter(Wetland.code == old_code).first()
        new_w = db.query(Wetland).filter(Wetland.code == new_code).first()
        if old_w and new_w:
            from app.models.fgd_record import FgdRecord
            from app.models.submission import Datapoint

            db.query(FgdRecord).filter(
                FgdRecord.wetland_id == old_w.id
            ).update(
                {FgdRecord.wetland_id: new_w.id}, synchronize_session=False
            )
            db.query(Datapoint).filter(
                Datapoint.wetland_id == old_w.id
            ).update(
                {Datapoint.wetland_id: new_w.id}, synchronize_session=False
            )
            db.query(Site).filter(Site.wetland_id == old_w.id).update(
                {Site.wetland_id: new_w.id}, synchronize_session=False
            )
            db.delete(old_w)
            db.flush()
            logger.info("Migrated legacy wetland %s -> %s", old_code, new_code)

    # 3. Seed Sites
    for s_data in data.get("sites", []):
        site_id = s_data["site_id"]

        # Resolve parent wetland string ID to UUID
        parent_wetland = (
            db.query(Wetland)
            .filter(Wetland.code == s_data["wetland_id"])
            .first()
        )
        if not parent_wetland:
            logger.error(
                "Parent Wetland %s not found for Site %s",
                s_data["wetland_id"],
                site_id,
            )
            continue

        site = db.query(Site).filter(Site.code == site_id).first()
        if not site:
            site = Site(
                code=site_id,
                wetland_id=parent_wetland.id,
                name=s_data["name"],
                geom=from_shape(shape(s_data["geom"]), srid=4326),
            )
            db.add(site)
            db.flush()
            logger.info("Created Site: %s", site_id)
        else:
            site.name = s_data["name"]
            site.wetland_id = parent_wetland.id
            site.geom = from_shape(shape(s_data["geom"]), srid=4326)
            db.flush()
            logger.info("Updated Site properties: %s", site_id)

        from app.models.management_action import ManagementAction

        actions_templates = {
            "GREEN": [
                (
                    "Routine Patrols",
                    "Conduct standard monthly water sampling and visual checks.",  # noqa
                ),
                (
                    "Community Engagement",
                    "Hold educational workshops with local farmers on sustainable wetland use.",  # noqa
                ),
            ],
            "YELLOW": [
                (
                    "Establish Silt Traps & Grass Strips",
                    "Catch sediment and runoff from crop boundaries near the wetland.",  # noqa
                ),
                (
                    "Constructed Wetlands",
                    "Setup domestic greywater filters around housing zones adjacent to the basin.",  # noqa
                ),
                (
                    "Livelihood Transitions",
                    "Guide farmers to apiculture (beekeeping) or sustainable macrophyte harvesting.",  # noqa
                ),  # noqa
                (
                    "Riparian Re-vegetation",
                    "Target plantings of indigenous species along degraded river banks.",  # noqa
                ),  # noqa
            ],
            "RED": [
                (
                    "Report Discharge",
                    "Log effluent discharge with local Ministry of Environment and Water units.",  # noqa
                ),  # noqa
                (
                    "Interceptor STPs",
                    "Direct untreated sewage to local treatment plants to halt degradation.",  # noqa
                ),  # noqa
                (
                    "Buffer Enactment",
                    "Stop agricultural encroachment using local buffer regulations under EMCA.",  # noqa
                ),  # noqa
                (
                    "Mesh Controls",
                    "Direct fishermen to larger gillnet sizes to protect breeding fish stocks.",  # noqa
                ),  # noqa
            ],
        }

        for color, actions in actions_templates.items():
            for label, desc in actions:
                existing_action = (
                    db.query(ManagementAction)
                    .filter(
                        ManagementAction.site_id == site.id,
                        ManagementAction.status_color == color,
                        ManagementAction.short_label == label,
                    )
                    .first()
                )
                if not existing_action:
                    action = ManagementAction(
                        site_id=site.id,
                        status_color=color,
                        short_label=label,
                        description_text=desc,
                    )
                    db.add(action)
                    db.flush()

    # 4. Seed Spatial Boundaries (Hierarchical Regions and Districts)
    boundaries_data = data.get("spatial_boundaries", [])

    # 4.1 Seed Level 1 Boundaries (Regions)
    level1_map = {}
    for sb_data in [b for b in boundaries_data if b.get("level") == 1]:
        sb_name = sb_data["name"]
        basin_id_str = sb_data["basin_id"]

        parent_basin = (
            db.query(Basin).filter(Basin.code == basin_id_str).first()
        )
        if not parent_basin:
            logger.error(
                "Parent Basin %s not found for Region %s",
                basin_id_str,
                sb_name,
            )
            continue

        sb = (
            db.query(SpatialBoundary)
            .filter(
                SpatialBoundary.name == sb_name,
                SpatialBoundary.basin_id == parent_basin.id,
                SpatialBoundary.level == 1,
            )
            .first()
        )

        sh_geom = shape(sb_data["centroid_geom"])

        if not sb:
            sb = SpatialBoundary(
                name=sb_name,
                basin_id=parent_basin.id,
                level=1,
                parent_id=None,
                centroid_geom=from_shape(sh_geom, srid=4326),
            )
            db.add(sb)
            db.flush()
            logger.info(
                "Created Region (Level 1): %s in Basin %s",
                sb_name,
                basin_id_str,
            )
        else:
            sb.centroid_geom = from_shape(sh_geom, srid=4326)
            db.flush()
            logger.info(
                "Updated Region (Level 1): %s in Basin %s",
                sb_name,
                basin_id_str,
            )

        level1_map[sb_name] = sb.id

    # 4.2 Seed Level 2 (Counties) and Level 3 (Sub-counties) from CSV files
    csv_mappings = [
        {
            "file": "Mara-sub-counties.csv",
            "basin_code": "MARA",
            "parent_region_name": "Mara Region",
        },
        {
            "file": "Sio-sub-counties.csv",
            "basin_code": "SIO_SITEKO",
            "parent_region_name": "Sio-Siteko Region",
        },
    ]

    for mapping in csv_mappings:
        csv_file = mapping["file"]
        basin_code = mapping["basin_code"]
        parent_region_name = mapping["parent_region_name"]

        parent_basin = db.query(Basin).filter(Basin.code == basin_code).first()
        if not parent_basin:
            logger.error(
                "Parent Basin %s not found for CSV %s", basin_code, csv_file
            )
            continue

        region_id = level1_map.get(parent_region_name)
        if not region_id:
            region_obj = (
                db.query(SpatialBoundary)
                .filter(
                    SpatialBoundary.name == parent_region_name,
                    SpatialBoundary.basin_id == parent_basin.id,
                    SpatialBoundary.level == 1,
                )
                .first()
            )
            if region_obj:
                region_id = region_obj.id
            else:
                logger.error("Region %s not found in DB", parent_region_name)
                continue

        csv_path = os.path.join(os.path.dirname(__file__), "spatial", csv_file)
        if not os.path.exists(csv_path):
            logger.error("CSV file not found at %s", csv_path)
            continue

        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                county_name = row.get("County", "").strip()
                sub_county_name = row.get("Sub-County", "").strip()

                if not county_name or not sub_county_name:
                    continue

                # 1. Look up or create County (Level 2)
                county_obj = (
                    db.query(SpatialBoundary)
                    .filter(
                        SpatialBoundary.name == county_name,
                        SpatialBoundary.basin_id == parent_basin.id,
                        SpatialBoundary.level == 2,
                        SpatialBoundary.parent_id == region_id,
                    )
                    .first()
                )

                if not county_obj:
                    county_obj = SpatialBoundary(
                        name=county_name,
                        basin_id=parent_basin.id,
                        level=2,
                        parent_id=region_id,
                        centroid_geom=None,
                    )
                    db.add(county_obj)
                    db.flush()
                    logger.info(
                        "Created County (Level 2): %s in Basin %s",
                        county_name,
                        basin_code,
                    )

                # 2. Look up or create Sub-County (Level 3)
                sub_county_obj = (
                    db.query(SpatialBoundary)
                    .filter(
                        SpatialBoundary.name == sub_county_name,
                        SpatialBoundary.basin_id == parent_basin.id,
                        SpatialBoundary.level == 3,
                        SpatialBoundary.parent_id == county_obj.id,
                    )
                    .first()
                )

                if not sub_county_obj:
                    sub_county_obj = SpatialBoundary(
                        name=sub_county_name,
                        basin_id=parent_basin.id,
                        level=3,
                        parent_id=county_obj.id,
                        centroid_geom=None,
                    )
                    db.add(sub_county_obj)
                    db.flush()
                    logger.info(
                        "Created Sub-County (Level 3): %s under County %s",
                        sub_county_name,
                        county_name,
                    )

    # 4.3 Seed Level 4 (Wards) from CSV files and GeoJSON centroids
    ward_csv_mappings = [
        {
            "file": "mara-kenya-wards.csv",
            "geojson_file": "mara-kenya-wards.geojson",
            "basin_code": "MARA",
            "parent_region_name": "Mara Region",
        },
        {
            "file": "sio-kenya-wards.csv",
            "geojson_file": "sio-kenya-wards.geojson",
            "basin_code": "SIO_SITEKO",
            "parent_region_name": "Sio-Siteko Region",
        },
    ]

    for mapping in ward_csv_mappings:
        csv_file = mapping["file"]
        geojson_file = mapping["geojson_file"]
        basin_code = mapping["basin_code"]
        parent_region_name = mapping["parent_region_name"]

        parent_basin = db.query(Basin).filter(Basin.code == basin_code).first()
        if not parent_basin:
            logger.error(
                "Parent Basin %s not found for CSV %s", basin_code, csv_file
            )
            continue

        region_id = level1_map.get(parent_region_name)
        if not region_id:
            region_obj = (
                db.query(SpatialBoundary)
                .filter(
                    SpatialBoundary.name == parent_region_name,
                    SpatialBoundary.basin_id == parent_basin.id,
                    SpatialBoundary.level == 1,
                )
                .first()
            )
            if region_obj:
                region_id = region_obj.id
            else:
                logger.error("Region %s not found in DB", parent_region_name)
                continue

        centroid_index = load_ward_geojson_index(geojson_file)

        csv_path = os.path.join(os.path.dirname(__file__), "spatial", csv_file)
        if not os.path.exists(csv_path):
            logger.error("CSV file not found at %s", csv_path)
            continue

        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                county_name = row.get("County", "").strip()
                sub_county_name = row.get("Sub-County", "").strip()
                ward_name = row.get("Ward", "").strip()

                if not county_name or not sub_county_name or not ward_name:
                    continue

                # 1. Look up or create County (Level 2)
                county_obj = (
                    db.query(SpatialBoundary)
                    .filter(
                        SpatialBoundary.name == county_name,
                        SpatialBoundary.basin_id == parent_basin.id,
                        SpatialBoundary.level == 2,
                        SpatialBoundary.parent_id == region_id,
                    )
                    .first()
                )
                if not county_obj:
                    county_obj = SpatialBoundary(
                        name=county_name,
                        basin_id=parent_basin.id,
                        level=2,
                        parent_id=region_id,
                        centroid_geom=None,
                    )
                    db.add(county_obj)
                    db.flush()

                # 2. Look up or create Sub-County (Level 3)
                sub_county_obj = (
                    db.query(SpatialBoundary)
                    .filter(
                        SpatialBoundary.name == sub_county_name,
                        SpatialBoundary.basin_id == parent_basin.id,
                        SpatialBoundary.level == 3,
                        SpatialBoundary.parent_id == county_obj.id,
                    )
                    .first()
                )
                if not sub_county_obj:
                    sub_county_obj = SpatialBoundary(
                        name=sub_county_name,
                        basin_id=parent_basin.id,
                        level=3,
                        parent_id=county_obj.id,
                        centroid_geom=None,
                    )
                    db.add(sub_county_obj)
                    db.flush()

                # 3. Look up or create Ward (Level 4)
                ward_obj = (
                    db.query(SpatialBoundary)
                    .filter(
                        SpatialBoundary.name == ward_name,
                        SpatialBoundary.basin_id == parent_basin.id,
                        SpatialBoundary.level == 4,
                        SpatialBoundary.parent_id == sub_county_obj.id,
                    )
                    .first()
                )

                centroid_pt = centroid_index.get(
                    (county_name, sub_county_name, ward_name)
                )
                centroid_val = (
                    from_shape(centroid_pt, srid=4326) if centroid_pt else None
                )

                if not ward_obj:
                    ward_obj = SpatialBoundary(
                        name=ward_name,
                        basin_id=parent_basin.id,
                        level=4,
                        parent_id=sub_county_obj.id,
                        centroid_geom=centroid_val,
                    )
                    db.add(ward_obj)
                    db.flush()
                    logger.info(
                        "Created Ward (Level 4): %s under Sub-County %s",
                        ward_name,
                        sub_county_name,
                    )
                else:
                    if centroid_val:
                        ward_obj.centroid_geom = centroid_val
                        db.flush()
                    logger.info(
                        "Updated Ward (Level 4): %s under Sub-County %s",
                        ward_name,
                        sub_county_name,
                    )

    _seed_kagera_assets(db)

    db.commit()
    logger.info("Spatial seeding successfully completed!")


def _seed_kagera_assets(db: Session) -> None:
    """Seed Kagera rivers, snapped monitoring sites, and GADM boundaries."""
    k_basin = db.query(Basin).filter(Basin.code == "KAGERA").first()
    if not k_basin:
        return

    spatial_dir = os.path.join(os.path.dirname(__file__), "spatial")
    rivers_path = os.path.join(spatial_dir, "kagera.geojson")
    sites_path = os.path.join(spatial_dir, "kagera_sites.csv")
    admin_csv = os.path.join(spatial_dir, "kagera-admin-level3.csv")
    admin_gj = os.path.join(spatial_dir, "kagera-admin-level3.geojson")

    # 1. Seed 4 Kagera rivers as Wetland(waterbody_type=RIVER)
    river_shapes = {}
    river_objs = {}
    if os.path.exists(rivers_path):
        with open(rivers_path, "r", encoding="utf-8") as f:
            rivers_data = json.load(f)
        for feat in rivers_data.get("features", []):
            r_name = (feat.get("properties") or {}).get("name", "").strip()
            if not r_name:
                continue
            r_code = f"Kagera_{r_name}"
            g_shape = shape(feat["geometry"])
            if isinstance(g_shape, Polygon):
                g_shape = MultiPolygon([g_shape])
            river_shapes[r_name] = g_shape
            geom_val = from_shape(g_shape, srid=4326)
            w_obj = db.query(Wetland).filter(Wetland.code == r_code).first()
            if not w_obj:
                w_obj = Wetland(
                    code=r_code,
                    basin_id=k_basin.id,
                    name=r_name,
                    waterbody_type=WaterbodyType.RIVER.value,
                    geom=geom_val,
                )
                db.add(w_obj)
                db.flush()
            else:
                w_obj.name = r_name
                w_obj.basin_id = k_basin.id
                w_obj.waterbody_type = WaterbodyType.RIVER.value
                w_obj.geom = geom_val
            river_objs[r_name] = w_obj

    # 2. Seed 8 Kagera sites snapped to nearest river
    if os.path.exists(sites_path) and river_objs:
        with open(sites_path, "r", encoding="utf-8") as f:
            for idx, row in enumerate(csv.DictReader(f), 1):
                s_name = (row.get("Site") or "").strip()
                if not s_name:
                    continue
                lat = float(row["Lat"])
                lng = float(row["Long"])
                pt = Point(lng, lat)
                nearest_name = min(
                    river_shapes.keys(),
                    key=lambda rn: pt.distance(river_shapes[rn]),
                )
                parent_river = river_objs[nearest_name]
                s_code = f"NBD-KAG-{idx:03d}"
                country_val = normalize_country_name(
                    row.get("County") or row.get("Country")
                )
                site_obj = db.query(Site).filter(Site.code == s_code).first()
                geom_val = from_shape(pt, srid=4326)
                if not site_obj:
                    site_obj = Site(
                        code=s_code,
                        wetland_id=parent_river.id,
                        name=s_name,
                        country=country_val,
                        geom=geom_val,
                    )
                    db.add(site_obj)
                else:
                    site_obj.wetland_id = parent_river.id
                    site_obj.name = s_name
                    site_obj.country = country_val
                    site_obj.geom = geom_val
        db.flush()

    # 3. Seed Kagera admin boundaries (Country -> County -> Sub-County -> Ward)
    if os.path.exists(admin_csv):
        centroid_idx = (
            load_ward_geojson_index("kagera-admin-level3.geojson")
            if os.path.exists(admin_gj)
            else {}
        )
        existing = (
            db.query(SpatialBoundary)
            .filter(SpatialBoundary.basin_id == k_basin.id)
            .all()
        )
        cache = {
            (b.level, str(b.parent_id) if b.parent_id else None, b.name): b
            for b in existing
        }

        def _get_or_create(level, parent_id, name, country, centroid_pt=None):
            p_key = str(parent_id) if parent_id else None
            key = (level, p_key, name)
            obj = cache.get(key)
            c_val = (
                from_shape(centroid_pt, srid=4326) if centroid_pt else None
            )
            if not obj:
                obj = SpatialBoundary(
                    name=name,
                    basin_id=k_basin.id,
                    level=level,
                    parent_id=parent_id,
                    country=country,
                    centroid_geom=c_val,
                )
                db.add(obj)
                db.flush()
                cache[key] = obj
            elif c_val and obj.centroid_geom is None:
                obj.centroid_geom = c_val
            return obj

        with open(admin_csv, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                c_name = normalize_country_name(row.get("Country", "").strip())
                l2_name = row.get("County", "").strip()
                l3_name = row.get("Sub-County", "").strip()
                l4_name = row.get("Ward", "").strip()
                if not (c_name and l2_name and l3_name and l4_name):
                    continue
                if l4_name.lower() == "waterbody":
                    continue
                b1 = _get_or_create(1, None, c_name, c_name)
                b2 = _get_or_create(2, b1.id, l2_name, c_name)
                b3 = _get_or_create(3, b2.id, l3_name, c_name)
                pt = centroid_idx.get((l2_name, l3_name, l4_name))
                _get_or_create(4, b3.id, l4_name, c_name, centroid_pt=pt)


if __name__ == "__main__":
    from app.database import SessionLocal

    logging.basicConfig(level=logging.INFO)
    db = SessionLocal()
    try:
        seed_spatial(db)
    except Exception as e:
        db.rollback()
        raise e
    finally:
        db.close()
