"""태그가 빈 섹션 후보를 Steam 공식 Web API의 유저 태그로 보강한다.

SteamSpy는 비교적 최근 게임에 genre만 주고 태그는 비워 두는 경우가 많다
(2026-11-30 실측: 섹션 후보 4,504개 중 1,338개, 출시작 상위권의 대작 포함).
태그는 추천의 주 신호이자 평가의 정답이라, API 키가 필요 없는 아래 둘로 채운다.

  - IStoreBrowseService/GetItems : 게임별 태그 id와 가중치 (여러 게임을 한 번에)
  - IStoreService/GetTagList     : 태그 id → 이름

태그 이름 체계는 SteamSpy와 같다 (두 출처가 모두 있는 게임 100개의 태그 이름
자카드 평균 0.96). 값은 SteamSpy와 같은 {이름: 가중치} 형태지만 가중치의 척도는
다르다 — 파이프라인과 backend는 이름만 쓴다. 이미 태그가 있는 게임은 건드리지
않으므로 재실행해도 남은 것만 처리한다 (resumable).
"""

import argparse
import sys
import time
from datetime import datetime, timezone

from db import fill_missing_tags, get_connection
from net import FailureGuard, FetchError, get_json
from store_items import BATCH_SIZE, get_store_items, response_object

TAG_LIST_API = "https://api.steampowered.com/IStoreService/GetTagList/v1/"
TAGS_PER_GAME = 20
REQUEST_DELAY_SEC = 1.5

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def pending_appids(conn) -> list[int]:
    rows = conn.execute(
        """
        SELECT appid FROM games
        WHERE sections IS NOT NULL AND is_active = 1
          AND (tags IS NULL OR tags IN ('', '{}', '[]'))
        ORDER BY appid
        """
    ).fetchall()
    return [row[0] for row in rows]


def fetch_tag_names() -> dict[int, str]:
    data = get_json(TAG_LIST_API, {"language": "english"}, label="태그 이름 목록")
    tags = response_object(data, "태그 이름 목록").get("tags", [])
    names = {t["tagid"]: t["name"] for t in tags}
    if not names:
        raise FetchError("태그 이름 목록이 비어 있음")
    return names


def fetch_tags(appids: list[int], names: dict[int, str]) -> dict[int, dict[str, int]]:
    """appid → {태그 이름: 가중치}. 태그가 없는 게임은 결과에서 빠진다."""
    label = f"appid={appids[0]}~{appids[-1]} 태그"
    items = get_store_items(appids, {"include_tag_count": TAGS_PER_GAME}, label)
    result: dict[int, dict[str, int]] = {}
    for item in items:
        tags = {
            names[t["tagid"]]: t.get("weight", 0)
            for t in item.get("tags", [])
            if t.get("tagid") in names
        }
        if tags:
            result[item["appid"]] = tags
    return result


def main(limit: int | None) -> None:
    conn = get_connection()
    appids = pending_appids(conn)
    total_pending = len(appids)
    if limit:
        appids = appids[:limit]
    print(f"태그 보강 대상 {total_pending}개 중 이번 실행에서 {len(appids)}개 처리")
    if not appids:
        conn.close()
        return

    try:
        names = fetch_tag_names()
    except FetchError as exc:
        raise SystemExit(f"중단 — {exc}") from exc

    guard = FailureGuard()
    filled = failed = 0
    for start in range(0, len(appids), BATCH_SIZE):
        batch = appids[start : start + BATCH_SIZE]
        try:
            found = fetch_tags(batch, names)
        except FetchError as exc:
            print(f"  건너뜀 — {exc}")
            failed += len(batch)
            guard.failure()
        else:
            guard.success()
            now = datetime.now(timezone.utc).isoformat()
            for appid, tags in found.items():
                fill_missing_tags(conn, appid, tags, now)
            conn.commit()
            filled += len(found)
        print(f"[{start + len(batch)}/{len(appids)}] 채워짐 {filled}개, 실패 {failed}개")
        time.sleep(REQUEST_DELAY_SEC)

    conn.close()
    print(
        f"이번 실행 완료: {len(appids)}개 처리 (채움 {filled}, 실패 {failed}), "
        f"태그 없음 {len(appids) - filled - failed}개"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    main(limit=args.limit)
