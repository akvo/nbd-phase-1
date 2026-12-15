# 010 — Kagera Transboundary Basin Multi-Country Implementation

**Author**: Mary (Analyst) / Winston (Architect)  
**Date**: 2026-12-15  
**Issue**: TBD (Confirm GitHub Issue # before commit)  
**Scope**: Backend (Spatial Models, Multi-Kobo Mapping, Multi-Number WhatsApp Pipeline, Smart Location Fuzzy Matcher, XLSForm/Cascade Country Export) & Frontend (Dynamic Multi-Basin Portal, Country Filter, Admin Kobo Mapping UI)  
**Status**: `APPROVED` (Reviewed via `/bmad-review` — 8/8 findings adopted)  
**Estimate**: ~13.3 hours (800m across Wave 1 & Wave 2)

---

## 1. Overview & Problem Context

The NBD platform currently models two transboundary pilot basins (**Mara** and **Sio-Siteko**) with single-form KoboToolbox mapping, a single Twilio WhatsApp channel (`en` / `sw` selection menu), centroid-only `SpatialBoundary` records without an explicit `country` column, and hardcoded `MARA` vs. `SIO` conditional logic in the public portal.

To onboard the **Kagera Basin** across **three countries — Burundi (`BI`), Tanzania (`TZ`), and Rwanda (`RW`)** — the platform must support:

1. **Channel Separation**:
   - **WhatsApp (3 country-specific Twilio numbers under 1 Twilio Account SID)**: Used for **Citizen Pollution / Incident Reporting**, with country-isolated spatial pipelines and automatic language selection per receiving `To` WhatsApp number (`BI` → French `fr`, `TZ` → Kiswahili `sw`, `RW` → configurable `rw`/`en` pending final decision).
   - **KoboToolbox (3 country-specific Kobo forms → 1 Master Form in NBD)**: Used for **Citizen Scientist River/Site Sampling**, allowing country-tailored Kobo forms to ingest into a single unified Master Form for Kagera.
2. **Spatial Hierarchy (`Kagera -> Rivers -> Site`)**:
   - Extend the existing `wetlands` table with `waterbody_type` (`"WETLAND"` | `"RIVER"`, default `"WETLAND"`) and relax `Wetland.geom` from `MULTIPOLYGON` to generic `GEOMETRY(GEOMETRY, srid=4326)` (supporting `MultiPolygon`, `Polygon`, `LineString`, and `MultiLineString` for river centerlines/buffers). This keeps all downstream `Site`, `Datapoint`, `HealthScore`, `FgdRecord`, and portal drawers compatible without breaking foreign keys, while allowing the UI to display **"Rivers"** when `waterbody_type == "RIVER"` (or basin is `KAGERA`).
   - Add an explicit `country` (`VARCHAR(50)`, indexed) column to both `sites` and `spatial_boundaries` (e.g., `"Burundi"`, `"Tanzania"`, `"Rwanda"`, `"Kenya"`, `"Uganda"`).
   - **No Reverse-GPS — Smart Location Collection (`resolve_location_input_mode`)**:
     - GPS reverse-geocoding is explicitly eliminated to avoid transboundary river coordinate drift and heavy polygon storage requirements.
     - Up to **Level 2** (Region/Province → District/Commune), WhatsApp presents numbered list options filtered strictly by the channel's `basin_code` and `country` (with smart unwrapping when only 1 synthetic Level 1 root exists, preserving Kenya compatibility).
     - Below Level 2, `resolve_location_input_mode(parent_level, child_count, threshold)` decides between a numbered list (`child_count <= WA_LOCATION_LIST_THRESHOLD`, default `10`) and **Text + Fuzzy Matching** (`child_count > threshold`, where "locations is huge").
     - When in fuzzy mode, citizens type the location name; the backend executes a single Recursive CTE query scoped to leaf nodes (`not has_child_boundaries`, `level >= 2`) inside the selected Level 2 subtree and performs accent-insensitive, case-insensitive fuzzy matching, returning up to 5 numbered candidates (`1..5` with parent context, plus `0` to re-type).
   - **Canonical Country Storage**:
     - Store canonical English country names (`"Burundi"`, `"Tanzania"`, `"Rwanda"`, `"Kenya"`, `"Uganda"`) across all database tables (`sites`, `spatial_boundaries`, `form_kobo_sources`, `whatsapp_sessions`), with `normalize_country_name()` accepting case-insensitive ISO-2 aliases (`BI`, `TZ`, `RW`, `KE`, `UG`) and full names in `.env` and API query params.

> [!IMPORTANT]
> **Open Items / Pending External Confirmation (`NEED_FURTHER_DISCUSSION`)**:
> 1. **Kagera Master Form River Sampling Schema & Scoring**: Exact questions and whether Kagera uses the same parameters as `Monthly Wetland Sampling` (pH, DO, temp, ecological → A–E scoring) or a custom River schema must be confirmed with Joy (`NEED_FURTHER_DISCUSSION`). Wave 1 implements the form-agnostic 3-to-1 Kobo mapping engine without blocking on the final questionnaire.
> 2. **Spatial Assets Delivery**: Basin, river, site GeoJSONs, and 3-country administrative cascade CSV/GeoJSON files are pending delivery from Joy (Asana task `1221223347480800`). Wave 2 will ingest these assets upon arrival.
> 3. **Rwanda WhatsApp Language**: Final confirmation of Kinyarwanda (`rw`) vs. an alternative default language for the Rwanda WA number is still pending; configuration is externalized via `WHATSAPP_CHANNELS_JSON` so it can be switched without code changes.

---

## 2. Acceptance Criteria

### User Acceptance Criteria (UAC)
- [ ] **UAC-1 (Multi-Number WA Auto-Language)**: Sending a WhatsApp message to the Burundi, Tanzania, or Rwanda Twilio number automatically sets the session language (`fr`, `sw`, `rw`/configured), skips the language selection screen, and immediately displays Data Terms in that language (with an optional `LANG` keyword to switch manually).
- [ ] **UAC-2 (Country-Isolated WA Location Pipeline)**: Location options presented in WhatsApp are strictly scoped to the channel's `country` and `basin_code` (`KAGERA`), preventing cross-country leakage.
- [ ] **UAC-3 (Hybrid List vs. Fuzzy Location UX)**: Citizens navigate numbered lists up to Level 2. Below Level 2, if child count exceeds `WA_LOCATION_LIST_THRESHOLD` (`10`), the bot prompts the user to type the location name and returns the Top 5 fuzzy matches (`1..5` + `0` to re-type).
- [ ] **UAC-4 (3 Kobo Forms → 1 Master Form)**: An Admin can link 3 country-specific `kobo_asset_id`s (`Burundi`, `Tanzania`, `Rwanda`) to 1 Master Form in NBD via Admin Form Management UI or seed JSON, and submissions from all 3 Kobo forms ingest into that single Master Form.
- [ ] **UAC-5 (Country-Specific XLSForm & Cascade Export)**: Exporting XLSForm or `spatial_cascade.csv` with `?country=...&basin=KAGERA` produces a country-filtered package ready for upload to each country's Kobo form.
- [ ] **UAC-6 (Public Portal Multi-Basin & Country Filter)**: Selecting `Kagera Basin` on the public portal renders monitoring sites and river overlays across all 3 countries simultaneously, with a `Country` filter dropdown (`All | Burundi | Tanzania | Rwanda`) and `"Rivers"` terminology where applicable.
- [ ] **UAC-7 (Backward Compatibility)**: Existing Mara (`Kenya`/`Tanzania`), Sio-Siteko (`Kenya`/`Uganda`), and single-number Kenya WhatsApp flows continue working with zero regressions.

### Technical Acceptance Criteria (TAC)
- [ ] **TAC-1**: Alembic migrations add `wetlands.waterbody_type`, widen `wetlands.geom` to `GEOMETRY`, add `sites.country` and `spatial_boundaries.country`, create `form_kobo_sources` (with optional `basin_id`), backfill `whatsapp_sessions.channel_number`, and enforce `UniqueConstraint("phone_number", "channel_number")` plus `whatsapp_sessions.country` with zero data loss.
- [ ] **TAC-2**: `WhatsAppSession` lookup is scoped by `(phone_number, channel_number)`. Outbound Twilio replies use the exact `To` channel number received in the webhook payload, rate-limited per `from_number`. When `WHATSAPP_CHANNELS_JSON` is configured and an inbound `To` number is unknown, the webhook fails closed (logs a warning and returns `200` empty TwiML without routing to Kenya or replying).
- [ ] **TAC-3**: `get_root_boundaries(db, basin_codes, country)` dynamically unwraps single synthetic Level 1 roots (preserving Kenya Level 2 entry) while starting at Level 1 when multiple Level 1 provinces exist (BI/TZ/RW). `resolve_location_input_mode(parent_level, child_count, threshold)` deterministically returns `"LIST"` when `parent_level < 2` or `child_count <= threshold`, and `"FUZZY"` when `parent_level >= 2` and `child_count > threshold`.
- [ ] **TAC-4**: Leaf boundary validation in both `/backend/app/services/whatsapp_service.py` and `/backend/app/routers/submission_router.py` uses dynamic leaf-node checks (`not has_child_boundaries` and `level >= 2`) to support both 3-level and 4-level hierarchies. Fuzzy location search uses a single Recursive CTE round-trip, strips diacritics (`unicodedata.normalize("NFKD", ...)`), limits query length (`<= 100` chars), uses parameterized SQLAlchemy queries, and searches only descendants of the selected Level 2 boundary matching `country`.
- [ ] **TAC-5**: `_sync_kobo_submissions_core()` matches `FormKoboSource.kobo_asset_id == uid` (and `Form.kobo_asset_id == uid`) **before** `_apply_env_filter(form_name)` (applying optional `field_map` key remapping), keeps `SyncWatermark` per `kobo_asset_id`, prefers `source.basin_id` over `default_basin`, and quarantines `CITIZEN_SCIENTIST` (`type == 2`) submissions missing a valid `site_id` into `DeadLetter` instead of defaulting to `MARA`.
- [ ] **TAC-6**: CRUD endpoints `/api/v1/forms/{form_id}/kobo-sources` are guarded by `RoleChecker(["Admin"])` and validate unique `kobo_asset_id`.
- [ ] **TAC-7**: `/api/v1/forms/{form_id}/export/xlsform` and `/api/v1/reference/spatial-cascade/csv` accept optional `country` (normalized via `normalize_country_name()`), `basin`, and `default_lang` query parameters, and support `"rw": "Kinyarwanda (rw)"` in `language_map`.
- [ ] **TAC-8**: `/backend/app/services/option_resolver.py` & `/backend/app/schemas/submission.py` expose `reported_country` on brief submission responses, `/backend/app/routers/spatial_router.py` supports `?basin=&country=` on reference sub-county endpoints, and `/frontend/src/app/page.tsx` eliminates all hardcoded `MARA` vs. `SIO` ternaries in favor of dynamic basin metadata.
- [ ] **TAC-9**: Backend (`./dc.sh exec backend flake8` and `./dc.sh exec backend tests` with `>= 80%` coverage) and Frontend (`./dc.sh exec frontend sh test.sh`) pass with 0 errors.

---

## 3. Architecture Overview

### 3.1 Multi-Number WhatsApp Routing & Smart Location Flow

1. **Webhook Entry** → Twilio sends `POST /api/v1/whatsapp/webhook` with `From` (citizen phone) and `To` (country WA channel number).
2. **Channel & Session Resolution** → `WhatsAppConfig` resolves `To` against `WHATSAPP_CHANNELS_JSON` (falling back to legacy `TWILIO_NUMBER`). Session is loaded/created by `(phone_number, channel_number)`, auto-setting `language` (`fr`, `sw`, `rw`) and `country`.
3. **Auto-Language Consent** → New sessions with `auto_language=True` start directly in `DATA_TERMS` and reply from `channel_number` in the country's language (`LANG` keyword allows manual override).
4. **Smart Location Collection** → Up to Level 2, options are displayed as numbered lists filtered by `basin_code` and `country`. Below Level 2, `resolve_location_input_mode()` switches to text input + accent-insensitive subtree fuzzy search whenever `child_count > WA_LOCATION_LIST_THRESHOLD`.

```mermaid
sequenceDiagram
    autonumber
    actor Citizen as Citizen (BI / TZ / RW)
    participant Twilio as Twilio WhatsApp API
    participant Router as /api/v1/whatsapp/webhook
    participant Service as whatsapp_service.py
    participant Spatial as spatial_service.py
    participant DB as PostgreSQL

    Citizen->>Twilio: Sends "Bonjour" to Burundi WA (+...)
    Twilio->>Router: POST (From=citizen, To=BI_number, Signature)
    Router->>Service: enqueue process_whatsapp_message(payload)
    Service->>Service: Resolve To -> {country: Burundi, basin: KAGERA, lang: fr}
    Service->>DB: Get/Create session by (From, BI_number) in DATA_TERMS (lang=fr)
    Service->>Twilio: Send Data Terms in French (From=BI_number)

    Citizen->>Twilio: Replies "1" (Accept) -> Incident -> Photo -> Location
    Service->>Spatial: get_root_boundaries(basin="KAGERA", country="Burundi")
    Spatial-->>Service: Level 1 Provinces -> Citizen picks Level 2 Commune
    Service->>Spatial: resolve_location_input_mode(level=2, child_count)
    alt child_count <= WA_LOCATION_LIST_THRESHOLD (10)
        Service->>Twilio: Send numbered list (1..N)
    else child_count > 10 (Locations is huge)
        Service->>Twilio: Prompt "Type your colline/ward name"
        Citizen->>Twilio: Types "Nyamugari"
        Service->>Spatial: fuzzy_search_leaf_boundaries(parent_id, "Nyamugari", country="Burundi")
        Spatial-->>Service: Top 5 matches ["1: Nyamugari (Zone A)", ...]
        Service->>Twilio: Send Top 5 numbered candidates (+ 0 to re-type)
        Citizen->>Twilio: Replies "1"
        Service->>DB: Save Datapoint (basin=KAGERA, status=PENDING) & Answer
    end
```

### 3.2 Three Country Kobo Forms → One Master Form Kagera

```mermaid
flowchart LR
    K_BI["Kobo Form: Burundi (FR)<br/>kobo_asset_id_bi"] -->|"SyncWorker + field_map"| MAP["form_kobo_sources<br/>(country=Burundi/Tanzania/Rwanda)"]
    K_TZ["Kobo Form: Tanzania (SW)<br/>kobo_asset_id_tz"] -->|"SyncWorker + field_map"| MAP
    K_RW["Kobo Form: Rwanda (RW)<br/>kobo_asset_id_rw"] -->|"SyncWorker + field_map"| MAP
    MAP -->|"Unified question_id mapping"| MASTER["Master Form: Kagera<br/>(1 Form in NBD DB)"]
    MASTER -->|"Admin Export (?country=BI|TZ|RW)"| XLS["3 Country XLSForms +<br/>Filtered spatial_cascade.csv"]
    MASTER -->|"All Submissions"| DP["datapoint & answer tables<br/>(Site country + SyncWatermark per asset)"]
```

---

## 4. Backend Implementation

### 4.1 Database Models & Migrations
**Files**: `/backend/app/models/spatial.py`, `/backend/app/models/form.py`, `/backend/app/models/whatsapp_session.py`, `/backend/alembic/versions/[new_migrations].py`

1. **`/backend/app/models/spatial.py`**:
   - `Wetland`:
     - Add `waterbody_type = Column(String(20), nullable=False, server_default="WETLAND")` (`"WETLAND"` or `"RIVER"`).
     - Change `geom` from `Geometry("MULTIPOLYGON", srid=4326)` to `Geometry("GEOMETRY", srid=4326)` so river `LineString`/`MultiLineString` and wetland `Polygon`/`MultiPolygon` are both valid.
   - `Site`:
     - Add `country = Column(String(50), nullable=True, index=True)`.
   - `SpatialBoundary`:
     - Add `country = Column(String(50), nullable=True, index=True)`.
2. **`/backend/app/models/form.py`**:
   - Add `FormKoboSource` (`__tablename__ = "form_kobo_sources"`):
     - `id`: `Integer` PK
     - `form_id`: `Integer` FK `form.id` (`ondelete="CASCADE"`, `nullable=False`, `index=True`)
     - `kobo_asset_id`: `String(255)` (`unique=True`, `nullable=False`, `index=True`)
     - `country`: `String(50)` (`nullable=True`, `index=True`, canonical English country name)
     - `basin_id`: `UUID(as_uuid=True)` FK `basins.id` (`ondelete="SET NULL"`, `nullable=True`)
     - `label`: `String(255)` (`nullable=True`)
     - `field_map`: `JSONB` (`nullable=True`, maps country-specific Kobo question names to Master Form `question.name`)
     - `is_active`: `Boolean` (`nullable=False`, `server_default="true"`)
     - `created_at`: `DateTime` (`default=datetime.utcnow`, `nullable=False`)
   - Add `kobo_sources` relationship on `Form` (`cascade="all, delete-orphan"`). Keep `Form.kobo_asset_id` for legacy single-form compatibility.
3. **`/backend/app/models/whatsapp_session.py`**:
   - Add `channel_number = Column(String(30), nullable=True, index=True)` (normalized `whatsapp:+...` `To` number).
   - Add `country = Column(String(50), nullable=True)`.
   - Migration backfills existing `channel_number` with `TWILIO_NUMBER` (or `"legacy"`) and adds `UniqueConstraint("phone_number", "channel_number", name="uq_whatsapp_sessions_phone_channel")`.

### 4.2 Services, Schemas & API Routers
**Files**: `/backend/app/dependencies/whatsapp_config.py`, `/backend/app/services/whatsapp_service.py`, `/backend/app/services/spatial_service.py`, `/backend/app/services/translation.py`, `/backend/app/services/kobo.py`, `/backend/app/services/form_export.py`, `/backend/app/services/option_resolver.py`, `/backend/app/schemas/spatial.py`, `/backend/app/schemas/form.py`, `/backend/app/schemas/submission.py`, `/backend/app/routers/form_router.py`, `/backend/app/routers/form_export_router.py`, `/backend/app/routers/spatial_router.py`, `/backend/app/routers/submission_router.py`

#### WhatsApp Multi-Channel Config (`/backend/app/dependencies/whatsapp_config.py`)
- Add `whatsapp_channels_json: str = Field(default="")` and `wa_location_list_threshold: int = Field(default=10)`.
- Provide `resolve_channel(to_number: str | None) -> WhatsAppChannelConfig | None`:
  - Normalizes `whatsapp:+...` numbers and normalizes `country` via `normalize_country_name()`.
  - Parses `WHATSAPP_CHANNELS_JSON` array/map of `{ "phone_number": "whatsapp:+...", "country": "Burundi", "basin_code": "KAGERA", "default_language": "fr", "auto_language": true }`.
  - Falls back to legacy `TWILIO_NUMBER` (`country="Kenya"`, `basin_code=None`, `default_language=None`, `auto_language=False`) **only** when `WHATSAPP_CHANNELS_JSON` is empty/unset OR when `to_number` matches `TWILIO_NUMBER`. When `WHATSAPP_CHANNELS_JSON` is configured and `to_number` is unregistered, returns `None` (fail closed: webhook logs warning and returns `200` empty TwiML without routing or replying).

#### Smart Location Mode & Subtree Fuzzy Search (`/backend/app/services/spatial_service.py`)
- Add `normalize_country_name(country: str | None) -> str | None` mapping ISO-2 aliases (`BI`, `TZ`, `RW`, `KE`, `UG`) and full names to canonical English names (`"Burundi"`, `"Tanzania"`, `"Rwanda"`, `"Kenya"`, `"Uganda"`).
- Update `get_root_boundaries(db, basin_codes=None, country=None)`:
  - Queries `level == 1` boundaries filtered by `basin_codes` and `country` (`func.lower(SpatialBoundary.country) == func.lower(country)`).
  - If `len(level1) == 1` (Kenya's single synthetic root `"Mara Region"` / `"Sio-Siteko Region"`), automatically unwraps and returns its `level == 2` children (preserving Kenya backward compatibility); if `len(level1) > 1` (BI/TZ/RW multi-province structure), returns `level == 1` boundaries first.
- Add `resolve_location_input_mode(parent_level: int, child_count: int, threshold: int = 10) -> str`:
  - Returns `"LIST"` if `parent_level < 2` or `child_count <= threshold`.
  - Returns `"FUZZY"` if `parent_level >= 2` and `child_count > threshold`.
- Add `fuzzy_search_leaf_boundaries(db, parent_id, query_text, country=None, limit=5)`:
  - Executes a **single PostgreSQL Recursive CTE** (`WITH RECURSIVE subtree AS (...)`) to fetch leaf descendants (`not has_child_boundaries` and `level >= 2`) and their immediate parent names in 1 DB round-trip (zero N+1 queries).
  - Normalizes both query and candidate names (strip diacritics via `unicodedata.normalize("NFKD", ...)` + lowercase + trim; truncate input query to 100 chars).
  - Scores using exact/substring match boost + `difflib.SequenceMatcher` ratio (no external C package dependency needed) and returns Top `limit` matches formatted with parent name context.

#### WhatsApp State Machine, Rate Limiter & Translations (`/backend/app/services/whatsapp_service.py`, `/backend/app/services/translation.py`, `/backend/app/routers/submission_router.py`)
- Replace global `_send_lock` / `_last_send_time` with per-sender-number rate limiting (`_send_locks[from_number]`, `_last_send_times[from_number]`).
- `_send_message(phone, text, from_number=None)` uses `session.channel_number` when responding.
- `_get_or_create_session(db, phone, channel_number)` queries by `(phone_number, channel_number)`.
- When `channel.auto_language` is `True`:
  - New session initializes at `state="DATA_TERMS"` with `language=channel.default_language`, `country=channel.country`, and sends localized Data Terms immediately.
  - Typing `LANG` in `DATA_TERMS` or `DYNAMIC_QUESTION` allows optional manual language selection (`en`, `sw`, `fr`, `rw`).
- In `DYNAMIC_QUESTION` for `cascade` and in `/backend/app/routers/submission_router.py`:
  - Replace hardcoded `BoundaryLevel.WARD` (`level == 4`) validation with dynamic leaf-node validation (`not has_child_boundaries(db, str(boundary.id))` and `boundary.level >= 2`) so 3-level and 4-level hierarchies are both accepted.
  - Keep `session.location` (`VARCHAR(255)`) strictly for the `|`-delimited ancestor UUID path, and store fuzzy search state (`mode: "FUZZY_PROMPT" | "FUZZY_PICK"`, `parent_id`, `candidates`) exclusively in `session.answers["_loc_search"]` (`JSONB`). `_save_report()` and `_build_whatsapp_summary()` ignore any `"_"`-prefixed internal keys in `session.answers`.
  - Handles `"0"` in `FUZZY_PICK` to re-enter text search.
- Extend `/backend/app/services/translation.py` with `BOT_MESSAGES` across `en`, `sw`, `fr`, `rw` (all consent, terms, location prompts, fuzzy prompts, confirmation, error, and thank-you strings).

#### Multi-Kobo Ingestion, Portal Filtering & Export (`/backend/app/services/kobo.py`, `/backend/app/services/form_export.py`, `/backend/app/services/option_resolver.py`, `/backend/app/routers/form_router.py`, `/backend/app/routers/form_export_router.py`, `/backend/app/routers/spatial_router.py`)
- **`GET / POST / PATCH / DELETE /api/v1/forms/{form_id}/kobo-sources`**:
  - Admin-only (`RoleChecker(["Admin"])`) CRUD endpoints to attach/update/remove multiple Kobo Asset IDs (`country`, `basin_id`, `label`, `field_map`, `is_active`) on a single Master Form.
- **Sync Worker (`kobo.py`)**:
  - Match `FormKoboSource.kobo_asset_id == uid` (where `is_active == True`) and `Form.kobo_asset_id == uid` **before** `_apply_env_filter(form_name)`; only invoke `_apply_env_filter` when falling back to name matching.
  - Apply `source.field_map` (if defined) onto a shallow copy of the Kobo submission payload before question mapping so country-specific column aliases map cleanly to Master Form `question.name`.
  - When `selected_site_id` is resolved (or `source.country` is set), prefer matching sites within `source.country` if ambiguous.
  - For `FormType.CITIZEN_SCIENTIST` (`type == 2`), raise a validation error (routing to `DeadLetter`) if `site_id` cannot be resolved rather than falling back to `default_basin` (`MARA`). Otherwise prefer `source.basin_id` before any fallback.
- **Brief Submission Country & Reference Filtering (`option_resolver.py`, `schemas/submission.py`, `spatial_router.py`)**:
  - Add `reported_country: Optional[str]` on brief submission responses (resolved from `SpatialBoundary.country` of `location_id` or `Site.country`) so the Portal `Country` filter scopes both sites and pollution reports.
  - Add optional `?basin=&country=` query params on `/api/v1/reference/sub-counties` and `/api/v1/reference/sub-counties/{parent_id}`.
- **Country-Filtered Export (`form_export.py` & `form_export_router.py`)**:
  - Add `"rw": "Kinyarwanda (rw)"` to `language_map`.
  - `GET /api/v1/forms/{form_id}/export/xlsform?country=Burundi&basin=KAGERA&default_lang=fr`
  - `GET /api/v1/reference/spatial-cascade/csv?country=Burundi&basin=KAGERA`
  - Normalizes `country` via `normalize_country_name()` and filters exported `basin`, `region`/`district`/`subcounty`, `wetland`/`river`, and `site` rows to the requested `basin` and `country`.

#### Spatial Schemas (`/backend/app/schemas/spatial.py`)
- Expose `country: str | None` and `basin_code: str | None` on `Site` response schema; expose `waterbody_type: str` on `Wetland` response schema and support `Geometry` types in `WetlandBase.validate_geom` (`Polygon`, `MultiPolygon`, `LineString`, `MultiLineString`).

---

## 5. Frontend Implementation

### 5.1 Dynamic Multi-Basin Portal & Country Filter
**Files**: `/frontend/src/app/page.tsx`, `/frontend/src/components/ui/map-filter.tsx`, `/frontend/src/lib/api.ts`, `/frontend/src/messages/en.json`, `/frontend/src/messages/sw.json`

- Replace all 6 hardcoded `MARA` vs. `SIO` conditional checks in `/frontend/src/app/page.tsx` with dynamic basin resolution:
  - Filter `sites` by `site.basin_code === selectedBasin` (falling back to code prefix only if `basin_code` is absent).
  - Resolve waterbody & ward GeoJSON paths dynamically from basin slug (e.g. `kagera-waterbodies.geojson` / `kagera-wards.geojson`, preserving `mara-*` and `sio-*` filenames).
  - Compute `mapCenter` and `mapZoom` dynamically from the active basin's GeoJSON bounds/centroid instead of hardcoded `[lat, lng]`.
  - Use `site.country` directly from backend API without hardcoded `SIO`/`MARA` ternary fallbacks.
- Add **Country Filter** dropdown in `/frontend/src/components/ui/map-filter.tsx` (`All Countries` + distinct countries present in the active basin's sites/boundaries, e.g., `Burundi`, `Tanzania`, `Rwanda` for Kagera) and apply it to both map markers/ward layers and the left sidebar list.
- Label waterbodies as **"Rivers"** in basin filters/drawers when the selected basin's waterbodies have `waterbody_type === "RIVER"`.

### 5.2 Admin Sites & Multi-Kobo Master Form UI
**Files**: `/frontend/src/app/admin/resources/sites/page.tsx`, `/frontend/src/app/admin/resources/forms/page.tsx`

- **`/frontend/src/app/admin/resources/sites/page.tsx`**:
  - Expand Country dropdown options to include `Burundi`, `Kenya`, `Rwanda`, `Tanzania`, `Uganda` with distinct country badge styles.
- **`/frontend/src/app/admin/resources/forms/page.tsx`**:
  - Add **"Kobo Sources"** management modal on each form row to view/add/edit/delete linked `kobo_asset_id` entries (`country`, `label`, optional `field_map` JSON, `is_active`).
  - Add country-scoped download actions for **Export XLSForm** and **Download Spatial Cascade CSV** (`All` or filtered by `Burundi (FR)`, `Tanzania (SW)`, `Rwanda (RW)`).

---

## 6. Verification & Testing

### 6.1 Automated Tests (Run Inside Docker)
```bash
# Backend lint & full pytest suite (enforce >= 80% coverage)
./dc.sh exec backend flake8
./dc.sh exec backend tests

# Targeted Wave 1 test suites
./dc.sh exec backend python -m pytest tests/test_whatsapp_webhook.py tests/test_kobo.py tests/test_kobo_sync.py tests/test_form_export.py tests/test_spatial.py -v

# Frontend lint, prettier, and Vitest suite
./dc.sh exec frontend sh test.sh
```

### 6.2 Manual Verification Steps
1. Simulate Twilio `POST /api/v1/whatsapp/webhook` payloads for 3 different `To` numbers (`Burundi`, `Tanzania`, `Rwanda`): verify auto-language skip (`fr`, `sw`, `rw`), Level 1–2 numbered lists, `> 10` threshold switch to fuzzy text search, and `Datapoint` creation with correct `basin_id` and `From` reply number.
2. Link 3 mock `kobo_asset_id`s to 1 Master Form in `/admin/resources/forms`, run Kobo sync, and verify all submissions ingest under the same `form_id` with independent `SyncWatermark` rows.
3. Export XLSForm & `spatial_cascade.csv` with `?country=Burundi&basin=KAGERA&default_lang=fr` and inspect generated Excel/CSV rows.
4. Open `/` in browser, switch to `Kagera Basin`, verify all 3 countries render, and test the `Country` filter dropdown.

---

## 7. Vibe Coding Estimation ⏱️

> Executed in two waves so core platform capabilities (**Wave 1**) ship immediately while waiting for Joy's GeoJSON & cascade assets (**Wave 2**). No single task exceeds 4 hours.
- **Confidence Level**: High (Wave 1) / Medium (Wave 2 — depends on Joy's GeoJSON/cascade schema & River question confirmation)
- **Dependencies**: Asana spatial assets (`1221223347480800`), Master Form River questions confirmation, Rwanda WA language confirmation.

### Wave 1 — Platform Readiness & Core Multi-Country Engine (Ready Now)

| Task ID | Component & Description | Vibe Coding (Dev) | Automated Testing | QA & Review | Total Est. Time | Priority |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **TASK-01** | **DB Schema & Migrations**: `sites.country`, `spatial_boundaries.country`, `wetlands.waterbody_type` + generic `GEOMETRY`, `form_kobo_sources` table, `whatsapp_sessions.channel_number` & `country` | 40m | 25m | 15m | **80m (1.3h)** | Must Have |
| **TASK-02** | **Kobo 3-to-1 Master Form Engine**: `FormKoboSource` CRUD API (`/forms/{id}/kobo-sources`), seeder support, `kobo.py` multi-asset sync + `field_map`, and country/basin-filtered XLSForm & Cascade CSV export | 50m | 35m | 20m | **105m (1.75h)** | Must Have |
| **TASK-03** | **Multi-Number WA Routing & Auto-Language**: `WHATSAPP_CHANNELS_JSON` config, `(phone, channel)` session isolation, dynamic `From` reply number, auto-language skip to `DATA_TERMS` + `LANG` keyword | 45m | 30m | 15m | **90m (1.5h)** | Must Have |
| **TASK-04** | **Multilingual Bot & XLSForm Pack (`fr`, `sw`, `rw`)**: Extract WA bot prompts into `translation.py` (`en`, `sw`, `fr`, `rw`) + add `rw` (`Kinyarwanda (rw)`) to `form_export.py` | 35m | 20m | 15m | **70m (1.2h)** | Must Have |
| **TASK-05** | **Smart WA Location Engine (List vs. Fuzzy)**: `resolve_location_input_mode()` (`<=10` list vs `>10` fuzzy), accent-insensitive subtree `fuzzy_search_leaf_boundaries()`, and Top-5 pick UX in `whatsapp_service.py` | 50m | 40m | 20m | **110m (1.8h)** | Must Have |
| **TASK-06** | **Frontend Dynamic Multi-Basin, Country Filter & Admin UI**: Remove hardcoded `MARA`/`SIO` ternaries in `page.tsx`, add `Country` filter, dynamic `"Rivers"` label, Site country options, and Admin Kobo Sources modal | 60m | 35m | 20m | **115m (1.9h)** | Must Have |

### Wave 2 — Kagera Spatial Assets, Master Form Seeding & E2E (Upon Joy's Delivery)

| Task ID | Component & Description | Vibe Coding (Dev) | Automated Testing | QA & Review | Total Est. Time | Priority |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **TASK-07** | **Ingest Kagera GeoJSON & 3-Country Cascade**: Import basin, rivers, sites (BI/TZ/RW), and admin cascade boundaries into `spatial_seeder_helper.py` & `/frontend/public/spatial/` | 40m | 20m | 15m | **75m (1.25h)** | Must Have |
| **TASK-08** | **Seed Kagera Master Form & 3 Country Kobo Exports**: Finalize Master Form Kagera JSON (after `NEED_FURTHER_DISCUSSION` with Joy), export 3 country XLSForms + cascades, and bind 3 `kobo_asset_id`s | 40m | 25m | 15m | **80m (1.3h)** | Must Have |
| **TASK-09** | **E2E Multi-Country Verification & Doc Sync**: End-to-end simulation of 3 WA numbers (BI/TZ/RW), 3-to-1 Kobo sync, portal multi-country verification, and LLD/architecture map alignment | 25m | 35m | 15m | **75m (1.25h)** | Must Have |
