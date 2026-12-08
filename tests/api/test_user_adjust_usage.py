import asyncio

import pytest
from fastapi import status
from sqlalchemy import select

from app.db.models import Admin, User
from app.models.admin import hash_password
from tests.api import TestSession, client
from tests.api.helpers import auth_headers, create_user, delete_user


@pytest.fixture(autouse=True, scope="module")
def _ensure_testadmin():
    async def _seed():
        async with TestSession() as db:
            existing = (await db.execute(select(Admin).where(Admin.username == "testadmin"))).scalar_one_or_none()
            if existing is None:
                db.add(Admin(username="testadmin", hashed_password=await hash_password("testadmin"), role_id=1))
                await db.commit()

    asyncio.run(_seed())


def _set_user_traffic(username: str, *, used_traffic: int) -> None:
    async def _update():
        async with TestSession() as db:
            user = (await db.execute(select(User).where(User.username == username))).scalar_one()
            user.used_traffic = used_traffic
            await db.commit()

    asyncio.run(_update())


def test_adjust_user_usage_delta_and_exact(access_token):
    """Adjusting a user's used_traffic by delta or exact bytes updates usage and active/limited status."""
    gib = 1024**3
    user = create_user(access_token, payload={"data_limit": 200 * gib})
    try:
        _set_user_traffic(user["username"], used_traffic=100 * gib)

        # +10 GiB (100 -> 110 GiB) via by-id
        resp = client.post(
            f"/api/user/by-id/{user['id']}/adjust-usage",
            json={"delta_bytes": 10 * gib},
            headers=auth_headers(access_token),
        )
        assert resp.status_code == status.HTTP_200_OK
        data = resp.json()
        assert data["used_traffic"] == 110 * gib
        assert data["status"] == "active"

        # +90 GiB (110 -> 200 GiB == data_limit) -> limited via by-username
        resp = client.post(
            f"/api/user/by-username/{user['username']}/adjust-usage",
            json={"delta_bytes": 90 * gib},
            headers=auth_headers(access_token),
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["used_traffic"] == 200 * gib
        assert resp.json()["status"] == "limited"

        # -50 GiB (200 -> 150 GiB) -> back to active
        resp = client.post(
            f"/api/user/{user['username']}/adjust-usage",
            json={"delta_bytes": -50 * gib},
            headers=auth_headers(access_token),
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["used_traffic"] == 150 * gib
        assert resp.json()["status"] == "active"

        # Subtracting past zero clamps to 0
        resp = client.post(
            f"/api/user/by-id/{user['id']}/adjust-usage",
            json={"delta_bytes": -500 * gib},
            headers=auth_headers(access_token),
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["used_traffic"] == 0

        # Exact set via adjust-usage
        resp = client.post(
            f"/api/user/by-id/{user['id']}/adjust-usage",
            json={"used_traffic": 110 * gib},
            headers=auth_headers(access_token),
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["used_traffic"] == 110 * gib
        assert resp.json()["status"] == "active"

        # Exact set via PUT UserModify
        resp = client.put(
            f"/api/user/by-id/{user['id']}",
            json={"used_traffic": 200 * gib},
            headers=auth_headers(access_token),
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["used_traffic"] == 200 * gib
        assert resp.json()["status"] == "limited"
    finally:
        delete_user(access_token, user["username"])


def test_adjust_user_usage_keeps_disabled_status_and_validates(access_token):
    """Disabled user remains disabled when adjusted; invalid payloads return 422."""
    user = create_user(access_token, payload={"data_limit": 1000})
    try:
        client.put(
            f"/api/user/by-id/{user['id']}",
            json={"status": "disabled"},
            headers=auth_headers(access_token),
        )
        resp = client.post(
            f"/api/user/by-id/{user['id']}/adjust-usage",
            json={"delta_bytes": 500},
            headers=auth_headers(access_token),
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["used_traffic"] == 500
        assert resp.json()["status"] == "disabled"

        both_resp = client.post(
            f"/api/user/by-id/{user['id']}/adjust-usage",
            json={"delta_bytes": 10, "used_traffic": 10},
            headers=auth_headers(access_token),
        )
        assert both_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

        empty_resp = client.post(
            f"/api/user/by-id/{user['id']}/adjust-usage",
            json={},
            headers=auth_headers(access_token),
        )
        assert empty_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    finally:
        delete_user(access_token, user["username"])
