"""수집 스크립트용 외부 API 호출 헬퍼 (재시도 + 연속 실패 시 중단).

SteamSpy/Steam Store는 가끔 빈 응답, 502/504, 429(요청 제한)를 준다. 재시도가 없으면
몇 시간짜리 수집이 예외 하나로 통째로 죽는다.
"""

import time
from typing import Any

import requests

MAX_RETRIES = 3
BACKOFF_SEC = 3.0
RATE_LIMIT_WAIT_SEC = 60.0
MAX_CONSECUTIVE_FAILURES = 10


class FetchError(Exception):
    """재시도를 다 써도 정상 응답을 받지 못함."""


def get_json(url: str, params: dict, *, label: str, timeout: float = 15) -> Any:
    """GET 응답의 JSON. 네트워크/HTTP/JSON 오류는 MAX_RETRIES번까지 재시도 후 FetchError."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            print(f"  {label} 시도 {attempt}/{MAX_RETRIES} 실패: {exc}")
            if attempt == MAX_RETRIES:
                raise FetchError(f"{label}: {MAX_RETRIES}번 모두 실패") from exc
            response = getattr(exc, "response", None)
            rate_limited = response is not None and response.status_code == 429
            time.sleep(RATE_LIMIT_WAIT_SEC if rate_limited else BACKOFF_SEC * attempt)


class FailureGuard:
    """연속 실패가 limit번이면 중단한다 — 서비스 장애/차단 상태에서 수천 건을 헛돌지 않게.

    수집 스크립트는 resumable이라, 중단 후 다시 실행하면 남은 것부터 이어서 처리된다.
    """

    def __init__(self, limit: int = MAX_CONSECUTIVE_FAILURES) -> None:
        self.limit = limit
        self.count = 0

    def success(self) -> None:
        self.count = 0

    def failure(self) -> None:
        self.count += 1
        if self.count >= self.limit:
            raise SystemExit(
                f"연속 {self.limit}건 실패 — 서비스 장애로 보고 중단합니다. "
                "다시 실행하면 남은 대상부터 이어서 처리합니다."
            )
