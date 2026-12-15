from typing import List, Optional
import uuid
from sqlalchemy.orm import Session
from app.models.submission import Datapoint
from app.models.form import Option
from app.models.spatial import SpatialBoundary, Site, Wetland, Basin


def is_valid_uuid(val) -> bool:
    try:
        uuid.UUID(str(val))
        return True
    except (ValueError, TypeError):
        return False


def populate_answers_option_labels(
    datapoints: List[Datapoint], db: Session
) -> None:
    """
    Batch resolves option IDs and cascade boundary UUIDs
    to human-readable labels.
    """
    all_boundary_ids = []
    answers_to_resolve = []
    question_ids = []

    for dp in datapoints:
        for ans in dp.answers:
            if ans.question and ans.question.type in (
                "option",
                "multiple_option",
                "cascade",
            ):
                answers_to_resolve.append(ans)
                question_ids.append(ans.question_id)
                if ans.options and isinstance(ans.options, list):
                    for opt_val in ans.options:
                        if is_valid_uuid(opt_val):
                            all_boundary_ids.append(opt_val)
                elif ans.name and is_valid_uuid(ans.name):
                    all_boundary_ids.append(ans.name)

    if not answers_to_resolve and not all_boundary_ids:
        return

    # Helper map for parent chain lookup
    boundary_db_map = {}
    if all_boundary_ids:
        boundaries = (
            db.query(SpatialBoundary)
            .filter(SpatialBoundary.id.in_(all_boundary_ids))
            .all()
        )
        for b in boundaries:
            boundary_db_map[str(b.id)] = b
            boundary_db_map[b.id] = b

        # Expand legacy single-UUID or partial options to full chain
        for ans in answers_to_resolve:
            if ans.question and ans.question.type == "cascade":
                if ans.options and len(ans.options) < 3:
                    leaf_id = ans.options[-1]
                    b = boundary_db_map.get(
                        str(leaf_id)
                    ) or boundary_db_map.get(leaf_id)
                    if not b:
                        b = (
                            db.query(SpatialBoundary)
                            .filter(SpatialBoundary.id == leaf_id)
                            .first()
                        )
                    if b:
                        chain = []
                        curr = b
                        while curr:
                            chain.insert(0, str(curr.id))
                            if str(curr.id) not in boundary_db_map:
                                boundary_db_map[str(curr.id)] = curr
                                boundary_db_map[curr.id] = curr
                                if str(curr.id) not in all_boundary_ids:
                                    all_boundary_ids.append(str(curr.id))
                            curr = curr.parent
                        ans.options = chain

    label_map = {}

    # Query Options scoped by question IDs
    if question_ids:
        options = (
            db.query(Option).filter(Option.question_id.in_(question_ids)).all()
        )
        for opt in options:
            label_map[(opt.question_id, opt.id)] = opt.label
            if opt.value:
                label_map[(opt.question_id, str(opt.value))] = opt.label
                try:
                    label_map[(opt.question_id, int(opt.value))] = opt.label
                except (ValueError, TypeError):
                    pass

    # Query Spatial Boundaries, Sites, Wetlands, Basins
    if all_boundary_ids:
        boundaries = (
            db.query(SpatialBoundary)
            .filter(SpatialBoundary.id.in_(all_boundary_ids))
            .all()
        )
        for b in boundaries:
            label_map[str(b.id)] = b.name
            label_map[b.id] = b.name

        sites = db.query(Site).filter(Site.id.in_(all_boundary_ids)).all()
        for s in sites:
            label_map[str(s.id)] = s.name
            label_map[s.id] = s.name

        wetlands = (
            db.query(Wetland).filter(Wetland.id.in_(all_boundary_ids)).all()
        )
        for w in wetlands:
            label_map[str(w.id)] = w.name
            label_map[w.id] = w.name

        basins = db.query(Basin).filter(Basin.id.in_(all_boundary_ids)).all()
        for ba in basins:
            label_map[str(ba.id)] = ba.name
            label_map[ba.id] = ba.name

    for ans in answers_to_resolve:
        # Check if options are present
        if (
            ans.options
            and isinstance(ans.options, list)
            and len(ans.options) > 0
        ):
            resolved = []
            q_id = ans.question_id
            flat_options = []
            for val in ans.options:
                val_str = str(val).strip()
                has_direct_match = (
                    (q_id, val_str) in label_map
                    or (q_id, val) in label_map
                    or is_valid_uuid(val_str)
                )
                if not has_direct_match and " " in val_str:
                    flat_options.extend(
                        x.strip() for x in val_str.split(" ") if x.strip()
                    )
                else:
                    flat_options.append(val_str)

            for val in flat_options:
                if is_valid_uuid(val):
                    if val in label_map:
                        resolved.append(label_map[val])
                    elif str(val) in label_map:
                        resolved.append(label_map[str(val)])
                    else:
                        resolved.append(str(val))
                else:
                    try:
                        int_val = int(val)
                    except (ValueError, TypeError):
                        int_val = None

                    if int_val is not None and (q_id, int_val) in label_map:
                        resolved.append(label_map[(q_id, int_val)])
                    elif (q_id, val) in label_map:
                        resolved.append(label_map[(q_id, val)])
                    elif (q_id, str(val)) in label_map:
                        resolved.append(label_map[(q_id, str(val))])
                    else:
                        resolved.append(str(val))

            if (
                ans.question
                and ans.question.type == "cascade"
                and len(resolved) > 0
            ):
                ans._resolved_value = resolved[-1]
            else:
                if ans.name:
                    resolved = [
                        (
                            f"Other: {ans.name}"
                            if r.lower()
                            in ("other", "others", "_other", "_others")
                            else r
                        )
                        for r in resolved
                    ]
                ans._resolved_value = ", ".join(resolved)
        elif ans.name:
            val_str = str(ans.name).strip()
            if is_valid_uuid(val_str):
                if val_str in label_map:
                    ans._resolved_value = label_map[val_str]
                elif ans.name in label_map:
                    ans._resolved_value = label_map[ans.name]
                else:
                    ans._resolved_value = val_str
            else:
                ans._resolved_value = ans.name
        else:
            ans._resolved_value = None

        # Fallback to Datapoint spatial hierarchy if cascade question empty
        if not getattr(ans, "_resolved_value", None) and ans.question:
            q_name = getattr(ans.question, "name", "")
            dp_parent = getattr(ans, "datapoint", None)
            if dp_parent:
                if (
                    q_name in ("site", "site_id", "site_code")
                    and dp_parent.site
                ):
                    ans._resolved_value = dp_parent.site.name
                elif (
                    q_name in ("wetland", "wetland_id", "wetland_code")
                    and dp_parent.wetland
                ):
                    ans._resolved_value = dp_parent.wetland.name
                elif (
                    q_name in ("basin", "basin_id", "basin_code")
                    and dp_parent.basin
                ):
                    ans._resolved_value = dp_parent.basin.name


def resolve_datapoint_brief_attributes(
    datapoint: Datapoint, db: Session, brief: bool = False
):
    """
    Resolves top-level image_url, incident_type_name, incident_type_id, and
    reported_location attributes from answers for a datapoint.
    """
    from app.models.form import Question, Option
    from app.models.spatial import SpatialBoundary
    from app.models.submission import Answer
    from app.services.storage import StorageService
    import uuid
    from sqlalchemy import or_

    image_url = None
    incident_type_name = None
    incident_type_id = None
    reported_location = None

    if brief:
        # Resolve image
        img_ans = (
            db.query(Answer)
            .filter(
                Answer.datapoint_id == datapoint.id,
                or_(
                    Answer.name.ilike("%.jpg"),
                    Answer.name.ilike("%.jpeg"),
                    Answer.name.ilike("%.png"),
                    Answer.name.ilike("%.webp"),
                    Answer.name.ilike("%.gif"),
                    Answer.name.ilike("%.mp4"),
                    Answer.name.ilike("media/%"),
                    Answer.name.ilike("webforms/%"),
                ),
            )
            .first()
        )
        if img_ans:
            try:
                image_url = StorageService().generate_read_signed_url(
                    img_ans.name
                )
            except Exception:
                image_url = img_ans.name

        # Resolve incident type dynamically by matching question name
        type_ans = (
            db.query(Answer)
            .join(Question, Answer.question_id == Question.id)
            .filter(
                Answer.datapoint_id == datapoint.id,
                Question.name == "incident_type",
            )
            .first()
        )
        if type_ans and type_ans.options:
            incident_type_id = type_ans.options[0]
            try:
                opt_val_int = int(type_ans.options[0])
            except (ValueError, TypeError):
                opt_val_int = -9999

            opt = (
                db.query(Option)
                .filter(
                    Option.question_id == type_ans.question_id,
                    or_(
                        Option.id == opt_val_int,
                        Option.value == str(type_ans.options[0]),
                    ),
                )
                .first()
            )
            if opt:
                incident_type_name = opt.label

        # Resolve reported location
        loc_ans = (
            db.query(Answer)
            .join(Question, Answer.question_id == Question.id)
            .filter(
                Answer.datapoint_id == datapoint.id,
                Question.name == "location_id",
            )
            .first()
        )
        if loc_ans:
            if loc_ans.options:
                loc_val = loc_ans.options[-1]
                # Check if UUID
                try:
                    uuid.UUID(str(loc_val))
                    is_uuid = True
                except (ValueError, TypeError):
                    is_uuid = False

                if is_uuid:
                    sb = (
                        db.query(SpatialBoundary)
                        .filter(SpatialBoundary.id == loc_val)
                        .first()
                    )
                    if sb:
                        reported_location = sb.name
                else:
                    reported_location = str(loc_val)
            else:
                reported_location = loc_ans.name
    else:
        for ans in datapoint.answers:
            if ans.read_url:
                image_url = ans.read_url
            if (
                ans.question and ans.question.name == "incident_type"
            ) or ans.name == "incident_type":
                incident_type_name = (
                    getattr(ans, "_resolved_value", None) or ans.value
                )
                if ans.options:
                    incident_type_id = ans.options[0]
            if (
                ans.question and ans.question.name == "location_id"
            ) or ans.name == "location_id":
                reported_location = getattr(ans, "_resolved_value", None)
                if not reported_location:
                    if ans.options:
                        loc_val = ans.options[-1]
                        try:
                            uuid.UUID(str(loc_val))
                            is_uuid = True
                        except (ValueError, TypeError):
                            is_uuid = False

                        if is_uuid:
                            sb = (
                                db.query(SpatialBoundary)
                                .filter(SpatialBoundary.id == loc_val)
                                .first()
                            )
                            if sb:
                                reported_location = sb.name
                        else:
                            reported_location = str(loc_val)
                    else:
                        reported_location = ans.name or ans.value

    return image_url, incident_type_name, incident_type_id, reported_location


def resolve_datapoints_countries(
    datapoints: List[Datapoint], db: Session
) -> dict[int, Optional[str]]:
    """Batch-resolve canonical country for datapoints in at most 2 queries."""
    import uuid
    from app.models.form import Question
    from app.models.spatial import SpatialBoundary
    from app.models.submission import Answer

    result: dict[int, Optional[str]] = {}
    need_loc_ids: List[int] = []
    for dp in datapoints:
        if dp.site and dp.site.country:
            result[dp.id] = dp.site.country
        else:
            need_loc_ids.append(dp.id)

    if not need_loc_ids:
        return result

    loc_rows = (
        db.query(Answer.datapoint_id, Answer.options)
        .join(Question, Answer.question_id == Question.id)
        .filter(
            Answer.datapoint_id.in_(need_loc_ids),
            Question.name == "location_id",
        )
        .all()
    )
    dp_to_sb_id: dict[int, str] = {}
    for dp_id, opts in loc_rows:
        if opts:
            loc_val = str(opts[-1])
            try:
                uuid.UUID(loc_val)
                dp_to_sb_id[dp_id] = loc_val
            except (ValueError, TypeError):
                pass

    if not dp_to_sb_id:
        return result

    sb_rows = (
        db.query(SpatialBoundary.id, SpatialBoundary.country)
        .filter(SpatialBoundary.id.in_(list(set(dp_to_sb_id.values()))))
        .all()
    )
    sb_country_map = {str(sb_id): country for sb_id, country in sb_rows}
    for dp_id, sb_id in dp_to_sb_id.items():
        if sb_country_map.get(sb_id):
            result[dp_id] = sb_country_map[sb_id]

    return result


def resolve_datapoint_country(
    datapoint: Datapoint, db: Session
) -> Optional[str]:
    """Resolve canonical country for a datapoint from site or location_id."""
    return resolve_datapoints_countries([datapoint], db).get(datapoint.id)
