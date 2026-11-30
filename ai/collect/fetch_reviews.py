"""NLP 임베딩/감성분석용 리뷰 본문을 큐레이션된 게임(sections IS NOT NULL)에 대해 수집한다.

Steam Web API의 IUserReviewsService/GetAppReviews를 쓴다 (API 키 불필요). 예전에
쓰던 store.steampowered.com/appreviews는 2026-10 폐기되어 스토어 첫 화면으로
리다이렉트된다.

파라미터는 input_json으로 보낸다. 옛 API의 문자열 값("all" 등)은 조용히 무시되고
영어 리뷰만 오므로 주의. filter/day_range를 생략하면 최근 기간(응답의
day_range_used, 보통 30일이며 리뷰가 적으면 Steam이 늘림)의 도움순이라 긍정/부정이
섞여 온다 (2026-11-30 실측: 20개 중 긍정 15~18개). day_range=0(전체 기간)으로
주면 긍정 리뷰만 오는 경우가 많아 쓰지 않는다.

voted_up이 이미 리뷰 단위의 긍/부정 라벨이라 별도 감성분류기 학습 없이도
"세부 불만 포인트"는 voted_up=false 리뷰만 모아서 바로 분석 가능하다.

게임당 1회 요청이라 수천 개를 돌아도 몇 시간이면 끝난다. 이미 리뷰가 있는 게임은
대상에서 자동으로 빠지므로 재실행해도 이어서 처리된다 (resumable).
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone

from db import get_connection, insert_reviews
from net import FailureGuard, FetchError, get_json

REVIEWS_API = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"
REQUEST_DELAY_SEC = 1.5
REVIEWS_PER_GAME = 20
ALL_PURCHASES = 1  # purchase_type: 0=Steam 구매, 1=전체, 2=Steam 외 구매
ALL_REVIEW_TYPES = 0  # review_type: 0=전체, 1=긍정, 2=부정

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def pending_appids(conn) -> list[int]:
    rows = conn.execute(
        """
        SELECT g.appid FROM games g
        WHERE g.sections IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM reviews r WHERE r.appid = g.appid)
        ORDER BY g.appid
        """
    ).fetchall()
    return [row[0] for row in rows]


def fetch_reviews_for(appid: int) -> list[dict]:
    """리뷰가 없는 게임은 []. 요청이 실패하거나 응답 형식이 다르면 FetchError."""
    query = {
        "appid": appid,
        "languages": ["all"],
        "review_type": ALL_REVIEW_TYPES,
        "purchase_type": ALL_PURCHASES,
        "num_per_page": REVIEWS_PER_GAME,
    }
    data = get_json(REVIEWS_API, {"input_json": json.dumps(query)}, label=f"appid={appid} reviews")
    if not isinstance(data, dict) or not isinstance(data.get("response"), dict):
        raise FetchError(f"appid={appid} reviews: 응답에 'response' 객체가 없음")
    return data["response"].get("reviews", [])


def main(limit: int | None) -> None:
    conn = get_connection()
    appids = pending_appids(conn)
    total_pending = len(appids)
    if limit:
        appids = appids[:limit]
    print(f"리뷰 수집 대상 {total_pending}개 중 이번 실행에서 {len(appids)}개 처리")

    guard = FailureGuard()
    total_reviews = failed = 0
    for i, appid in enumerate(appids, start=1):
        try:
            reviews = fetch_reviews_for(appid)
        except FetchError as exc:
            print(f"  건너뜀 — {exc}")
            failed += 1
            guard.failure()
        else:
            guard.success()
            if reviews:
                insert_reviews(conn, appid, reviews, datetime.now(timezone.utc).isoformat())
                conn.commit()
                total_reviews += len(reviews)

        if i % 50 == 0 or i == len(appids):
            print(f"[{i}/{len(appids)}] 누적 리뷰 {total_reviews}건, 실패 {failed}개")
        time.sleep(REQUEST_DELAY_SEC)

    conn.close()
    print(
        f"이번 실행 완료: {len(appids)}개 게임, 리뷰 {total_reviews}건 수집 (실패 {failed}). "
        f"남은 대상 {total_pending - len(appids)}개"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    main(limit=args.limit)
