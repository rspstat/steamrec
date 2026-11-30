"""섹션 후보의 헤더 이미지 주소를 games.header_image에 저장한다.

appid로 추측하는 구형 주소(steam/apps/{appid}/header.jpg)는 최근 게임에서 404가
난다 — 새 주소에는 해시가 들어간다 (2026-11-30 실측: 화면의 trending/
new_release 상위 12개 중 5~6개가 빈 이미지). IStoreBrowseService/GetItems가 주는
실제 주소를 쓴다.

게임사가 이미지를 바꾸면 주소도 바뀌므로 매번 전체를 갱신한다. 50개씩 조회해
수천 개라도 몇 분이면 끝난다.
"""

import argparse
import sys
import time
from datetime import datetime, timezone

from db import get_connection
from net import FailureGuard, FetchError
from store_items import BATCH_SIZE, get_store_items

ASSET_BASE_URL = "https://shared.akamai.steamstatic.com/store_item_assets/"
REQUEST_DELAY_SEC = 1.5

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def target_appids(conn) -> list[int]:
    rows = conn.execute(
        "SELECT appid FROM games WHERE sections IS NOT NULL ORDER BY appid"
    ).fetchall()
    return [row[0] for row in rows]


def header_url(item: dict) -> str | None:
    assets = item.get("assets") or {}
    template, header = assets.get("asset_url_format"), assets.get("header")
    if not template or not header or "${FILENAME}" not in template:
        return None
    return ASSET_BASE_URL + template.replace("${FILENAME}", header)


def fetch_header_urls(appids: list[int]) -> dict[int, str]:
    label = f"appid={appids[0]}~{appids[-1]} 이미지"
    items = get_store_items(appids, {"include_assets": True}, label)
    return {item["appid"]: url for item in items if (url := header_url(item))}


def main(limit: int | None) -> None:
    conn = get_connection()
    appids = target_appids(conn)
    if limit:
        appids = appids[:limit]
    print(f"이미지 주소 갱신 대상 {len(appids)}개")

    guard = FailureGuard()
    filled = failed = 0
    for start in range(0, len(appids), BATCH_SIZE):
        batch = appids[start : start + BATCH_SIZE]
        try:
            urls = fetch_header_urls(batch)
        except FetchError as exc:
            print(f"  건너뜀 — {exc}")
            failed += len(batch)
            guard.failure()
        else:
            guard.success()
            now = datetime.now(timezone.utc).isoformat()
            conn.executemany(
                "UPDATE games SET header_image = ?, last_updated_at = ? WHERE appid = ?",
                [(url, now, appid) for appid, url in urls.items()],
            )
            conn.commit()
            filled += len(urls)
        print(f"[{start + len(batch)}/{len(appids)}] 저장 {filled}개, 실패 {failed}개")
        time.sleep(REQUEST_DELAY_SEC)

    conn.close()
    print(
        f"이번 실행 완료: {len(appids)}개 처리 (저장 {filled}, 실패 {failed}), "
        f"이미지 없음 {len(appids) - filled - failed}개"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    main(limit=args.limit)
