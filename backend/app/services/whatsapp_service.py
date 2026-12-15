"""WhatsApp conversation state machine service.

State flow:
    CONSENT -> INCIDENT_SELECT -> MEDIA_UPLOAD -> LOCATION_SELECT -> DONE

Each incoming message is dispatched here after signature verification.
The service manages session state via the whatsapp_sessions table and
persists completed reports as Datapoint/Answer records, mirroring the
USSD router logic.
"""

import uuid  # noqa: F401
import logging
import httpx
import asyncio
import time

from typing import Any, AsyncIterator, Dict, List, Optional


from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.whatsapp_session import WhatsAppSession
from app.models.form import (
    Form,
    Question,
    QuestionGroup,
    Option,
    FormNames,
    FormType,
    QuestionType,
)
from app.models.submission import Datapoint, Answer, SubmissionStatus
from app.services.translation import get_bot_message
from app.models.spatial import SpatialBoundary
from app.models.citizen import Citizen
from app.services.storage import StorageService, build_blob_path
from app.services.form_engine import is_question_active

from app.services.spatial_service import (
    advance_through_single_children,
    fuzzy_search_leaf_boundaries,
    get_boundary_by_id,
    get_child_boundaries,
    get_root_boundaries,
    resolve_location_input_mode,
)


logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Twilio API helpers
# ---------------------------------------------------------------------------


_last_send_times: Dict[str, float] = {}
_send_locks: Dict[str, asyncio.Lock] = {}


async def _send_message(
    phone: str, text: str, from_number: Optional[str] = None
) -> None:
    """Send a text message via the Twilio WhatsApp Business API."""
    from app.dependencies.whatsapp_config import (
        get_whatsapp_config,
        normalize_wa_number,
    )

    config = get_whatsapp_config()
    url = (
        f"https://api.twilio.com/2010-04-01/Accounts/"
        f"{config.account_sid}/Messages.json"
    )

    to_number = (
        f"whatsapp:{phone}" if not phone.startswith("whatsapp:") else phone
    )
    sender_number = normalize_wa_number(from_number or config.from_number)

    payload = {
        "To": to_number,
        "From": sender_number,
        "Body": text,
    }

    lock = _send_locks.setdefault(sender_number, asyncio.Lock())
    async with lock:
        now = time.time()
        last_time = _last_send_times.get(sender_number, 0.0)
        elapsed = now - last_time
        if elapsed < 1.0:
            await asyncio.sleep(1.0 - elapsed)

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    url,
                    data=payload,
                    auth=(config.account_sid, config.auth_token),
                )
                if resp.status_code == 429:
                    logger.warning(
                        "Twilio API rate limited (429) for %s — dropping message",  # noqa
                        phone,
                    )
                    return
                resp.raise_for_status()
        finally:
            _last_send_times[sender_number] = time.time()


async def _get_media_url(media_id: str) -> str:
    """Resolve Twilio media_id (which is already the full URL)."""
    return media_id


async def _iter_media_chunks(
    media_url: str, chunk_size: int = 1024 * 1024
) -> AsyncIterator[bytes]:
    """Stream binary chunks from Twilio's media URL."""
    import re
    from app.dependencies.whatsapp_config import get_whatsapp_config

    config = get_whatsapp_config()

    # Extract Account SID from the media URL path (e.g. /Accounts/AC.../)
    match = re.search(r"/Accounts/(AC[a-f0-9A-F]{32})/", media_url)
    account_sid = match.group(1) if match else config.account_sid

    async with httpx.AsyncClient(timeout=120) as client:
        async with client.stream(
            "GET",
            media_url,
            auth=(account_sid, config.auth_token),
            follow_redirects=True,
        ) as resp:
            resp.raise_for_status()
            async for chunk in resp.aiter_bytes(chunk_size):
                yield chunk


# ---------------------------------------------------------------------------
# Payload parsing helpers
# ---------------------------------------------------------------------------


def _extract_message(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return the structured message dict from a Twilio webhook payload."""
    body = payload.get("Body", "")
    num_media = int(payload.get("NumMedia", "0"))

    if num_media > 0:
        mime_type = payload.get("MediaContentType0", "image/jpeg")
        if mime_type.startswith("image"):
            msg_type = "image"
        elif mime_type.startswith("video"):
            msg_type = "video"
        else:
            msg_type = "document"

        media_url = payload.get("MediaUrl0")
        return {
            "type": msg_type,
            "text": {"body": ""},
            "mime_type": mime_type,
            "image": {"id": media_url, "mime_type": mime_type},
            "video": {"id": media_url, "mime_type": mime_type},
            "document": {"id": media_url, "mime_type": mime_type},
        }

    return {
        "type": "text",
        "text": {"body": body},
    }


def _sender_phone(payload: Dict[str, Any]) -> Optional[str]:
    raw_from = payload.get("From", "")
    if raw_from.startswith("whatsapp:"):
        return raw_from.replace("whatsapp:", "")
    return raw_from if raw_from else None


def _receiver_channel(payload: Dict[str, Any]) -> Optional[str]:
    raw_to = payload.get("To", "")
    return raw_to.strip() if raw_to else None


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------


def _get_or_create_session(
    db: Session,
    phone: str,
    channel_number: Optional[str] = None,
    country: Optional[str] = None,
    default_language: str = "en",
    initial_state: str = "CONSENT",
) -> tuple[WhatsAppSession, bool]:
    query = db.query(WhatsAppSession).filter(
        WhatsAppSession.phone_number == phone
    )
    if channel_number is not None:
        session = query.filter(
            WhatsAppSession.channel_number == channel_number
        ).first()
        if not session:
            # Adopt legacy/test sessions created without channel_number
            session = query.filter(
                WhatsAppSession.channel_number.is_(None)
            ).first()
            if session:
                session.channel_number = channel_number
                if country and not session.country:
                    session.country = country
    else:
        session = query.first()
    created = False
    if not session:
        session = WhatsAppSession(
            phone_number=phone,
            channel_number=channel_number,
            country=country,
            language=default_language,
            state=initial_state,
        )
        db.add(session)
        db.flush()
        created = True
    return session, created


def _fetch_subcounties(
    db: Session, country: Optional[str] = None
) -> List[SpatialBoundary]:
    return get_root_boundaries(db, country=country)


def _format_terms_message(lang: str) -> str:
    return get_bot_message("terms_prompt", lang)


def _format_location_menu(
    subcounties: List[SpatialBoundary], lang: str
) -> str:
    menu_lines = []
    current_parent_id = None
    for i, sc in enumerate(subcounties, 1):
        if sc.parent_id != current_parent_id:
            current_parent_id = sc.parent_id
            parent = sc.parent
            if parent:
                if menu_lines:
                    menu_lines.append("")
                region_lbl = get_bot_message("region_label", lang)
                menu_lines.append(f"{parent.name} ({region_lbl}):")
        menu_lines.append(f"  {i}: {sc.name}")
    return "\n".join(menu_lines)


def _get_next_active_question(
    questions: List[Question],
    answers: Dict[str, Any],
    current_q_id: Optional[int],
) -> Optional[Question]:
    """
    Find the next question in list that is active, starting after current_q_id.
    """
    start_checking = False if current_q_id else True
    for q in questions:
        if not start_checking:
            if q.id == current_q_id:
                start_checking = True
            continue
        # Skip image/attachment type
        # if it's not WhatsApp but here it is WhatsApp so it is fine
        if is_question_active(q, answers):
            return q
    return None


def _save_report(
    db: Session,
    phone: str,
    session: WhatsAppSession,
    answers: Dict[str, Any],
    active_questions: List[Question],
) -> None:
    """Persist a completed WhatsApp report as a Datapoint + Answers."""
    from geoalchemy2.shape import to_shape

    form = (
        db.query(Form)
        .filter(
            or_(
                Form.name == FormNames.POLLUTION_REPORTING,
                Form.type == FormType.CITIZEN_REPORTER.value,
            )
        )
        .first()
    )
    if not form:
        logger.error("Pollution reporting form not found; aborting save.")
        return

    q_location = (
        db.query(Question)
        .filter(Question.form_id == form.id, Question.name == "location_id")
        .first()
    )

    selected_sc = None
    if q_location and str(q_location.id) in answers:
        loc_val = answers[str(q_location.id)]
        selected_sc = (
            db.query(SpatialBoundary)
            .filter(SpatialBoundary.id == loc_val)
            .first()
        )

    citizen = db.query(Citizen).filter(Citizen.phone_number == phone).first()

    dp = Datapoint(
        uuid=uuid.uuid4(),
        form_id=form.id,
        published_version_id=form.active_version_id,
        submitter=f"wa-{phone}",
        status=SubmissionStatus.PENDING,
        name=f"wa-{phone}",
    )

    if citizen:
        from app.models.spatial import Site

        site = db.query(Site).filter(Site.id == citizen.site_id).first()
        if site:
            dp.site_id = citizen.site_id
            pt = to_shape(site.geom)
            dp.geo = {"type": "Point", "coordinates": [pt.x, pt.y]}
        elif selected_sc:
            dp.basin_id = selected_sc.basin_id
            centroid_geom = selected_sc.centroid_geom
            curr_parent = selected_sc.parent
            while not centroid_geom and curr_parent:
                centroid_geom = curr_parent.centroid_geom
                curr_parent = curr_parent.parent

            if centroid_geom:
                pt = to_shape(centroid_geom)
                dp.geo = {"type": "Point", "coordinates": [pt.x, pt.y]}
            else:
                dp.geo = None
    elif selected_sc:
        dp.basin_id = selected_sc.basin_id
        centroid_geom = selected_sc.centroid_geom
        curr_parent = selected_sc.parent
        while not centroid_geom and curr_parent:
            centroid_geom = curr_parent.centroid_geom
            curr_parent = curr_parent.parent

        if centroid_geom:
            pt = to_shape(centroid_geom)
            dp.geo = {"type": "Point", "coordinates": [pt.x, pt.y]}
        else:
            dp.geo = None

    db.add(dp)
    db.flush()

    # Save answers dynamically
    for q in active_questions:
        ans_val = answers.get(str(q.id))
        if ans_val is not None and ans_val not in ("UPLOAD_FAILED", "SKIPPED"):
            name = None
            value = None
            option = None

            if q.type in (
                QuestionType.geo,
                QuestionType.option,
                QuestionType.multiple_option,
            ):
                option = (
                    ans_val if isinstance(ans_val, list) else [str(ans_val)]
                )
            elif q.type in (
                QuestionType.input,
                QuestionType.text,
                QuestionType.image,
                QuestionType.date,
                QuestionType.autofield,
                QuestionType.attachment,
                QuestionType.signature,
            ):
                name = str(ans_val)
            elif q.type == QuestionType.cascade:
                boundary = (
                    db.query(SpatialBoundary)
                    .filter(SpatialBoundary.id == ans_val)
                    .first()
                )
                if boundary:
                    name = boundary.name
                    chain = []
                    curr = boundary
                    while curr:
                        chain.insert(0, str(curr.id))
                        curr = curr.parent
                    option = chain
                else:
                    name = str(ans_val)
                    option = [str(ans_val)]
            else:
                # Fallback or numeric types
                try:
                    value = float(ans_val)
                except (ValueError, TypeError):
                    name = str(ans_val)

            ans = Answer(
                datapoint_id=dp.id,
                question_id=q.id,
                name=name,
                options=option,
                value=value,
                index=(
                    1
                    if q.type in (QuestionType.image, QuestionType.attachment)
                    else None
                ),
            )
            db.add(ans)

    db.commit()


def _build_whatsapp_summary(
    db: Session,
    active_questions: List[Question],
    answers: Dict[str, Any],
    lang: str,
) -> str:
    from app.services.translation import get_translation

    lines = []
    for q in active_questions:
        val = answers.get(str(q.id))
        if val is None:
            continue
        q_label = get_translation(q.translations, lang, q.label)
        if q.type in ("image", "attachment"):
            val_label = get_bot_message("media_uploaded", lang)
            if val == "UPLOAD_FAILED":
                val_label = get_bot_message("media_failed", lang)
            elif val == "SKIPPED":
                val_label = get_bot_message("media_skipped", lang)
        elif q.type == "option":
            opt = (
                db.query(Option)
                .filter(Option.question_id == q.id, Option.value == str(val))
                .first()
            )
            val_label = (
                get_translation(opt.translations, lang, opt.label)
                if opt
                else str(val)
            )
        elif q.type == "cascade":
            sb = (
                db.query(SpatialBoundary)
                .filter(SpatialBoundary.id == str(val))
                .first()
            )
            val_label = sb.name if sb else str(val)
        else:
            if val == "SKIPPED":
                val_label = get_bot_message("media_skipped", lang)
            elif not val:
                val_label = get_bot_message("none_value", lang)
            else:
                val_label = str(val)

        lines.append(f"• *{q_label}*: {val_label}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------


async def process_whatsapp_message(payload: Dict[str, Any]) -> None:
    """Route an inbound Meta webhook payload through the state machine."""
    # Ignore Twilio status callbacks (e.g. sent, delivered, read, etc.)
    sms_status = payload.get("SmsStatus")
    message_status = payload.get("MessageStatus")
    if (sms_status and sms_status != "received") or (
        message_status and message_status != "received"
    ):
        logger.info(
            "Ignoring Twilio status callback (SmsStatus: %s, MessageStatus: %s)",  # noqa
            sms_status,
            message_status,
        )
        return

    msg = _extract_message(payload)
    phone = _sender_phone(payload)
    if not msg or not phone:
        logger.warning("Skipping webhook: no message or phone found.")
        return

    msg_type = msg.get("type")

    from app.dependencies.whatsapp_config import get_whatsapp_config

    config = get_whatsapp_config()
    channel = config.resolve_channel(_receiver_channel(payload))
    if channel is None:
        logger.warning(
            "Ignoring webhook for unregistered WhatsApp channel: %s",
            _receiver_channel(payload),
        )
        return

    from_num = channel.phone_number

    db: Session = SessionLocal()
    try:
        init_state = (
            "DATA_TERMS"
            if (channel.auto_language and channel.default_language)
            else "CONSENT"
        )
        init_lang = channel.default_language or "en"
        session, is_new = _get_or_create_session(
            db,
            phone,
            channel_number=from_num,
            country=channel.country,
            default_language=init_lang,
            initial_state=init_state,
        )
        state = session.state

        # Fetch form configuration snapshot
        form = (
            db.query(Form)
            .filter(
                or_(
                    Form.name == FormNames.POLLUTION_REPORTING,
                    Form.type == FormType.CITIZEN_REPORTER.value,
                )
            )
            .first()
        )
        if not form:
            logger.error("Pollution reporting form not found; aborting.")
            return

        # Fetch all questions in order of Group Order, then Question Order
        active_questions = (
            db.query(Question)
            .join(
                QuestionGroup,
                Question.question_group_id == QuestionGroup.id,
            )
            .filter(
                Question.form_id == form.id,
                Question.deleted_at.is_(None),
                QuestionGroup.deleted_at.is_(None),
            )
            .order_by(
                QuestionGroup.order.asc().nullslast(),
                Question.order.asc().nullslast(),
            )
            .all()
        )

        from app.services.translation import get_translation

        # Initialize session answers dict
        session_answers = session.answers or {}

        # ------------------------------------------------------------------
        # Auto-language first contact: immediately send Data Terms
        # ------------------------------------------------------------------
        if is_new and state == "DATA_TERMS":
            db.commit()
            terms_msg = _format_terms_message(session.language)
            await _send_message(phone, terms_msg, from_number=from_num)
            return

        # ------------------------------------------------------------------
        # STATE: CONSENT
        # ------------------------------------------------------------------
        if state == "CONSENT":
            text_body = (msg.get("text") or {}).get("body", "").strip()
            welcome_msg = get_bot_message(
                "welcome_lang_menu", session.language or "en"
            )
            if not text_body:
                await _send_message(phone, welcome_msg, from_number=from_num)
                return
            lang_choice_map = {
                "1": "en",
                "2": "sw",
                "3": "fr",
                "4": "rw",
            }
            if text_body in lang_choice_map:
                # Save language preference
                session.language = lang_choice_map[text_body]
                session.state = "DATA_TERMS"
                db.commit()

                terms_msg = _format_terms_message(session.language)
                await _send_message(phone, terms_msg, from_number=from_num)
            else:
                await _send_message(phone, welcome_msg, from_number=from_num)
            return

        # ------------------------------------------------------------------
        # STATE: DATA_TERMS
        # ------------------------------------------------------------------
        if state == "DATA_TERMS":
            text_body = (msg.get("text") or {}).get("body", "").strip()
            if text_body.upper() == "LANG":
                session.state = "CONSENT"
                db.commit()
                welcome_msg = (
                    "Welcome to NBD Wetland Watch \U0001f30a / "
                    "Chagua lugha yako:\n\n"
                    "Reply *1* for English\n"
                    "Reply *2* kwa Kiswahili\n"
                    "Reply *3* pour Français\n"
                    "Reply *4* mu Kinyarwanda"
                )
                await _send_message(phone, welcome_msg, from_number=from_num)
                return
            lang = session.language
            if text_body == "1":
                # Accepted — move to dynamic questions
                session_answers = {}
                session.answers = session_answers

                # Find first active question
                first_q = _get_next_active_question(
                    active_questions, session_answers, None
                )
                if not first_q:
                    thank_msg = get_bot_message("thank_you", lang)
                    await _send_message(phone, thank_msg, from_number=from_num)
                    db.delete(session)
                    db.commit()
                    return

                session.current_question_id = first_q.id
                session.state = "DYNAMIC_QUESTION"
                db.commit()

                # Prompt first question
                await _prompt_question(
                    phone,
                    first_q,
                    lang,
                    db,
                    from_number=from_num,
                    country=session.country,
                )
            elif text_body == "2":
                decline_msg = get_bot_message("terms_declined", lang)
                await _send_message(phone, decline_msg, from_number=from_num)
                db.delete(session)
                db.commit()
            else:
                terms_msg = _format_terms_message(lang)
                await _send_message(phone, terms_msg, from_number=from_num)
            return

        # ------------------------------------------------------------------
        # STATE: DYNAMIC_QUESTION
        # ------------------------------------------------------------------
        if state == "DYNAMIC_QUESTION":
            lang = session.language
            curr_q = (
                db.query(Question)
                .filter(Question.id == session.current_question_id)
                .first()
            )
            if not curr_q:
                logger.error(
                    "Current question ID %s not found in database",
                    session.current_question_id,
                )
                db.delete(session)
                db.commit()
                return

            valid = False
            parsed_val = None

            if curr_q.type == "cascade":
                # Dynamic spatial boundary hierarchy traversal
                # (auto-skip single-child nodes + List vs. Fuzzy)
                text_body = (msg.get("text") or {}).get("body", "").strip()
                loc_search = session_answers.get("_loc_search")

                if isinstance(loc_search, dict):
                    from sqlalchemy.orm.attributes import flag_modified

                    search_mode = loc_search.get("mode")
                    parent_id = str(loc_search.get("parent_id", ""))
                    parent_name = loc_search.get("parent_name", "")

                    if search_mode == "awaiting_pick":
                        candidates = loc_search.get("candidates") or []
                        if text_body == "0":
                            loc_search["mode"] = "awaiting_query"
                            loc_search["candidates"] = []
                            session.answers = session_answers
                            flag_modified(session, "answers")
                            db.commit()
                            await _send_message(
                                phone,
                                get_bot_message(
                                    "fuzzy_prompt", lang, parent=parent_name
                                ),
                                from_number=from_num,
                            )
                            return

                        try:
                            idx = int(text_body) - 1
                            if idx < 0 or idx >= len(candidates):
                                raise ValueError()
                            parsed_val = str(candidates[idx]["id"])
                            session_answers.pop("_loc_search", None)
                            valid = True
                        except (ValueError, TypeError):
                            match_lines = [
                                f"  {i}: {c['name']}"
                                + (f" ({c['parent']})" if c.get("parent") else "")  # noqa: E501
                                for i, c in enumerate(candidates, 1)
                            ]
                            match_lines.append(
                                get_bot_message("fuzzy_retype_option", lang)
                            )
                            pick_msg = get_bot_message(
                                "fuzzy_pick_header",
                                lang,
                                matches="\n".join(match_lines),
                            )
                            await _send_message(
                                phone,
                                get_bot_message(
                                    "invalid_number_prompt",
                                    lang,
                                    menu=pick_msg,
                                ),
                                from_number=from_num,
                            )
                            return
                    else:
                        matches = fuzzy_search_leaf_boundaries(
                            db, parent_id, text_body, limit=5
                        )
                        if not matches:
                            await _send_message(
                                phone,
                                get_bot_message(
                                    "fuzzy_no_match",
                                    lang,
                                    query=text_body[:100],
                                ),
                                from_number=from_num,
                            )
                            return

                        candidates = [
                            {
                                "id": str(m.id),
                                "name": m.name,
                                "parent": m.parent.name if m.parent else "",
                            }
                            for m in matches
                        ]
                        match_lines = [
                            f"  {i}: {c['name']}"
                            + (f" ({c['parent']})" if c.get("parent") else "")
                            for i, c in enumerate(candidates, 1)
                        ]
                        match_lines.append(
                            get_bot_message("fuzzy_retype_option", lang)
                        )
                        loc_search["mode"] = "awaiting_pick"
                        loc_search["candidates"] = candidates
                        session.answers = session_answers
                        flag_modified(session, "answers")
                        db.commit()
                        await _send_message(
                            phone,
                            get_bot_message(
                                "fuzzy_pick_header",
                                lang,
                                matches="\n".join(match_lines),
                            ),
                            from_number=from_num,
                        )
                        return

                if not valid:
                    selected_ids = (
                        session.location.split("|") if session.location else []
                    )

                    if not selected_ids:
                        options = _fetch_subcounties(
                            db, country=session.country
                        )
                        parent_boundary = None
                    else:
                        current_parent_id = selected_ids[-1]
                        parent_boundary = get_boundary_by_id(
                            db, current_parent_id
                        )
                        options = (
                            get_child_boundaries(db, str(parent_boundary.id))
                            if parent_boundary
                            else []
                        )

                    try:
                        idx = int(text_body) - 1
                        if idx < 0 or idx >= len(options):
                            raise ValueError()
                        chosen_boundary = options[idx]
                    except (ValueError, TypeError):
                        if not parent_boundary:
                            menu = _format_location_menu(options, lang)
                            sub_prompt = menu
                        else:
                            menu_lines = [
                                f"  {i}: {o.name}"
                                for i, o in enumerate(options, 1)
                            ]
                            menu = "\n".join(menu_lines)
                            p_name = parent_boundary.name
                            sub_prompt = get_bot_message(
                                "choose_location_under",
                                lang,
                                parent=p_name,
                                menu=menu,
                            )

                        prompt = get_bot_message(
                            "invalid_number_prompt", lang, menu=sub_prompt
                        )
                        await _send_message(
                            phone, prompt, from_number=from_num
                        )
                        return

                    target, skipped_chain, children = (
                        advance_through_single_children(db, chosen_boundary)
                    )

                    if children:
                        new_ids = selected_ids + [
                            str(b.id) for b in skipped_chain
                        ]
                        session.location = "|".join(new_ids)
                        breadcrumb = " > ".join(
                            b.name for b in skipped_chain
                        )
                        threshold = config.wa_location_list_threshold
                        mode = resolve_location_input_mode(
                            target.level, len(children), threshold=threshold
                        )
                        if mode == "FUZZY":
                            from sqlalchemy.orm.attributes import flag_modified

                            session_answers["_loc_search"] = {
                                "mode": "awaiting_query",
                                "parent_id": str(target.id),
                                "parent_name": target.name,
                                "candidates": [],
                            }
                            session.answers = session_answers
                            flag_modified(session, "answers")
                            db.commit()
                            await _send_message(
                                phone,
                                get_bot_message(
                                    "fuzzy_prompt", lang, parent=breadcrumb
                                ),
                                from_number=from_num,
                            )
                            return

                        db.commit()
                        menu_lines = [
                            f"  {i}: {ch.name}"
                            for i, ch in enumerate(children, 1)
                        ]
                        menu = "\n".join(menu_lines)
                        prompt = get_bot_message(
                            "choose_location_under",
                            lang,
                            parent=breadcrumb,
                            menu=menu,
                        )
                        await _send_message(
                            phone, prompt, from_number=from_num
                        )
                        return
                    else:
                        from app.models.spatial import BoundaryLevel

                        if target.level < BoundaryLevel.DISTRICT:
                            err_prompt = get_bot_message(
                                "ward_missing_error",
                                lang,
                                parent=target.name,
                            )
                            await _send_message(
                                phone, err_prompt, from_number=from_num
                            )
                            return

                        parsed_val = str(target.id)
                        valid = True

            elif curr_q.type == "option":
                text_body = (msg.get("text") or {}).get("body", "").strip()
                options = (
                    db.query(Option)
                    .filter(Option.question_id == curr_q.id)
                    .order_by(Option.order.asc())
                    .all()
                )
                try:
                    idx = int(text_body) - 1
                    if idx < 0 or idx >= len(options):
                        raise ValueError()
                    selected_opt = options[idx]
                    parsed_val = selected_opt.value
                    valid = True
                except (ValueError, TypeError):
                    menu = "\n".join(
                        f"{i}: {get_translation(o.translations, lang, o.label)}"  # noqa
                        for i, o in enumerate(options, 1)
                    )
                    prompt = get_bot_message(
                        "invalid_number_prompt", lang, menu=menu
                    )
                    await _send_message(phone, prompt, from_number=from_num)
                    return

            elif curr_q.type in ("image", "attachment"):
                if msg_type in ("image", "video", "document"):
                    media_id = (msg.get(msg_type) or {}).get("id")
                    mime_type = (msg.get(msg_type) or {}).get(
                        "mime_type", "application/octet-stream"
                    )
                    if media_id:
                        ext = mime_type.split("/")[-1].split(";")[0]
                        blob_name = build_blob_path("whatsapp", ext)
                        try:
                            media_url = await _get_media_url(media_id)
                            storage = StorageService()
                            await storage.stream_upload_async(
                                blob_name=blob_name,
                                chunks=_iter_media_chunks(media_url),
                                content_type=mime_type,
                            )
                            parsed_val = blob_name
                            valid = True
                        except Exception as exc:
                            logger.error(
                                "Media upload failed for %s (blob=%s): %s",
                                phone,
                                blob_name,
                                exc,
                                exc_info=True,
                            )
                            parsed_val = "UPLOAD_FAILED"
                            valid = True
                elif msg_type == "text":
                    skip_text = (msg.get("text") or {}).get("body", "").strip()
                    if skip_text.lower() == "skip" or not curr_q.required:
                        parsed_val = "SKIPPED"
                        valid = True
                    else:
                        prompt = get_bot_message("media_or_skip", lang)
                        await _send_message(
                            phone, prompt, from_number=from_num
                        )
                        return
                else:
                    # Unsupported message type (sticker, location, etc.)
                    if not curr_q.required:
                        parsed_val = "SKIPPED"
                        valid = True
                    else:
                        prompt = get_bot_message("media_or_skip", lang)
                        await _send_message(
                            phone, prompt, from_number=from_num
                        )
                        return

            else:
                # Text/number or fallback input types
                text_body = (msg.get("text") or {}).get("body", "").strip()
                if not curr_q.required:
                    if text_body.lower() in ("none", "skip", "-"):
                        parsed_val = "SKIPPED"
                    else:
                        parsed_val = text_body
                    valid = True
                elif text_body:
                    parsed_val = text_body
                    valid = True

            if valid:
                # Save answer in session answers
                session_answers[str(curr_q.id)] = parsed_val
                session.answers = session_answers
                from sqlalchemy.orm.attributes import flag_modified

                flag_modified(session, "answers")
                session.location = None  # Reset temporary cascade state
                db.commit()

                # Get next active question
                next_q = _get_next_active_question(
                    active_questions, session_answers, curr_q.id
                )
                if next_q:
                    session.current_question_id = next_q.id
                    db.commit()
                    await _prompt_question(
                        phone,
                        next_q,
                        lang,
                        db,
                        from_number=from_num,
                        country=session.country,
                    )
                else:
                    # All completed!
                    # Set state to CONFIRMATION and prompt review
                    session.state = "CONFIRMATION"
                    db.commit()

                    summary = _build_whatsapp_summary(
                        db, active_questions, session_answers, lang
                    )
                    confirm_msg = get_bot_message(
                        "review_header", lang, summary=summary
                    )
                    await _send_message(
                        phone, confirm_msg, from_number=from_num
                    )
            return

        # ------------------------------------------------------------------
        # STATE: CONFIRMATION
        # ------------------------------------------------------------------
        if state == "CONFIRMATION":
            lang = session.language
            text_body = (msg.get("text") or {}).get("body", "").strip()

            if text_body == "1":
                _save_report(
                    db, phone, session, session_answers, active_questions
                )
                db.delete(session)
                db.commit()

                thank_msg = get_bot_message("thank_you", lang)
                await _send_message(phone, thank_msg, from_number=from_num)

            elif text_body == "2":
                # Delete any uploaded media before clearing the session answers
                storage = StorageService()
                for q in active_questions:
                    if q.type in ("image", "attachment"):
                        val = session_answers.get(str(q.id))
                        if val and val not in ("UPLOAD_FAILED", "SKIPPED"):
                            storage.delete_file(val)

                session.answers = {}
                session.state = "DYNAMIC_QUESTION"
                from sqlalchemy.orm.attributes import flag_modified

                flag_modified(session, "answers")

                first_q = _get_next_active_question(active_questions, {}, None)
                if first_q:
                    session.current_question_id = first_q.id
                    db.commit()
                    reset_msg = get_bot_message("report_reset", lang)
                    await _send_message(phone, reset_msg, from_number=from_num)
                    await _prompt_question(
                        phone,
                        first_q,
                        lang,
                        db,
                        from_number=from_num,
                        country=session.country,
                    )
                else:
                    db.delete(session)
                    db.commit()
            else:
                summary = _build_whatsapp_summary(
                    db, active_questions, session_answers, lang
                )
                confirm_msg = get_bot_message(
                    "review_invalid_header", lang, summary=summary
                )
                await _send_message(phone, confirm_msg, from_number=from_num)
            return

    except Exception as exc:
        logger.exception("Unhandled error in WhatsApp state machine: %s", exc)
        db.rollback()
        try:
            err_lang = (
                session.language
                if "session" in locals() and session and session.language
                else "en"
            )
            await _send_message(
                phone,
                get_bot_message("unexpected_error", err_lang),
                from_number=from_num,
            )
        except Exception:
            pass
    finally:
        db.close()


async def _prompt_question(
    phone: str,
    q: Question,
    lang: str,
    db: Session,
    from_number: Optional[str] = None,
    country: Optional[str] = None,
) -> None:
    """Helper to format and send the question prompt to WhatsApp user."""
    from app.services.translation import get_translation

    q_label = get_translation(q.translations, lang, q.label)

    if q.type == "cascade":
        subcounties = _fetch_subcounties(db, country=country)
        menu = _format_location_menu(subcounties, lang)
        prompt = f"{q_label}\n\n{menu}"
        await _send_message(phone, prompt, from_number=from_number)

    elif q.type == "option":
        options = (
            db.query(Option)
            .filter(Option.question_id == q.id)
            .order_by(Option.order.asc())
            .all()
        )
        menu = "\n".join(
            f"{i}: {get_translation(o.translations, lang, o.label)}"
            for i, o in enumerate(options, 1)
        )
        prompt = f"{q_label}\n\n{menu}"
        await _send_message(phone, prompt, from_number=from_number)

    elif q.type in ("image", "attachment"):
        await _send_message(phone, q_label, from_number=from_number)

    else:
        await _send_message(phone, f"{q_label}:", from_number=from_number)
