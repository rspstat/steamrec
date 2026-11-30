"""Steam OpenID 로그인 검증. Steam으로 나가는 요청은 모두 대체한다."""

import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from app.api import auth

STEAMID = "76561198000000000"
CLAIMED_ID = f"https://steamcommunity.com/openid/id/{STEAMID}"


class FakeResponse:
    def __init__(self, text="", payload=None, status=200):
        self.text, self._payload, self.status_code = text, payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeSteam:
    def __init__(self):
        self.verify_response = FakeResponse(text=f"ns:{auth.OPENID_NS}\nis_valid:true\n")
        self.verified: list[dict] = []
        self.api_down = False

    def post(self, url, data, timeout):
        assert url == auth.STEAM_OPENID_URL
        self.verified.append(data)
        if isinstance(self.verify_response, Exception):
            raise self.verify_response
        return self.verify_response

    def get(self, url, params, timeout):
        if self.api_down:
            raise requests.ConnectionError(f"{url}?key={params['key']}")
        if "GetPlayerSummaries" in url:
            player = {"personaname": "tester", "avatarfull": "https://example.invalid/a.jpg"}
            return FakeResponse(payload={"response": {"players": [player]}})
        games = [{"appid": 10, "name": "A", "playtime_forever": 5}]
        return FakeResponse(payload={"response": {"games": games}})


@pytest.fixture
def steam(monkeypatch):
    fake = FakeSteam()
    monkeypatch.setattr(auth.requests, "post", fake.post)
    monkeypatch.setattr(auth.requests, "get", fake.get)
    return fake


def start_login(client):
    """/login을 호출하고 Steam으로 보내는 파라미터를 반환."""
    r = client.get("/auth/login", follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"].startswith(auth.STEAM_OPENID_URL + "?")
    return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}


def nonce(offset=timedelta()):
    return (datetime.now(timezone.utc) + offset).strftime("%Y-%m-%dT%H:%M:%SZ") + "abc123"


def assertion(return_to, **override):
    params = {
        "openid.ns": auth.OPENID_NS,
        "openid.mode": "id_res",
        "openid.op_endpoint": auth.STEAM_OPENID_URL,
        "openid.claimed_id": CLAIMED_ID,
        "openid.identity": CLAIMED_ID,
        "openid.return_to": return_to,
        "openid.response_nonce": nonce(),
        "openid.assoc_handle": "1234567890",
        "openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle",
        "openid.sig": "c2ln",
    }
    params.update(override)
    return params


def both_ids(value):
    return {"openid.claimed_id": value, "openid.identity": value}


def call_back(client, params):
    return client.get("/auth/callback", params=params, follow_redirects=False)


def assert_rejected(client, response, status):
    assert response.status_code == status
    assert "session_token" not in client.cookies
    assert client.get("/auth/me").json() is None


def test_login_binds_return_to_to_a_cookie(client):
    params = start_login(client)
    state = client.cookies["openid_state"]
    assert params["openid.return_to"] == auth._return_to(state)
    assert params["openid.return_to"].startswith(params["openid.realm"])


def test_successful_login(client, steam):
    return_to = start_login(client)["openid.return_to"]

    r = call_back(client, assertion(return_to))

    assert r.status_code == 307
    assert r.headers["location"] == auth.FRONTEND_BASE_URL
    assert "openid_state" not in client.cookies
    assert client.get("/auth/me").json() == {
        "steamid": STEAMID,
        "persona_name": "tester",
        "avatar_url": "https://example.invalid/a.jpg",
        "owned_games_count": 1,
    }
    (sent,) = steam.verified
    assert sent["openid.mode"] == "check_authentication"
    assert all(key.startswith("openid.") for key in sent)


@pytest.mark.parametrize(
    "override, status",
    [
        ({"openid.return_to": "https://other.example/auth/callback"}, 401),
        ({"openid.op_endpoint": "https://other.example/openid"}, 401),
        ({"openid.ns": "http://openid.net/signon/1.1"}, 401),
        ({"openid.signed": "signed,op_endpoint,identity,return_to,response_nonce,assoc_handle"}, 401),
        ({"openid.signed": "signed,op_endpoint,claimed_id,identity,response_nonce,assoc_handle"}, 401),
        # claimed_id와 identity를 같이 바꿔야 형식 검사만으로 걸리는지 확인된다
        (both_ids(f"https://other.example/openid/id/{STEAMID}"), 400),
        (both_ids(f"https://other.example/?u={CLAIMED_ID}"), 400),
        (both_ids(f"{CLAIMED_ID}/extra"), 400),
        ({"openid.identity": "https://steamcommunity.com/openid/id/1"}, 400),
        ({"openid.response_nonce": nonce(-timedelta(hours=1))}, 401),
        ({"openid.response_nonce": nonce(timedelta(hours=1))}, 401),
        ({"openid.response_nonce": "garbage"}, 401),
        ({"openid.mode": "cancel"}, 400),
    ],
)
def test_bad_assertion_is_rejected_before_asking_steam(client, steam, override, status):
    return_to = start_login(client)["openid.return_to"]

    r = call_back(client, assertion(return_to, **override))

    assert_rejected(client, r, status)
    assert steam.verified == []


@pytest.mark.parametrize("guessed_state", [None, "None", ""])
def test_callback_without_login_cookie_is_rejected(client, steam, guessed_state):
    """공격자가 자기 브라우저에서 받은 콜백 URL을 남에게 열게 해도 로그인되지 않는다.

    쿠키가 없으면 return_to에 무엇을 넣어도 거부해야 한다.
    """
    issued = start_login(client)["openid.return_to"]
    client.cookies.clear()
    return_to = issued if guessed_state is None else auth._return_to(guessed_state)

    assert_rejected(client, call_back(client, assertion(return_to)), 401)
    assert steam.verified == []


def test_return_to_of_another_login_attempt_is_rejected(client, steam):
    old_return_to = start_login(client)["openid.return_to"]
    start_login(client)  # 쿠키가 새 state로 바뀜

    assert_rejected(client, call_back(client, assertion(old_return_to)), 401)


@pytest.mark.parametrize(
    "verify_response, status",
    [
        (FakeResponse(text="ns:x\nis_valid:false\n"), 401),
        (FakeResponse(text="error: is_valid:true is not here"), 401),
        (FakeResponse(text="is_valid:true", status=500), 502),
        (requests.ConnectionError("down"), 502),
    ],
)
def test_steam_verification_failure_is_rejected(client, steam, verify_response, status):
    steam.verify_response = verify_response
    return_to = start_login(client)["openid.return_to"]

    assert_rejected(client, call_back(client, assertion(return_to)), status)


def test_response_nonce_cannot_be_reused(client, steam):
    return_to = start_login(client)["openid.return_to"]
    state = client.cookies["openid_state"]
    params = assertion(return_to)
    assert call_back(client, params).status_code == 307

    client.cookies.clear()
    client.cookies.set("openid_state", state)  # 쿠키까지 되살려 같은 응답을 재전송

    assert_rejected(client, call_back(client, params), 401)


def test_login_succeeds_when_steam_web_api_is_down_without_leaking_key(
    client, steam, monkeypatch, caplog
):
    monkeypatch.setattr(auth, "STEAM_API_KEY", "SECRETKEY")
    assert call_back(client, assertion(start_login(client)["openid.return_to"])).status_code == 307

    steam.api_down = True
    with caplog.at_level(logging.WARNING):
        r = call_back(client, assertion(
            start_login(client)["openid.return_to"],
            **{"openid.response_nonce": nonce() + "second"},
        ))

    assert r.status_code == 307
    me = client.get("/auth/me").json()
    assert me["persona_name"] == "tester"  # 조회 실패가 저장된 이름을 지우지 않음
    assert me["owned_games_count"] == 1
    assert "Steam API 실패" in caplog.text
    assert "SECRETKEY" not in caplog.text


def test_cookies_are_secure_when_served_over_https(client, monkeypatch):
    monkeypatch.setattr(auth, "COOKIE_SECURE", True)
    r = client.get("/auth/login", follow_redirects=False)
    assert "secure" in r.headers["set-cookie"].lower()
