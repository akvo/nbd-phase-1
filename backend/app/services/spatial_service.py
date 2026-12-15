"""Spatial boundary service module.

Provides reusable domain queries for administrative spatial boundaries
(Regions, Counties, Sub-Counties, Wards) adhering to SOC, DRY, and SOLID.
"""

import json
import os
from functools import lru_cache
from typing import Dict, List, Optional
from sqlalchemy.orm import Session
from app.models.spatial import SpatialBoundary, Basin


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
    db: Session, basin_codes: Optional[List[str]] = None
) -> List[SpatialBoundary]:
    """Fetch root Level 2 spatial boundaries (Counties/Districts)."""
    query = db.query(SpatialBoundary).filter(SpatialBoundary.level == 2)
    if basin_codes:
        query = query.join(Basin).filter(Basin.code.in_(basin_codes))
    return query.order_by(SpatialBoundary.basin_id, SpatialBoundary.name).all()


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
