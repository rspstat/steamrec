"""Steam OpenID 2.0 로그인.

Steam은 OAuth가 아니라 OpenID 2.0을 쓴다 — 구글/페이스북처럼 개발자 포털에
앱을 등록하고 client_id를 받는 절차가 없고, STEAM_API_KEY만 있으면 된다.
steamcommunity.com/openid/login으로 리다이렉트했다가 돌아오는 방식이고,
콜백에서 steamid64를 얻으면 GetOwnedGames로 그 유저의 보유 게임(라이브러리)을
수집해 저장한다. CF(협업 필터링)에 필요한 유저-게임 상호작용 데이터가
여기서부터 쌓인다.

콜백은 누구나 아무 값이나 넣어 호출할 수 있으므로 아래를 모두 확인한다.
Steam의 서명 확인(check_authentication)만으로는 부족하다 — 다른 사이트가 받은
로그인 응답도 서명 자체는 유효하기 때문이다.

  - return_to가 이 사이트가 이 브라우저에 발급한 값과 같음
    (/login에서 state를 만들어 쿠키와 return_to에 함께 넣는다)
  - 응답을 보낸 곳(op_endpoint)이 Steam이고, 핵심 필드가 서명에 포함됨
  - claimed_id가 Steam의 ID 형식이고 identity와 같음
  - response_nonce가 최근 값이고 처음 쓰임
  - 위 내용에 대해 Steam이 is_valid:true라고 답함
"""

import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import requests
from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from app.core import user_db
from app.core.config import (
    BACKEND_PUBLIC_BASE_URL,
    COOKIE_SECURE,
    FRONTEND_BASE_URL,
    STEAM_API_KEY,
)
from app.schemas.user import User

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)

STEAM_OPENID_URL = "https://steamcommunity.com/openid/login"
OPENID_NS = "http://specs.openid.net/auth/2.0"
CLAIMED_ID_RE = re.compile(r"https?://steamcommunity\.com/openid/id/([0-9]{1,20})")
# OpenID 2.0 §10.1: 서명에 반드시 포함돼야 하는 필드
REQUIRED_SIGNED_FIELDS = {
    "op_endpoint",
    "claimed_id",
    "identity",
    "return_to",
    "response_nonce",
    "assoc_handle",
}
SESSION_COOKIE = "session_token"
STATE_COOKIE = "openid_state"
STATE_MAX_AGE_SEC = 60 * 10
# response_nonce 시각의 허용 오차 (Steam과 이 서버의 시계 차이 포함)
NONCE_MAX_AGE = timedelta(minutes=10)


def _return_to(state: str) -> str:
    return f"{BACKEND_PUBLIC_BASE_URL}/auth/callback?{urlencode({'state': state})}"


@router.get("/login")
def login() -> RedirectResponse:
    state = secrets.token_urlsafe(24)
    params = {
        "openid.ns": OPENID_NS,
        "openid.mode": "checkid_setup",
        "openid.return_to": _return_to(state),
        "openid.realm": FRONTEND_BASE_URL,
        "openid.identity": "http://specs.openid.net/auth/2.0/identifier_select",
        "openid.claimed_id": "http://specs.openid.net/auth/2.0/identifier_select",
    }
    redirect = RedirectResponse(f"{STEAM_OPENID_URL}?{urlencode(params)}")
    redirect.set_cookie(
        key=STATE_COOKIE,
        value=state,
        httponly=True,
        samesite="lax",
        secure=COOKIE_SECURE,
        max_age=STATE_MAX_AGE_SEC,
    )
    return redirect


@router.get("/callback")
def callback(
    request: Request, openid_state: str | None = Cookie(default=None)
) -> RedirectResponse:
    params = dict(request.query_params)
    steamid = _check_assertion(params, openid_state)
    _verify_with_steam(params)

    conn = user_db.get_connection()
    try:
        if not user_db.consume_nonce(
            conn, params["openid.response_nonce"], keep=NONCE_MAX_AGE * 2
        ):
            raise HTTPException(status_code=401, detail="이미 사용된 로그인 응답입니다")

        persona_name, avatar_url = _fetch_player_summary(steamid)
        user_db.upsert_user(conn, steamid, persona_name, avatar_url)
        token = user_db.create_session(conn, steamid)

        owned_games = _fetch_owned_games(steamid)
        if owned_games:
            user_db.save_owned_games(conn, steamid, owned_games)
    finally:
        conn.close()

    redirect = RedirectResponse(FRONTEND_BASE_URL)
    redirect.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        secure=COOKIE_SECURE,
        max_age=60 * 60 * 24 * 30,
    )
    redirect.delete_cookie(STATE_COOKIE)
    return redirect


def _check_assertion(params: dict[str, str], state: str | None) -> str:
    """Steam에 물어보기 전에 확인할 수 있는 것들. 통과하면 steamid를 반환."""
    if params.get("openid.mode") != "id_res":
        raise HTTPException(status_code=400, detail="Invalid OpenID response")
    if not state:
        raise HTTPException(
            status_code=401,
            detail=f"로그인 요청이 만료됐습니다. {FRONTEND_BASE_URL} 에서 다시 로그인해 주세요",
        )
    if params.get("openid.return_to") != _return_to(state):
        raise HTTPException(status_code=401, detail="이 로그인 요청에 대한 응답이 아닙니다")
    if (
        params.get("openid.ns") != OPENID_NS
        or params.get("openid.op_endpoint") != STEAM_OPENID_URL
    ):
        raise HTTPException(status_code=401, detail="Steam의 로그인 응답이 아닙니다")
    if not REQUIRED_SIGNED_FIELDS <= set(params.get("openid.signed", "").split(",")):
        raise HTTPException(status_code=401, detail="로그인 응답의 서명 범위가 부족합니다")

    claimed_id = params.get("openid.claimed_id", "")
    match = CLAIMED_ID_RE.fullmatch(claimed_id)
    if not match or params.get("openid.identity") != claimed_id:
        raise HTTPException(status_code=400, detail="Could not parse steamid from claimed_id")
    if not _is_fresh_nonce(params.get("openid.response_nonce", "")):
        raise HTTPException(status_code=401, detail="만료된 로그인 응답입니다")
    return match.group(1)


def _is_fresh_nonce(nonce: str) -> bool:
    """nonce는 'YYYY-MM-DDTHH:MM:SSZ' + 임의 문자열 (OpenID 2.0 §10.1)."""
    try:
        issued = datetime.strptime(nonce[:20], "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    age = datetime.now(timezone.utc) - issued.replace(tzinfo=timezone.utc)
    return abs(age) <= NONCE_MAX_AGE


def _verify_with_steam(params: dict[str, str]) -> None:
    payload = {k: v for k, v in params.items() if k.startswith("openid.")}
    payload["openid.mode"] = "check_authentication"
    try:
        resp = requests.post(STEAM_OPENID_URL, data=payload, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("Steam OpenID 확인 요청 실패: %s", type(exc).__name__)
        raise HTTPException(
            status_code=502, detail="Steam에 로그인 확인을 요청하지 못했습니다"
        ) from exc
    if "is_valid:true" not in resp.text.splitlines():
        raise HTTPException(status_code=401, detail="OpenID verification failed")


@router.get("/me", response_model=User | None)
def me(session_token: str | None = Cookie(default=None)) -> User | None:
    if not session_token:
        return None
    conn = user_db.get_connection()
    steamid = user_db.get_steamid_from_session(conn, session_token)
    if not steamid:
        conn.close()
        return None
    row = conn.execute("SELECT * FROM users WHERE steamid = ?", (steamid,)).fetchone()
    owned_count = conn.execute(
        "SELECT COUNT(*) FROM owned_games WHERE steamid = ?", (steamid,)
    ).fetchone()[0]
    conn.close()
    if row is None:
        return None
    return User(
        steamid=row["steamid"],
        persona_name=row["persona_name"],
        avatar_url=row["avatar_url"],
        owned_games_count=owned_count,
    )


@router.post("/logout")
def logout(response: Response, session_token: str | None = Cookie(default=None)) -> dict:
    if session_token:
        conn = user_db.get_connection()
        user_db.delete_session(conn, session_token)
        conn.close()
    response.delete_cookie(SESSION_COOKIE)
    return {"status": "ok"}


def _steam_api_response(url: str, params: dict, timeout: float) -> dict:
    """Steam Web API의 'response' 객체. 실패하면 빈 dict — 로그인 자체는 막지 않는다.

    요청 URL에 API 키가 들어가므로 예외 메시지는 로그에 남기지 않는다.
    """
    try:
        resp = requests.get(url, params={"key": STEAM_API_KEY, **params}, timeout=timeout)
        resp.raise_for_status()
        return resp.json().get("response", {})
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Steam API 실패 (%s): %s", url, type(exc).__name__)
        return {}


def _fetch_player_summary(steamid: str) -> tuple[str | None, str | None]:
    response = _steam_api_response(
        "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/",
        {"steamids": steamid},
        timeout=15,
    )
    players = response.get("players", [])
    if not players:
        return None, None
    return players[0].get("personaname"), players[0].get("avatarfull")


def _fetch_owned_games(steamid: str) -> list[dict]:
    response = _steam_api_response(
        "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/",
        {"steamid": steamid, "include_appinfo": 1, "include_played_free_games": 1},
        timeout=30,
    )
    return response.get("games", [])
