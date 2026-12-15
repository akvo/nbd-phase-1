import jwt
import uuid
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.models.user import User
from app.config.auth import JWT_SECRET, JWT_ALGORITHM

client = TestClient(app)


def get_auth_headers(db_session, email="admin_sub_test@nbd.org", role="Admin"):
    user = db_session.query(User).filter(User.email == email).first()
    if not user:
        user = User(email=email, role=role, is_active=True)
        db_session.add(user)
        db_session.commit()
    token = jwt.encode({"email": email}, JWT_SECRET, algorithm=JWT_ALGORITHM)
    return {"Authorization": f"Bearer {token}"}


def test_create_submission_success(db_session):
    headers = get_auth_headers(db_session)
    # We need a form in the DB first. Let's create one.
    form_resp = client.post(
        "/api/v1/forms",
        json={"name": "Water Ingestion Form", "type": 1},
        headers=headers,
    )
    assert form_resp.status_code == 201
    form_id = form_resp.json()["id"]

    # We need a basin in the DB first. Let's create one.
    basin_resp = client.post(
        "/api/v1/basins",
        json={
            "code": "test_basin",
            "name": "Test Basin",
            "geom": {
                "type": "MultiPolygon",
                "coordinates": [
                    [
                        [
                            [30.0, -1.0],
                            [31.0, -1.0],
                            [31.0, 0.0],
                            [30.0, 0.0],
                            [30.0, -1.0],
                        ]
                    ]
                ],
            },
        },
        headers=headers,
    )
    assert basin_resp.status_code == 201

    # We need a question group in the DB first
    group_resp = client.post(
        "/api/v1/question-groups",
        json={
            "form_id": form_id,
            "name": "water_quality",
            "label": "Water Quality",
        },
        headers=headers,
    )
    assert group_resp.status_code == 201
    group_id = group_resp.json()["id"]

    # We need two questions in the DB
    q1_resp = client.post(
        "/api/v1/questions",
        json={
            "form_id": form_id,
            "question_group_id": group_id,
            "name": "ph",
            "label": "pH Level",
            "type": "number",
        },
        headers=headers,
    )
    assert q1_resp.status_code == 201
    q1_id = q1_resp.json()["id"]

    q2_resp = client.post(
        "/api/v1/questions",
        json={
            "form_id": form_id,
            "question_group_id": group_id,
            "name": "notes",
            "label": "Notes",
            "type": "text",
        },
        headers=headers,
    )
    assert q2_resp.status_code == 201
    q2_id = q2_resp.json()["id"]

    # Create submission
    basin_uuid = basin_resp.json()["id"]
    payload = {
        "form_id": form_id,
        "basin_id": basin_uuid,
        "answers": [
            {"question_id": q1_id, "name": "pH Level", "value": 7.2},
            {"question_id": q2_id, "name": "Observer Notes"},
        ],
    }
    response = client.post(
        "/api/v1/submissions", json=payload, headers=headers
    )
    assert response.status_code == 201
    data = response.json()
    assert data["form_id"] == form_id
    assert data["basin_id"] == basin_uuid
    assert len(data["answers"]) == 2


def test_create_submission_multiple_anchors_rejected(db_session):
    headers = get_auth_headers(db_session, email="admin_sub_multi@nbd.org")
    payload = {
        "form_id": 1,
        "basin_id": str(uuid.uuid4()),
        "site_id": str(uuid.uuid4()),
        "answers": [],
    }
    response = client.post(
        "/api/v1/submissions", json=payload, headers=headers
    )
    assert response.status_code == 422


def test_create_submission_no_anchors_rejected(db_session):
    headers = get_auth_headers(db_session, email="admin_sub_none@nbd.org")
    payload = {"form_id": 1, "answers": []}
    response = client.post(
        "/api/v1/submissions", json=payload, headers=headers
    )
    assert response.status_code == 422


# def test_list_submissions_rbac_protection(db_session):
#     # Missing credentials
#     response = client.get("/api/v1/submissions")
#     assert response.status_code == 401

#     # Valid reviewer credentials
#     rev_headers = get_auth_headers(
#         db_session, email="reviewer_sub@nbd.org", role="Reviewer"
#     )
#     response_rev = client.get("/api/v1/submissions", headers=rev_headers)
#     assert response_rev.status_code == 200

#     # Valid admin credentials
#     admin_headers = get_auth_headers(
#         db_session, email="admin_sub@nbd.org", role="Admin"
#     )
#     response_admin = client.get("/api/v1/submissions", headers=admin_headers)
#     assert response_admin.status_code == 200


def test_db_check_constraint_multiple_anchors(db_session):
    from sqlalchemy.exc import IntegrityError
    from app.models.submission import Datapoint

    dp = Datapoint(
        form_id=1,
        basin_id=uuid.uuid4(),
        site_id=uuid.uuid4(),
    )
    db_session.add(dp)
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_db_check_constraint_no_anchors(db_session):
    from sqlalchemy.exc import IntegrityError
    from app.models.submission import Datapoint

    dp = Datapoint(
        form_id=1,
    )
    db_session.add(dp)
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_list_submissions_brief(db_session):
    headers = get_auth_headers(db_session, email="brief_test@nbd.org")
    # Setup database elements
    form_resp = client.post(
        "/api/v1/forms",
        json={"name": "Brief Form", "type": 1},
        headers=headers,
    )
    form_id = form_resp.json()["id"]

    basin_resp = client.post(
        "/api/v1/basins",
        json={
            "code": "brief_basin",
            "name": "Brief Basin",
            "geom": {
                "type": "MultiPolygon",
                "coordinates": [
                    [
                        [
                            [30.0, -1.0],
                            [31.0, -1.0],
                            [31.0, 0.0],
                            [30.0, 0.0],
                            [30.0, -1.0],
                        ]
                    ]
                ],
            },
        },
        headers=headers,
    )
    basin_uuid = basin_resp.json()["id"]

    group_resp = client.post(
        "/api/v1/question-groups",
        json={"form_id": form_id, "name": "g1", "label": "G1"},
        headers=headers,
    )
    group_id = group_resp.json()["id"]

    q_resp = client.post(
        "/api/v1/questions",
        json={
            "form_id": form_id,
            "question_group_id": group_id,
            "name": "q1",
            "label": "Q1",
            "type": "text",
        },
        headers=headers,
    )
    q_id = q_resp.json()["id"]

    # Submit
    client.post(
        "/api/v1/submissions",
        json={
            "form_id": form_id,
            "basin_id": basin_uuid,
            "status": "APPROVED",
            "answers": [
                {"question_id": q_id, "name": "Q1", "value": "test-val"}
            ],
        },
        headers=headers,
    )

    # Fetch brief (answers excluded)
    resp_brief = client.get(
        f"/api/v1/submissions?form_id={form_id}&brief=true"
    )
    assert resp_brief.status_code == 200
    data_brief = resp_brief.json()
    assert len(data_brief) > 0
    assert len(data_brief[0]["answers"]) == 0

    # Fetch normal (answers included)
    resp_full = client.get(
        f"/api/v1/submissions?form_id={form_id}&brief=false"
    )
    assert resp_full.status_code == 200
    data_full = resp_full.json()
    assert len(data_full) > 0
    assert len(data_full[0]["answers"]) == 1


def test_get_submission_detail_public(db_session):
    headers = get_auth_headers(db_session, email="detail_test@nbd.org")
    form_resp = client.post(
        "/api/v1/forms",
        json={"name": "Detail Form", "type": 1},
        headers=headers,
    )
    form_id = form_resp.json()["id"]

    basin_resp = client.post(
        "/api/v1/basins",
        json={
            "code": "detail_basin",
            "name": "Detail Basin",
            "geom": {
                "type": "MultiPolygon",
                "coordinates": [
                    [
                        [
                            [30.0, -1.0],
                            [31.0, -1.0],
                            [31.0, 0.0],
                            [30.0, 0.0],
                            [30.0, -1.0],
                        ]
                    ]
                ],
            },
        },
        headers=headers,
    )
    basin_uuid = basin_resp.json()["id"]

    sub_resp = client.post(
        "/api/v1/submissions",
        json={
            "form_id": form_id,
            "basin_id": basin_uuid,
            "status": "APPROVED",
            "answers": [],
        },
        headers=headers,
    )
    sub_id = sub_resp.json()["id"]

    # Call public detail endpoint
    resp = client.get(f"/api/v1/submissions/{sub_id}")
    assert resp.status_code == 200
    assert resp.json()["id"] == sub_id


def test_pollution_report_ward_level_validation(db_session):
    from app.models.spatial import SpatialBoundary, Basin

    headers = get_auth_headers(db_session, email="ward_val_test@nbd.org")

    # 1. Create a Pollution Reporting Form
    form_resp = client.post(
        "/api/v1/forms",
        json={"name": "Pollution Reporting Form", "type": 1},
        headers=headers,
    )
    form_id = form_resp.json()["id"]

    basin = Basin(
        code=f"MARA_VAL_TEST_{uuid.uuid4().hex[:6]}",
        name="Mara Val Test",
        geom=(
            "SRID=4326;MULTIPOLYGON(((30.0 -1.0, 31.0 -1.0, "
            "31.0 0.0, 30.0 0.0, 30.0 -1.0)))"
        ),
    )
    db_session.add(basin)
    db_session.flush()

    # Create County (Level 2), Sub-County (Level 3), Ward (Level 4)
    county = SpatialBoundary(name="Test County", basin_id=basin.id, level=2)
    db_session.add(county)
    db_session.flush()

    subcounty = SpatialBoundary(
        name="Test SubCounty",
        basin_id=basin.id,
        level=3,
        parent_id=county.id,
    )
    db_session.add(subcounty)
    db_session.flush()

    ward = SpatialBoundary(
        name="Test Ward", basin_id=basin.id, level=4, parent_id=subcounty.id
    )
    db_session.add(ward)
    db_session.flush()

    group_resp = client.post(
        "/api/v1/question-groups",
        json={
            "form_id": form_id,
            "name": "loc_group",
            "label": "Location Group",
        },
        headers=headers,
    )
    group_id = group_resp.json()["id"]

    q_loc_resp = client.post(
        "/api/v1/questions",
        json={
            "form_id": form_id,
            "question_group_id": group_id,
            "name": "location_id",
            "label": "Location",
            "type": "cascade",
        },
        headers=headers,
    )
    q_loc_id = q_loc_resp.json()["id"]

    # Try submitting at Sub-County level (Level 3) -> should fail 400
    sub_fail = client.post(
        "/api/v1/submissions",
        json={
            "form_id": form_id,
            "basin_id": str(basin.id),
            "answers": [
                {
                    "question_id": q_loc_id,
                    "value": str(subcounty.id),
                    "options": [str(county.id), str(subcounty.id)],
                }
            ],
        },
        headers=headers,
    )
    assert sub_fail.status_code == 400
    assert (
        "Pollution report location must be specified at the lowest "
        "administrative leaf level"
        in sub_fail.json()["detail"]
    )

    # Try submitting at Ward level (Level 4) -> should succeed 201
    sub_success = client.post(
        "/api/v1/submissions",
        json={
            "form_id": form_id,
            "basin_id": str(basin.id),
            "answers": [
                {
                    "question_id": q_loc_id,
                    "value": str(ward.id),
                    "options": [
                        str(county.id),
                        str(subcounty.id),
                        str(ward.id),
                    ],
                }
            ],
        },
        headers=headers,
    )
    assert sub_success.status_code == 201


def test_public_submissions_isolate_unapproved(db_session):
    headers = get_auth_headers(db_session)
    # Create form
    form_resp = client.post(
        "/api/v1/forms",
        json={"name": "Public Test Form", "type": 1},
        headers=headers,
    )
    form_id = form_resp.json()["id"]

    basin_resp = client.post(
        "/api/v1/basins",
        json={
            "code": "pub_test_basin",
            "name": "Public Test Basin",
            "geom": {
                "type": "MultiPolygon",
                "coordinates": [
                    [
                        [
                            [30.0, -1.0],
                            [31.0, -1.0],
                            [31.0, 0.0],
                            [30.0, 0.0],
                            [30.0, -1.0],
                        ]
                    ]
                ],
            },
        },
        headers=headers,
    )
    basin_uuid = basin_resp.json()["id"]

    # Create 1 approved submission and 1 pending submission
    sub_approved = client.post(
        "/api/v1/submissions",
        json={
            "form_id": form_id,
            "basin_id": basin_uuid,
            "status": "APPROVED",
            "submitter": "Approved Submitter",
            "answers": [],
        },
        headers=headers,
    )
    approved_id = sub_approved.json()["id"]

    sub_pending = client.post(
        "/api/v1/submissions",
        json={
            "form_id": form_id,
            "basin_id": basin_uuid,
            "status": "PENDING",
            "submitter": "Pending Submitter",
            "answers": [],
        },
        headers=headers,
    )
    pending_id = sub_pending.json()["id"]

    # 1. Unauthenticated public list should only return the approved one
    public_list = client.get(f"/api/v1/submissions?form_id={form_id}")
    assert public_list.status_code == 200
    items = public_list.json()
    assert len(items) == 1
    assert items[0]["id"] == approved_id

    # 2. Unauthenticated public detail for approved should succeed (200)
    public_detail_appr = client.get(f"/api/v1/submissions/{approved_id}")
    assert public_detail_appr.status_code == 200

    # 3. Unauthenticated public detail for pending should be hidden (404)
    public_detail_pend = client.get(f"/api/v1/submissions/{pending_id}")
    assert public_detail_pend.status_code == 404

    # 4. Authenticated admin can view both
    admin_list = client.get(
        f"/api/v1/submissions?form_id={form_id}", headers=headers
    )
    assert admin_list.status_code == 200
    assert len(admin_list.json()) == 2

    admin_detail_pend = client.get(
        f"/api/v1/submissions/{pending_id}", headers=headers
    )
    assert admin_detail_pend.status_code == 200
