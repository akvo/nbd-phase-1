"""Spatial boundary service module.

Provides reusable domain queries for administrative spatial boundaries
(Regions, Counties, Sub-Counties, Wards) adhering to SOC, DRY, and SOLID.
"""

import difflib
import json
import os
import unicodedata
from functools import lru_cache
from typing import Dict, List, Optional, Tuple
from sqlalchemy import or_, text
from sqlalchemy.orm import Session, joinedload
from app.models.spatial import (
    SpatialBoundary,
    Basin,
    BoundaryLevel,
    Site,
    Wetland,
)
from app.models.submission import Datapoint


@lru_cache(maxsize=1)
def _load_country_aliases() -> Dict[str, str]:
    config_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "config",
        "countries.json",
    )
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def normalize_country_name(country: Optional[str]) -> Optional[str]:
    """Normalize ISO-2/3 codes or country names to canonical English names."""
    if not country or not isinstance(country, str):
        return None
    cleaned = country.strip()
    if not cleaned:
        return None
    aliases = _load_country_aliases()
    return aliases.get(cleaned.lower(), cleaned)


def get_root_boundaries(
    db: Session,
    basin_codes: Optional[List[str]] = None,
    country: Optional[str] = None,
) -> List[SpatialBoundary]:
    """Fetch root spatial boundaries, unwrapping single Level 1 roots."""
    canonical_country = normalize_country_name(country) if country else None

    def _apply_filters(q):
        if basin_codes:
            q = q.join(Basin).filter(Basin.code.in_(basin_codes))
        if canonical_country:
            if canonical_country == "Kenya":
                q = q.filter(
                    or_(
                        SpatialBoundary.country == canonical_country,
                        SpatialBoundary.country.is_(None),
                    )
                )
            else:
                q = q.filter(SpatialBoundary.country == canonical_country)
        return q

    level1 = (
        _apply_filters(
            db.query(SpatialBoundary).filter(
                SpatialBoundary.level == BoundaryLevel.REGION
            )
        )
        .order_by(SpatialBoundary.basin_id, SpatialBoundary.name)
        .all()
    )
    if len(level1) == 1:
        children = get_child_boundaries(db, str(level1[0].id))
        if children:
            return children

    query = _apply_filters(
        db.query(SpatialBoundary).filter(
            SpatialBoundary.level == BoundaryLevel.DISTRICT
        )
    )
    return query.order_by(SpatialBoundary.basin_id, SpatialBoundary.name).all()


def resolve_location_input_mode(
    parent_db_level: int, child_count: int, threshold: int = 10
) -> str:
    """Return 'LIST' for top levels or small lists, 'FUZZY' when large."""
    if parent_db_level < 3 or child_count <= threshold:
        return "LIST"
    return "FUZZY"


def advance_through_single_children(
    db: Session, boundary: SpatialBoundary
) -> Tuple[SpatialBoundary, List[SpatialBoundary], List[SpatialBoundary]]:
    """Auto-skip intermediate nodes that have exactly one non-leaf child."""
    chain = [boundary]
    curr = boundary
    visited = {str(boundary.id)}
    while True:
        children = get_child_boundaries(db, str(curr.id))
        if (
            len(children) == 1
            and str(children[0].id) not in visited
            and has_child_boundaries(db, str(children[0].id))
        ):
            curr = children[0]
            visited.add(str(curr.id))
            chain.append(curr)
            continue
        return curr, chain, children


def _strip_accents(val: str) -> str:
    """Normalize text by stripping diacritics and lowercasing."""
    nfkd = unicodedata.normalize("NFKD", val)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower()


def fuzzy_search_leaf_boundaries(
    db: Session, parent_id: str, query: str, limit: int = 5
) -> List[SpatialBoundary]:
    """Search descendant leaf boundaries under parent_id (accent-free)."""
    cleaned = (query or "").strip()
    if not cleaned or len(cleaned) > 100:
        return []

    cte_sql = text(
        """
        WITH RECURSIVE tree AS (
            SELECT id, parent_id, level
            FROM spatial_boundaries
            WHERE id = :parent_id
            UNION ALL
            SELECT sb.id, sb.parent_id, sb.level
            FROM spatial_boundaries sb
            INNER JOIN tree t ON sb.parent_id = t.id
        )
        SELECT sb.id
        FROM tree t
        JOIN spatial_boundaries sb ON sb.id = t.id
        WHERE sb.level >= 2
          AND NOT EXISTS (
              SELECT 1 FROM spatial_boundaries c WHERE c.parent_id = sb.id
          )
        """
    )
    rows = db.execute(cte_sql, {"parent_id": str(parent_id)}).fetchall()
    leaf_ids = [str(r[0]) for r in rows]
    if not leaf_ids:
        return []

    leaves = (
        db.query(SpatialBoundary)
        .options(joinedload(SpatialBoundary.parent))
        .filter(SpatialBoundary.id.in_(leaf_ids))
        .all()
    )

    norm_q = _strip_accents(cleaned)
    scored: List[Tuple[float, str, SpatialBoundary]] = []
    for leaf in leaves:
        norm_name = _strip_accents(leaf.name)
        if norm_name == norm_q:
            score = 0.0
        elif norm_name.startswith(norm_q):
            score = 1.0
        elif norm_q in norm_name:
            score = 2.0
        else:
            ratio = difflib.SequenceMatcher(None, norm_q, norm_name).ratio()
            if ratio < 0.55:
                continue
            score = 3.0 - ratio
        scored.append((score, leaf.name, leaf))

    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in scored[:limit]]


def get_child_boundaries(db: Session, parent_id: str) -> List[SpatialBoundary]:
    """Fetch child spatial boundaries for a given parent boundary ID."""
    return (
        db.query(SpatialBoundary)
        .filter(SpatialBoundary.parent_id == parent_id)
        .order_by(SpatialBoundary.name)
        .all()
    )


def has_child_boundaries(db: Session, parent_id: str) -> bool:
    """Check if a spatial boundary has child boundaries (non-leaf check)."""
    return (
        db.query(SpatialBoundary.id)
        .filter(SpatialBoundary.parent_id == parent_id)
        .first()
        is not None
    )


def get_boundary_by_id(
    db: Session, boundary_id: str
) -> Optional[SpatialBoundary]:
    """Fetch a single spatial boundary by its UUID string."""
    try:
        return (
            db.query(SpatialBoundary)
            .filter(SpatialBoundary.id == boundary_id)
            .first()
        )
    except Exception:
        return None


def apply_basin_filter(query, db: Session, basin_id):
    """Filter a Datapoint query by basin_id across all spatial anchors."""
    wetland_ids = db.query(Wetland.id).filter(Wetland.basin_id == basin_id)
    site_ids = (
        db.query(Site.id)
        .join(Wetland, Site.wetland_id == Wetland.id)
        .filter(Wetland.basin_id == basin_id)
    )
    return query.filter(
        or_(
            Datapoint.basin_id == basin_id,
            Datapoint.wetland_id.in_(wetland_ids),
            Datapoint.site_id.in_(site_ids),
        )
    )
