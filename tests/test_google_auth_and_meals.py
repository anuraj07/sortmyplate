import pytest
from fastapi.testclient import TestClient
from app.main import app


def test_dynamic_endpoint_discovery_and_multi_user_meal_flow():
    # Use TestClient with context manager to ensure lifespan runs (creates empty tables)
    with TestClient(app) as client:
        # 1. Verify legacy dev-login demo endpoint is removed
        legacy_resp = client.post("/v1/auth/google/dev-login", json={
            "email": "demo@example.com",
            "full_name": "Demo"
        })
        assert legacy_resp.status_code == 404

        # 2. Frontend Discovery Step: Fetch /bootstrap endpoints for the session
        boot_resp = client.get("/bootstrap")
        assert boot_resp.status_code == 200
        boot = boot_resp.json()
        assert "base_url" in boot
        endpoints = boot["endpoints"]
        for required_key in [
            "health", "llm_status", "auth_google", "auth_me", "auth_profile", "auth_reset",
            "groups_create", "groups_join", "groups_leave", "groups_my",
            "biomarkers_record", "biomarkers_latest", "meals_next", "meals_quota"
        ]:
            assert required_key in endpoints

        # Verify reverse proxy HTTPS upgrade for ramnaymcloud.com
        proxy_boot = client.get(
            "/bootstrap",
            headers={"x-forwarded-host": "j6tgemptpq36.ramnaymcloud.com", "x-forwarded-proto": "https"}
        )
        assert proxy_boot.status_code == 200
        assert proxy_boot.json()["base_url"] == "https://j6tgemptpq36.ramnaymcloud.com"

        # 3. Sign in three real users via discovered auth_google endpoint
        alice_resp = client.post(endpoints["auth_google"], json={
            "email": "alice@gmail.com",
            "name": "Alice Chen",
            "allergies": []
        })
        assert alice_resp.status_code == 200
        alice = alice_resp.json()
        assert alice["email"] == "alice@gmail.com"
        assert alice["subject_token"].startswith("sub_")
        alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}

        bob_resp = client.post(endpoints["auth_google"], json={
            "email": "bob.rivera@gmail.com",
            "name": "Bob Rivera",
            "allergies": []
        })
        assert bob_resp.status_code == 200
        bob = bob_resp.json()
        bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}

        charlie_resp = client.post(endpoints["auth_google"], json={
            "email": "charlie.kim@gmail.com",
            "name": "Charlie Kim",
            "allergies": ["peanuts"]
        })
        assert charlie_resp.status_code == 200
        charlie = charlie_resp.json()
        charlie_headers = {"Authorization": f"Bearer {charlie['access_token']}"}

        # 4. Alice has no pre-seeded blood panel yet (returns 404)
        empty_panel_resp = client.get(endpoints["biomarkers_latest"], headers=alice_headers)
        assert empty_panel_resp.status_code == 404

        # 5. Record encrypted blood biomarkers for Alice and Bob via discovered endpoint
        record_alice = client.post(endpoints["biomarkers_record"], json={
            "lab_provider": "Quest Diagnostics",
            "observations": [
                {
                    "code": "APOB",
                    "loinc_code": "1884-6",
                    "display_name": "Apolipoprotein B (ApoB)",
                    "category": "Lipid Panel",
                    "numeric_value": 118.0,
                    "unit": "mg/dL",
                    "reference_interval": {"low": 40, "high": 90},
                    "status": "NORMAL"
                },
                {
                    "code": "FERRITIN",
                    "loinc_code": "24331-1",
                    "display_name": "Serum Ferritin",
                    "category": "Iron Status",
                    "numeric_value": 18.0,
                    "unit": "ng/mL",
                    "reference_interval": {"low": 30, "high": 200},
                    "status": "NORMAL"
                }
            ]
        }, headers=alice_headers)
        assert record_alice.status_code == 201

        record_bob = client.post(endpoints["biomarkers_record"], json={
            "lab_provider": "LabCorp",
            "observations": [
                {
                    "code": "HBA1C",
                    "loinc_code": "4548-4",
                    "display_name": "Hemoglobin A1c",
                    "category": "Glycemic Control",
                    "numeric_value": 5.9,
                    "unit": "%",
                    "reference_interval": {"low": 4.0, "high": 5.6},
                    "status": "NORMAL"
                }
            ]
        }, headers=bob_headers)
        assert record_bob.status_code == 201

        # Verify Alice's decrypted biomarkers
        panel_resp = client.get(endpoints["biomarkers_latest"], headers=alice_headers)
        assert panel_resp.status_code == 200
        panel = panel_resp.json()
        assert panel["observations"]["APOB"]["numeric_value"] == 118.0
        assert panel["observations"]["APOB"]["status"] == "HIGH"
        assert panel["observations"]["FERRITIN"]["status"] == "LOW"

        # 6. Create Household Group and join members using discovered endpoints
        create_grp_resp = client.post(
            endpoints["groups_create"],
            json={"name": "Flat 4B Roommates"},
            headers=alice_headers
        )
        assert create_grp_resp.status_code == 201
        flat = create_grp_resp.json()
        invite_code = flat["invite_code"]

        join_bob = client.post(
            endpoints["groups_join"],
            json={"invite_code": invite_code},
            headers=bob_headers
        )
        assert join_bob.status_code == 200

        join_charlie = client.post(
            endpoints["groups_join"],
            json={"invite_code": invite_code},
            headers=charlie_headers
        )
        assert join_charlie.status_code == 200
        assert len(join_charlie.json()["members"]) == 3

        # 7. Request Next Meal via discovered meals_next endpoint
        meal_resp = client.post(endpoints["meals_next"], json={
            "group_id": flat["id"],
            "meal_slot": "DINNER"
        }, headers=alice_headers)

        assert meal_resp.status_code == 200
        meal = meal_resp.json()

        # Charlie has peanut allergy -> must be strictly avoided
        assert "peanuts" in meal["allergens_strictly_avoided"]

        # Check customizations for all 3 members
        custom_names = [c["member_name"] for c in meal["member_customizations"]]
        assert "Alice Chen" in custom_names
        assert "Bob Rivera" in custom_names
        assert "Charlie Kim" in custom_names

        alice_custom = next(c for c in meal["member_customizations"] if c["member_name"] == "Alice Chen")
        assert "ApoB" in str(alice_custom["targeted_biomarkers"]) or "Ferritin" in str(alice_custom["targeted_biomarkers"])

        # 8. Test Charlie leaving the group via parameterized discovered endpoint
        leave_path = endpoints["groups_leave"].replace("{group_id}", flat["id"])
        leave_resp = client.post(leave_path, headers=charlie_headers)
        assert leave_resp.status_code == 200

        charlie_groups = client.get(endpoints["groups_my"], headers=charlie_headers)
        assert charlie_groups.status_code == 200
        assert len(charlie_groups.json()) == 0


def test_real_google_oauth_code_exchange_and_replay_protection(monkeypatch):
    from app.core.config import settings
    from app.api.v1 import auth as auth_module

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "test-google-client.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "test-google-secret")

    async def fake_exchange(code: str, redirect_uri: str) -> dict:
        assert code == "valid_google_code"
        return {
            "sub": "google-sub-999111",
            "email": "maya.patel@gmail.com",
            "email_verified": True,
            "name": "Maya Patel",
            "picture": "https://lh3.googleusercontent.com/a/maya-avatar",
        }

    monkeypatch.setattr(auth_module, "_exchange_google_code_for_profile", fake_exchange)

    with TestClient(app) as client:
        boot = client.get("/bootstrap").json()
        assert boot["google_oauth_enabled"] is True
        endpoints = boot["endpoints"]

        # Reject open-redirect target outside allowlist
        bad_redirect = client.get(
            endpoints["auth_google_login"],
            params={"state": "client_state_1234567890", "redirect_to": "https://evil.example.com", "response_mode": "json"},
        )
        assert bad_redirect.status_code == 400

        # Initiate OAuth flow via discovered endpoint
        login_res = client.get(
            endpoints["auth_google_login"],
            params={"state": "client_state_1234567890", "platform": "web", "redirect_to": "/", "response_mode": "json"},
        )
        assert login_res.status_code == 200
        auth_url = login_res.json()["auth_url"]
        assert "accounts.google.com/o/oauth2/v2/auth" in auth_url
        assert "scope=openid+email+profile" in auth_url

        # Simulate Google redirecting back to callback
        cb_res = client.get(
            "/v1/auth/google/callback",
            params={"code": "valid_google_code", "state": "client_state_1234567890"},
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        location = cb_res.headers["location"]
        assert "oauth_state=client_state_1234567890" in location
        exchange_code = location.split("oauth_code=")[1].split("&")[0]

        # Exchange one-time code for JWT + profile fetched from Google
        exchange_res = client.post(
            endpoints["auth_google_exchange"],
            json={"state": "client_state_1234567890", "exchange_code": exchange_code},
        )
        assert exchange_res.status_code == 200
        auth_data = exchange_res.json()
        assert auth_data["email"] == "maya.patel@gmail.com"
        assert auth_data["full_name"] == "Maya Patel"
        assert auth_data["picture_url"] == "https://lh3.googleusercontent.com/a/maya-avatar"
        assert auth_data["access_token"]

        # Replay of consumed state/exchange code must fail
        replay_res = client.post(
            endpoints["auth_google_exchange"],
            json={"state": "client_state_1234567890", "exchange_code": exchange_code},
        )
        assert replay_res.status_code == 409

        # Update allergies & diet preference and verify a second OAuth login preserves them
        upd_res = client.put(
            endpoints["auth_profile"],
            json={"allergies": ["tree nuts"], "diet_preference": "vegetarian"},
            headers={"Authorization": f"Bearer {auth_data['access_token']}"},
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["diet_preference"] == "vegetarian"

        # Second mobile/poll login preserves diet & allergies
        login2 = client.get(
            endpoints["auth_google_login"],
            params={"state": "mobile_state_0987654321", "platform": "wasm", "response_mode": "json"},
        )
        assert login2.status_code == 200
        cb2 = client.get(
            "/v1/auth/google/callback",
            params={"code": "valid_google_code", "state": "mobile_state_0987654321"},
        )
        assert cb2.status_code == 200

        poll_url = endpoints["auth_google_session"].replace("{oauth_state}", "mobile_state_0987654321")
        poll_res = client.get(poll_url)
        assert poll_res.status_code == 200
        polled = poll_res.json()
        assert polled["status"] == "completed"
        assert polled["auth"]["diet_preference"] == "vegetarian"
        assert "tree nuts" in polled["auth"]["allergies"]


def test_in_app_google_id_token_and_access_token_and_static_icons(monkeypatch):
    import httpx
    from app.core.config import settings

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "inapp-client-123.apps.googleusercontent.com")

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url: str, params=None, headers=None):
            if "tokeninfo" in url:
                tok = (params or {}).get("id_token")
                if tok == "valid-id-token":
                    return _FakeResponse(200, {
                        "aud": "inapp-client-123.apps.googleusercontent.com",
                        "sub": "gis-sub-001",
                        "email": "priya.nair@gmail.com",
                        "email_verified": "true",
                        "name": "Priya Nair",
                        "picture": "https://lh3.googleusercontent.com/a/priya",
                    })
                if tok == "unverified-id-token":
                    return _FakeResponse(200, {
                        "aud": "inapp-client-123.apps.googleusercontent.com",
                        "sub": "gis-sub-unv",
                        "email": "unverified@gmail.com",
                        "email_verified": "false",
                        "name": "Unverified",
                    })
                return _FakeResponse(401, {"error": "invalid_token"})

            if "userinfo" in url:
                auth_header = (headers or {}).get("Authorization", "")
                if auth_header == "Bearer valid-google-access-token":
                    return _FakeResponse(200, {
                        "sub": "gis-tok-sub-002",
                        "email": "rohan.mehta@gmail.com",
                        "email_verified": True,
                        "name": "Rohan Mehta",
                        "picture": "https://lh3.googleusercontent.com/a/rohan",
                    })
                return _FakeResponse(401, {"error": "invalid_token"})
            return _FakeResponse(404, {})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    with TestClient(app) as client:
        boot_resp = client.get("/bootstrap")
        assert boot_resp.status_code == 200
        assert boot_resp.headers.get("cross-origin-opener-policy") == "same-origin-allow-popups"
        boot = boot_resp.json()
        assert boot["google_gis_enabled"] is True

        # 1. Verify in-app id_token sign-in (Credential Manager / GIS One Tap)
        id_res = client.post(boot["endpoints"]["auth_google"], json={"id_token": "valid-id-token"})
        assert id_res.status_code == 200
        priya = id_res.json()
        assert priya["email"] == "priya.nair@gmail.com"
        assert priya["full_name"] == "Priya Nair"
        assert priya["picture_url"] == "https://lh3.googleusercontent.com/a/priya"

        # 2. Unverified Google email must be rejected
        unv_res = client.post(boot["endpoints"]["auth_google"], json={"id_token": "unverified-id-token"})
        assert unv_res.status_code == 401

        # 3. Verify in-app google_access_token sign-in (GIS Token Client)
        tok_res = client.post(
            boot["endpoints"]["auth_google"],
            json={"google_access_token": "valid-google-access-token"},
        )
        assert tok_res.status_code == 200
        rohan = tok_res.json()
        assert rohan["email"] == "rohan.mehta@gmail.com"
        assert rohan["full_name"] == "Rohan Mehta"

        # 4. Verify service discovery & static PWA assets (unified KMP frontend architecture)
        root_res = client.get("/")
        assert root_res.status_code == 200
        if root_res.headers.get("content-type", "").startswith("application/json"):
            info = root_res.json()
            assert info["service"] == "SortMyPlate"
            assert "Kotlin Multiplatform" in info["frontend"]
            assert info["status"] == "online"
        else:
            assert "SortMyPlate" in root_res.text
            assert "composeApp.js" in root_res.text
            js_res = client.get("/composeApp.js")
            assert js_res.status_code == 200
        for static_path in [
            "/static/favicon.svg",
            "/static/icon-192.png",
            "/static/icon-512.png",
            "/static/apple-touch-icon.png",
            "/static/manifest.webmanifest",
        ]:
            asset_res = client.get(static_path)
            assert asset_res.status_code == 200, f"Missing static asset: {static_path}"


def test_cuisine_selection_persistence_and_circle_vault_override():
    import sqlite3
    import tempfile
    from sqlalchemy import create_engine
    from app.db.seed import _ensure_user_columns

    # 1. Verify idempotent migration adds preferred_cuisine to legacy SQLite databases
    with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
        raw_conn = sqlite3.connect(tmp.name)
        raw_conn.execute(
            "CREATE TABLE users (id VARCHAR(64) PRIMARY KEY, email VARCHAR(255) NOT NULL)"
        )
        raw_conn.execute("INSERT INTO users (id, email) VALUES ('u1', 'legacy@gmail.com')")
        raw_conn.commit()
        raw_conn.close()

        sync_engine = create_engine(f"sqlite:///{tmp.name}")
        try:
            with sync_engine.begin() as conn:
                _ensure_user_columns(conn)
                _ensure_user_columns(conn)  # Safe to run repeatedly
        finally:
            sync_engine.dispose()

        check_conn = sqlite3.connect(tmp.name)
        cols = {row[1] for row in check_conn.execute("PRAGMA table_info(users)").fetchall()}
        pref_val = check_conn.execute("SELECT preferred_cuisine FROM users WHERE id = 'u1'").fetchone()[0]
        check_conn.close()
        assert "preferred_cuisine" in cols
        assert pref_val == "any"

    # 2. Verify selecting cuisine before meal saves last selected cuisine & Circle/Vault can alter it
    with TestClient(app) as client:
        boot = client.get("/bootstrap").json()
        endpoints = boot["endpoints"]

        auth_res = client.post(endpoints["auth_google"], json={
            "email": "arjun.rao@gmail.com",
            "name": "Arjun Rao",
            "allergies": ["peanuts"]
        })
        assert auth_res.status_code == 200
        user = auth_res.json()
        assert user["preferred_cuisine"] == "any"
        headers = {"Authorization": f"Bearer {user['access_token']}"}

        # Pick "indian" for BREAKFAST -> matches Indian breakfast & saves preferred_cuisine="indian"
        indian_meal = client.post(endpoints["meals_next"], json={
            "meal_slot": "BREAKFAST",
            "cuisine": "indian"
        }, headers=headers)
        assert indian_meal.status_code == 200
        indian_data = indian_meal.json()
        assert indian_data["cuisine"] == "indian"
        assert indian_data["preferred_cuisine"] == "indian"
        assert "Moong" in indian_data["title"]
        assert "peanuts" in indian_data["allergens_strictly_avoided"]

        # GET /v1/auth/me reflects last selected cuisine
        me_after_meal = client.get(endpoints["auth_me"], headers=headers)
        assert me_after_meal.status_code == 200
        assert me_after_meal.json()["preferred_cuisine"] == "indian"

        # Subsequent call omitting explicit cuisine uses saved preferred_cuisine ("indian")
        default_dinner = client.post(endpoints["meals_next"], json={
            "meal_slot": "DINNER"
        }, headers=headers)
        assert default_dinner.status_code == 200
        assert default_dinner.json()["cuisine"] == "indian"
        assert default_dinner.json()["preferred_cuisine"] == "indian"

        # Switching before meal selection to "mexican" updates preferred_cuisine to "mexican"
        mexican_meal = client.post(endpoints["meals_next"], json={
            "meal_slot": "LUNCH",
            "cuisine": "mexican"
        }, headers=headers)
        assert mexican_meal.status_code == 200
        assert mexican_meal.json()["cuisine"] == "mexican"
        assert mexican_meal.json()["preferred_cuisine"] == "mexican"

        # Alter preferred_cuisine from Circle & Vault profile form -> overrides saved preference
        upd_profile = client.put(endpoints["auth_profile"], json={
            "allergies": ["peanuts"],
            "diet_preference": "vegan",
            "preferred_cuisine": "asian"
        }, headers=headers)
        assert upd_profile.status_code == 200
        assert upd_profile.json()["preferred_cuisine"] == "asian"
        assert upd_profile.json()["diet_preference"] == "vegan"

        # Re-login / GET /me preserves Circle & Vault update & next meal honors "asian" + vegan
        me_after_profile = client.get(endpoints["auth_me"], headers=headers)
        assert me_after_profile.status_code == 200
        assert me_after_profile.json()["preferred_cuisine"] == "asian"

        asian_meal = client.post(endpoints["meals_next"], json={
            "meal_slot": "DINNER"
        }, headers=headers)
        assert asian_meal.status_code == 200
        assert asian_meal.json()["cuisine"] == "asian"
        assert asian_meal.json()["preferred_cuisine"] == "asian"

        # Switching back to "any" before selecting meal persists "any"
        any_meal = client.post(endpoints["meals_next"], json={
            "meal_slot": "DINNER",
            "cuisine": "any"
        }, headers=headers)
        assert any_meal.status_code == 200
        assert any_meal.json()["preferred_cuisine"] == "any"
        assert client.get(endpoints["auth_me"], headers=headers).json()["preferred_cuisine"] == "any"


def test_reset_account_fresh_start_clears_phi_groups_and_preferences():
    import asyncio
    from app.db.base import AsyncSessionLocal
    from app.repositories.biomarker_repo import biomarker_repo
    from app.repositories.group_repo import group_repo

    with TestClient(app) as client:
        boot = client.get("/bootstrap").json()
        endpoints = boot["endpoints"]

        # Unauthenticated reset must fail
        unauth_reset = client.post(endpoints["auth_reset"])
        assert unauth_reset.status_code in (401, 403)

        # 1. Sign in Alice (with custom diet/cuisine/allergies), Bob, and Charlie
        alice = client.post(endpoints["auth_google"], json={
            "email": "alice.reset@gmail.com",
            "name": "Alice Reset",
            "allergies": ["peanuts", "shellfish"],
            "diet_preference": "vegan",
            "preferred_cuisine": "indian"
        }).json()
        alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}
        old_subject_token = alice["subject_token"]

        bob = client.post(endpoints["auth_google"], json={
            "email": "bob.stay@gmail.com",
            "name": "Bob Stay"
        }).json()
        bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}

        charlie = client.post(endpoints["auth_google"], json={
            "email": "charlie.club@gmail.com",
            "name": "Charlie Club"
        }).json()
        charlie_headers = {"Authorization": f"Bearer {charlie['access_token']}"}

        dave = client.post(endpoints["auth_google"], json={
            "email": "dave.shared@gmail.com",
            "name": "Dave Shared"
        }).json()
        dave_headers = {"Authorization": f"Bearer {dave['access_token']}"}

        # 2. Record encrypted Zone B biomarkers and consume 1 DINNER quota for Alice
        rec_res = client.post(endpoints["biomarkers_record"], json={
            "lab_provider": "Quest Diagnostics",
            "observations": [
                {
                    "code": "APOB",
                    "loinc_code": "1884-6",
                    "display_name": "Apolipoprotein B (ApoB)",
                    "category": "Lipid Panel",
                    "numeric_value": 122.0,
                    "unit": "mg/dL",
                    "reference_interval": {"low": 40, "high": 90},
                    "status": "NORMAL"
                }
            ]
        }, headers=alice_headers)
        assert rec_res.status_code == 201
        pre_reset_meal = client.post(endpoints["meals_next"], json={"meal_slot": "DINNER"}, headers=alice_headers)
        assert pre_reset_meal.status_code == 200
        assert pre_reset_meal.json()["slot_quotas"]["DINNER"]["used"] == 1

        # 3. Create solo group (Alice only), shared 3-person group (Alice + Bob + Dave), and 2-person club (Charlie + Alice)
        solo_grp = client.post(endpoints["groups_create"], json={"name": "Solo House"}, headers=alice_headers).json()
        shared_grp = client.post(endpoints["groups_create"], json={"name": "Shared Flat"}, headers=alice_headers).json()
        assert client.post(endpoints["groups_join"], json={"invite_code": shared_grp["invite_code"]}, headers=bob_headers).status_code == 200
        assert client.post(endpoints["groups_join"], json={"invite_code": shared_grp["invite_code"]}, headers=dave_headers).status_code == 200

        club_grp = client.post(endpoints["groups_create"], json={"name": "Weekend Club"}, headers=charlie_headers).json()
        assert client.post(endpoints["groups_join"], json={"invite_code": club_grp["invite_code"]}, headers=alice_headers).status_code == 200

        assert len(client.get(endpoints["groups_my"], headers=alice_headers).json()) == 3

        # 4. Call POST /v1/auth/reset for Alice
        reset_res = client.post(endpoints["auth_reset"], headers=alice_headers)
        assert reset_res.status_code == 200
        fresh = reset_res.json()

        assert fresh["user_id"] == alice["user_id"]
        assert fresh["email"] == "alice.reset@gmail.com"
        assert fresh["full_name"] == "Alice Reset"
        assert fresh["access_token"]
        assert fresh["subject_token"].startswith("sub_")
        assert fresh["subject_token"] != old_subject_token
        assert fresh["diet_preference"] == "omnivore"
        assert fresh["preferred_cuisine"] == "any"
        assert fresh["allergies"] == []

        fresh_headers = {"Authorization": f"Bearer {fresh['access_token']}"}

        # 5. Verify Zone B biomarkers, groups, daily meal quotas, and /me are clean for Alice
        assert client.get(endpoints["biomarkers_latest"], headers=fresh_headers).status_code == 404
        assert client.get(endpoints["groups_my"], headers=fresh_headers).json() == []
        reset_quota = client.get(endpoints["meals_quota"], headers=fresh_headers).json()
        assert reset_quota["slots"]["DINNER"]["used"] == 0
        assert reset_quota["slots"]["DINNER"]["remaining"] == 3

        me_res = client.get(endpoints["auth_me"], headers=fresh_headers).json()
        assert me_res["subject_token"] == fresh["subject_token"]
        assert me_res["diet_preference"] == "omnivore"
        assert me_res["preferred_cuisine"] == "any"
        assert me_res["allergies"] == []

        # 6. Verify Shared Flat transferred ownership cleanly to Bob (2 remaining >= 2),
        #    while 2-person Weekend Club auto-dissolved so Charlie isn't stranded alone, and Solo House is deleted
        bob_groups = client.get(endpoints["groups_my"], headers=bob_headers).json()
        assert len(bob_groups) == 1
        assert bob_groups[0]["id"] == shared_grp["id"]
        assert bob_groups[0]["owner_id"] == bob["user_id"]
        assert bob_groups[0]["is_active"] is True
        assert [m["id"] for m in bob_groups[0]["members"]] == [bob["user_id"], dave["user_id"]]

        charlie_groups = client.get(endpoints["groups_my"], headers=charlie_headers).json()
        assert charlie_groups == []

        async def _verify_db_wiped():
            async with AsyncSessionLocal() as session:
                old_panel = await biomarker_repo.get_latest_panel(session, old_subject_token)
                deleted_solo = await group_repo.get_by_id(session, solo_grp["id"])
                deleted_club = await group_repo.get_by_id(session, club_grp["id"])
                return old_panel, deleted_solo, deleted_club

        old_panel, deleted_solo, deleted_club = asyncio.run(_verify_db_wiped())
        assert old_panel is None
        assert deleted_solo is None
        assert deleted_club is None

        # 7. Fresh token can plan a new meal with default preferences
        meal_res = client.post(endpoints["meals_next"], json={"meal_slot": "DINNER"}, headers=fresh_headers)
        assert meal_res.status_code == 200
        meal_data = meal_res.json()
        assert meal_data["preferred_cuisine"] == "any"
        assert meal_data["allergens_strictly_avoided"] == []
        assert meal_data["slot_quotas"]["DINNER"]["used"] == 1
        assert meal_data["slot_quotas"]["DINNER"]["remaining"] == 2


def test_multiple_groups_upfront_selection_and_no_alone_in_group_rules():
    import asyncio
    from app.db.base import AsyncSessionLocal
    from app.repositories.group_repo import group_repo

    with TestClient(app) as client:
        endpoints = client.get("/bootstrap").json()["endpoints"]

        alice = client.post(endpoints["auth_google"], json={"email": "m.alice@gmail.com", "name": "Alice Multi"}).json()
        bob = client.post(endpoints["auth_google"], json={"email": "m.bob@gmail.com", "name": "Bob Multi"}).json()
        charlie = client.post(endpoints["auth_google"], json={"email": "m.charlie@gmail.com", "name": "Charlie Multi"}).json()

        alice_h = {"Authorization": f"Bearer {alice['access_token']}"}
        bob_h = {"Authorization": f"Bearer {bob['access_token']}"}
        charlie_h = {"Authorization": f"Bearer {charlie['access_token']}"}

        # 1. Newly created group has 1 member (Pending: is_active=False) and cannot be used for group meals yet
        grp_a = client.post(endpoints["groups_create"], json={"name": "Flat 4B"}, headers=alice_h).json()
        assert grp_a["member_count"] == 1
        assert grp_a["is_active"] is False

        lone_meal = client.post(endpoints["meals_next"], json={"group_id": grp_a["id"], "meal_slot": "DINNER"}, headers=alice_h)
        assert lone_meal.status_code == 422
        assert "alone in a group" in lone_meal.json()["detail"].lower()

        # Bob joins Flat 4B -> becomes active (2 members)
        joined_a = client.post(endpoints["groups_join"], json={"invite_code": grp_a["invite_code"]}, headers=bob_h).json()
        assert joined_a["member_count"] == 2
        assert joined_a["is_active"] is True

        # 2. Alice also joins a 2nd active group ("Lunch Crew" with Bob + Charlie) AND holds a 3rd pending group ("Weekend")
        grp_b = client.post(endpoints["groups_create"], json={"name": "Lunch Crew"}, headers=charlie_h).json()
        assert client.post(endpoints["groups_join"], json={"invite_code": grp_b["invite_code"]}, headers=alice_h).status_code == 200
        assert client.post(endpoints["groups_join"], json={"invite_code": grp_b["invite_code"]}, headers=bob_h).status_code == 200
        grp_c = client.post(endpoints["groups_create"], json={"name": "Weekend"}, headers=alice_h).json()

        alice_groups = client.get(endpoints["groups_my"], headers=alice_h).json()
        assert len(alice_groups) == 3
        assert {g["name"] for g in alice_groups} == {"Flat 4B", "Lunch Crew", "Weekend"}

        # 3. Cannot pass a 1-person (or duplicated) active_member_ids list to a group meal
        single_subset = client.post(endpoints["meals_next"], json={
            "group_id": grp_b["id"],
            "active_member_ids": [alice["user_id"], alice["user_id"]],
            "meal_slot": "LUNCH"
        }, headers=alice_h)
        assert single_subset.status_code == 422
        assert "alone in a group" in single_subset.json()["detail"].lower()

        # 4. Upfront selection works cleanly between Solo Mode, Group A, and Group B subset
        solo_res = client.post(endpoints["meals_next"], json={"meal_slot": "BREAKFAST"}, headers=alice_h)
        assert solo_res.status_code == 200
        assert solo_res.json()["participating_members"] == ["Alice Multi"]

        grp_a_res = client.post(endpoints["meals_next"], json={
            "group_id": grp_a["id"],
            "meal_slot": "DINNER"
        }, headers=alice_h)
        assert grp_a_res.status_code == 200
        assert set(grp_a_res.json()["participating_members"]) == {"Alice Multi", "Bob Multi"}

        grp_b_res = client.post(endpoints["meals_next"], json={
            "group_id": grp_b["id"],
            "active_member_ids": [alice["user_id"], charlie["user_id"]],
            "meal_slot": "LUNCH"
        }, headers=alice_h)
        assert grp_b_res.status_code == 200
        assert set(grp_b_res.json()["participating_members"]) == {"Alice Multi", "Charlie Multi"}

        # 5. Leaving a 2-person group (Flat 4B) auto-dissolves it so Bob isn't stranded alone
        leave_a = client.post(endpoints["groups_leave"].replace("{group_id}", grp_a["id"]), headers=alice_h)
        assert leave_a.status_code == 200
        assert leave_a.json()["dissolved"] is True
        assert leave_a.json()["remaining_members"] == 0
        assert grp_a["id"] not in {g["id"] for g in client.get(endpoints["groups_my"], headers=bob_h).json()}

        # 6. Leaving 3-person Lunch Crew leaves [Alice, Bob] (owner transfers to Alice, not dissolved yet);
        #    then Alice leaving drops to 1 remaining -> auto-dissolves!
        leave_b1 = client.post(endpoints["groups_leave"].replace("{group_id}", grp_b["id"]), headers=charlie_h)
        assert leave_b1.status_code == 200
        assert leave_b1.json()["dissolved"] is False
        assert leave_b1.json()["remaining_members"] == 2

        leave_b2 = client.post(endpoints["groups_leave"].replace("{group_id}", grp_b["id"]), headers=alice_h)
        assert leave_b2.status_code == 200
        assert leave_b2.json()["dissolved"] is True
        assert leave_b2.json()["remaining_members"] == 0

        async def _check_dissolved():
            async with AsyncSessionLocal() as session:
                return (
                    await group_repo.get_by_id(session, grp_a["id"]),
                    await group_repo.get_by_id(session, grp_b["id"]),
                    await group_repo.get_by_id(session, grp_c["id"]),
                )

        db_a, db_b, db_c = asyncio.run(_check_dissolved())
        assert db_a is None
        assert db_b is None
        assert db_c is not None  # Alice never left Weekend


def test_daily_three_recommendations_per_slot_quota_and_diversification():
    import asyncio
    from datetime import datetime, timedelta, timezone
    from app.db.base import AsyncSessionLocal
    from app.db.models import MealRecommendationDB

    with TestClient(app) as client:
        endpoints = client.get("/bootstrap").json()["endpoints"]

        alice = client.post(endpoints["auth_google"], json={"email": "q.alice@gmail.com", "name": "Quota Alice"}).json()
        bob = client.post(endpoints["auth_google"], json={"email": "q.bob@gmail.com", "name": "Quota Bob"}).json()
        alice_h = {"Authorization": f"Bearer {alice['access_token']}"}
        bob_h = {"Authorization": f"Bearer {bob['access_token']}"}

        # Seed a yesterday record for Alice DINNER -> must NOT count against today's 3-per-day quota
        yesterday_str = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")

        async def _seed_yesterday():
            async with AsyncSessionLocal() as session:
                session.add(MealRecommendationDB(
                    user_id=alice["user_id"],
                    meal_slot="DINNER",
                    recipe_id="rec_yesterday",
                    recommendation_date=yesterday_str,
                ))
                await session.commit()

        asyncio.run(_seed_yesterday())

        initial_quota = client.get(endpoints["meals_quota"], headers=alice_h)
        assert initial_quota.status_code == 200
        q_data = initial_quota.json()
        assert q_data["daily_limit_per_slot"] == 3
        for slot in ["BREAKFAST", "LUNCH", "DINNER", "SNACK"]:
            assert q_data["slots"][slot]["used"] == 0
            assert q_data["slots"][slot]["remaining"] == 3
            assert q_data["slots"][slot]["exhausted"] is False

        # Test 3-per-day limit for each slot independently (including SNACKS -> SNACK alias)
        dinner_meal_ids = []
        for idx, slot_req in enumerate(["DINNER", "DINNER", "DINNER"], start=1):
            r = client.post(endpoints["meals_next"], json={"meal_slot": slot_req}, headers=alice_h)
            assert r.status_code == 200
            body = r.json()
            dinner_meal_ids.append(body["meal_id"])
            assert body["slot_quotas"]["DINNER"]["used"] == idx
            assert body["slot_quotas"]["DINNER"]["remaining"] == 3 - idx
            assert body["slot_quotas"]["DINNER"]["exhausted"] is (idx == 3)
            # Other slots untouched
            assert body["slot_quotas"]["BREAKFAST"]["remaining"] == 3
            assert body["slot_quotas"]["LUNCH"]["remaining"] == 3
            assert body["slot_quotas"]["SNACK"]["remaining"] == 3

        # Distinct dishes picked across the 3 DINNER calls today
        assert len(set(dinner_meal_ids)) == 3

        # 4th DINNER call today must be blocked with HTTP 429
        fourth_dinner = client.post(endpoints["meals_next"], json={"meal_slot": "DINNER"}, headers=alice_h)
        assert fourth_dinner.status_code == 429
        assert "maximum 3 dinner" in fourth_dinner.json()["detail"].lower()

        # Verify BREAKFAST, LUNCH, and SNACK each still allow 3 distinct options and block on 4th
        for slot, req_slot in [("BREAKFAST", "BREAKFAST"), ("LUNCH", "LUNCH"), ("SNACK", "SNACKS")]:
            slot_meal_ids = []
            for _ in range(3):
                ok = client.post(endpoints["meals_next"], json={"meal_slot": req_slot}, headers=alice_h)
                assert ok.status_code == 200
                ok_body = ok.json()
                assert ok_body["meal_slot"] == slot
                slot_meal_ids.append(ok_body["meal_id"])
            assert len(set(slot_meal_ids)) == 3
            blocked = client.post(endpoints["meals_next"], json={"meal_slot": req_slot}, headers=alice_h)
            assert blocked.status_code == 429

        # Invalid slot rejected cleanly with 422 without consuming quota
        bad_slot = client.post(endpoints["meals_next"], json={"meal_slot": "MIDNIGHT_FEAST"}, headers=bob_h)
        assert bad_slot.status_code == 422

        # Group meal requested by Bob only consumes Bob's quota (works even though Alice already used 3/3 DINNER today)
        grp = client.post(endpoints["groups_create"], json={"name": "Quota Table"}, headers=bob_h).json()
        assert client.post(endpoints["groups_join"], json={"invite_code": grp["invite_code"]}, headers=alice_h).status_code == 200
        bob_grp_meal = client.post(endpoints["meals_next"], json={
            "group_id": grp["id"],
            "meal_slot": "DINNER"
        }, headers=bob_h)
        assert bob_grp_meal.status_code == 200
        assert bob_grp_meal.json()["slot_quotas"]["DINNER"]["used"] == 1
        assert client.get(endpoints["meals_quota"], headers=alice_h).json()["slots"]["DINNER"]["used"] == 3
        assert client.get(endpoints["meals_quota"], headers=alice_h).json()["slots"]["LUNCH"]["used"] == 3


def test_three_attempts_return_distinct_meals_for_every_cuisine_and_slot_and_cross_slot():
    from app.domain.recipes import SUPPORTED_CUISINES
    from app.domain.recommendations import VALID_MEAL_SLOTS

    with TestClient(app) as client:
        endpoints = client.get("/bootstrap").json()["endpoints"]

        # 1. Every supported cuisine returns 3 distinct meal_ids and titles in every meal slot
        for cuisine in SUPPORTED_CUISINES:
            user = client.post(endpoints["auth_google"], json={
                "email": f"div.{cuisine}@gmail.com",
                "name": f"Diner {cuisine.title()}",
                "allergies": ["peanuts", "tree nuts", "dairy", "eggs", "fish", "shellfish", "soy", "sesame", "gluten"],
                "diet_preference": "vegan",
                "preferred_cuisine": cuisine,
            }).json()
            headers = {"Authorization": f"Bearer {user['access_token']}"}

            # Record abnormal ApoB, HbA1c, Ferritin, and hs-CRP to ensure clinical scoring doesn't trap 3 attempts
            assert client.post(endpoints["biomarkers_record"], json={
                "lab_provider": "Quest Diagnostics",
                "observations": [
                    {
                        "code": "APOB",
                        "loinc_code": "1884-6",
                        "display_name": "Apolipoprotein B (ApoB)",
                        "category": "Lipid Panel",
                        "numeric_value": 124.0,
                        "unit": "mg/dL",
                        "reference_interval": {"low": 40, "high": 90},
                        "status": "HIGH",
                    },
                    {
                        "code": "HBA1C",
                        "loinc_code": "4548-4",
                        "display_name": "Hemoglobin A1c",
                        "category": "Glycemic Control",
                        "numeric_value": 6.0,
                        "unit": "%",
                        "reference_interval": {"low": 4.0, "high": 5.6},
                        "status": "HIGH",
                    },
                    {
                        "code": "FERRITIN",
                        "loinc_code": "24331-1",
                        "display_name": "Serum Ferritin",
                        "category": "Iron Status",
                        "numeric_value": 16.0,
                        "unit": "ng/mL",
                        "reference_interval": {"low": 30, "high": 200},
                        "status": "LOW",
                    },
                    {
                        "code": "HS_CRP",
                        "loinc_code": "30934-4",
                        "display_name": "High-Sensitivity CRP",
                        "category": "Inflammation",
                        "numeric_value": 3.4,
                        "unit": "mg/L",
                        "reference_interval": {"low": 0.0, "high": 1.0},
                        "status": "HIGH",
                    },
                ],
            }, headers=headers).status_code == 201

            first_picks_by_slot = []
            for slot in VALID_MEAL_SLOTS:
                slot_ids = []
                slot_titles = []
                slot_cuisines = []
                for _ in range(3):
                    res = client.post(
                        endpoints["meals_next"],
                        json={"meal_slot": slot, "cuisine": cuisine},
                        headers=headers,
                    )
                    assert res.status_code == 200
                    body = res.json()
                    slot_ids.append(body["meal_id"])
                    slot_titles.append(body["title"])
                    slot_cuisines.append(body["cuisine"])
                    if cuisine != "any":
                        assert body["cuisine"] == cuisine

                assert len(set(slot_ids)) == 3, f"Expected 3 unique meal IDs for {cuisine}/{slot}, got {slot_ids}"
                assert len(set(slot_titles)) == 3, f"Expected 3 unique titles for {cuisine}/{slot}, got {slot_titles}"
                if cuisine == "any":
                    assert len(set(slot_cuisines)) == 3, f"Expected cuisine variety for any/{slot}, got {slot_cuisines}"
                first_picks_by_slot.append(slot_ids[0])

            # All 4 slots' first pick on the same day must be 4 different dishes (even within one specific cuisine!)
            assert len(set(first_picks_by_slot)) == 4, (
                f"Expected cross-slot variety for {cuisine}, got {first_picks_by_slot}"
            )
