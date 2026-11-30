"""discover_sections.py가 뽑은 섹션 후보(sections IS NOT NULL)에 한해
SteamSpy appdetails로 genre/tags/price/owners를 보강한다.

전체 카탈로그가 아니라 이미 섹션 기준으로 추려진 수천 개만 대상이라 1req/sec로도
몇 시간이면 끝난다. genre와 tags가 모두 채워진 행은 대상에서 자동으로 빠지므로
중단 후 재실행해도 이어서 처리된다 (resumable).

tags가 빈 게임은 genre가 있어도 계속 대상이다 — SteamSpy가 아직 못 따라잡은
신작은 enrich_genre_fallback.py가 genre만 먼저 채우므로, SteamSpy에 태그가
생긴 뒤 실행에서 채운다. 끝내 태그가 안 생기는 게임은 실행할 때마다 다시
조회된다.
"""

import argparse
import sys
import time
from datetime import datetime, timezone

from db import get_connection, upsert_steamspy_game
from net import FailureGuard, FetchError, get_json

STEAMSPY_API = "https://steamspy.com/api.php"
REQUEST_DELAY_SEC = 1

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def pending_appids(conn) -> list[int]:
    rows = conn.execute(
        """
        SELECT appid FROM games
        WHERE sections IS NOT NULL AND is_active = 1
          AND (genre IS NULL OR genre = ''
               OR tags IS NULL OR tags IN ('', '{}', '[]'))
        ORDER BY appid
        """
    ).fetchall()
    return [row[0] for row in rows]


def fetch_game_details(appid: int) -> dict:
    return get_json(
        STEAMSPY_API,
        {"request": "appdetails", "appid": appid},
        label=f"appid={appid} steamspy",
        timeout=10,
    )


def main(limit: int | None) -> None:
    conn = get_connection()
    appids = pending_appids(conn)
    total_pending = len(appids)
    if limit:
        appids = appids[:limit]
    print(f"섹션 후보 중 보강 대상 {total_pending}개 중 이번 실행에서 {len(appids)}개 처리")

    guard = FailureGuard()
    filled = failed = 0
    for i, appid in enumerate(appids, start=1):
        try:
            details = fetch_game_details(appid)
        except FetchError as exc:
            print(f"  건너뜀 — {exc}")
            failed += 1
            guard.failure()
        else:
            guard.success()
            # SteamSpy에 아직 데이터가 없으면 아무것도 쓰지 않는다 (기본값 price/리뷰 0이
            # Store에서 가져올 값을 가리지 않게). 다음 실행에서 다시 시도한다.
            if details.get("genre") or details.get("tags"):
                upsert_steamspy_game(conn, details, datetime.now(timezone.utc).isoformat())
                conn.commit()
                filled += 1
        if i % 50 == 0 or i == len(appids):
            print(f"[{i}/{len(appids)}] 채워짐 {filled}개, 실패 {failed}개")
        time.sleep(REQUEST_DELAY_SEC)

    conn.close()
    print(
        f"이번 실행 완료: {len(appids)}개 처리 (채움 {filled}, 실패 {failed}), "
        f"남은 대상 {total_pending - len(appids)}개"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    main(limit=args.limit)
