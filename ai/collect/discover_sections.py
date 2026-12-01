"""웹사이트 섹션(신규 인기 급상승 / 인기 인디 / 최신 출시 반응 좋은 / 멀티플레이)에
맞춰 appid 전수 조사 대신 Steam 스토어 자체 검색 API로 후보를 추려서 games
테이블에 채운다.

`store.steampowered.com/search/results/`는 스토어 웹사이트 자체가 쓰는
검색 엔드포인트로, 한 번의 페이지네이션 호출(count=100)만으로 appid/이름/
출시일/리뷰 비율·수까지 같이 받아온다 (appid별 개별 appdetails 호출이 필요
없음). `category1=998`(게임)로 필터가 걸려 있어 DLC/사운드트랙/툴은 애초에
결과에 안 나온다.

섹션 정의:
  - trending    : filter=popularnew (Steam '신규 인기 급상승') 중 최근 1년 출시작
  - new_release : sort_by=Released_DESC, 리뷰 수 최소 기준으로 '반응 좋은'만
  - indie       : tags=492(Indie), sort_by=Reviews_DESC
  - multiplayer : tags=3859(Multiplayer), sort_by=Reviews_DESC

전체 후보를 합쳐 TOTAL_TARGET(기본 5,000)에서 자르고, 하나의 게임이 여러
섹션에 걸리면 games.sections에 콤마로 합쳐 기록한다 (예: "indie,multiplayer").
장르/태그/오너수 등 나머지 메타데이터는 이 스크립트가 채우지 않는다 —
enrich_selected.py가 sections가 채워진 행만 대상으로 이어서 보강한다.

시간이 지나면 의미가 없어지는 섹션(EXPIRING_SECTIONS)은 이번 검색 결과에 없는
게임에서 섹션을 뺀다 (남는 섹션이 없으면 'catalog' — 추천 대상에는 남는다).
검색을 끝까지 받지 못한 섹션은 빼지 않는다.
"""

import re
import sys
import time
from datetime import date, datetime, timezone
from html import unescape

from db import get_connection, prune_section, upsert_section_candidate
from net import FetchError, get_json

SEARCH_API = "https://store.steampowered.com/search/results/"
PAGE_SIZE = 100
REQUEST_DELAY_SEC = 1.5
TOTAL_TARGET = 5000
# indie/multiplayer는 게임의 속성이라 만료시키지 않는다.
EXPIRING_SECTIONS = {"trending", "new_release"}
# popularnew 검색 결과에는 출시된 지 오래된 게임도 섞여 온다 (2026-11 실측: 385개 중
# 1년 이내 120개, 리뷰 수 상위는 대부분 2007~2020년작). 섹션 이름("신규")에 맞게
# 최근 출시작만 남긴다.
MAX_AGE_DAYS = {"trending": 365}
RELEASE_DATE_FORMATS = ("%d %b, %Y", "%b %d, %Y")

SECTIONS = [
    # (섹션 키, 검색 파라미터, 섹션당 목표 개수, 리뷰 수 최소 기준, 리뷰 긍정률 최소 기준)
    ("trending", {"filter": "popularnew"}, 1200, 0, 0),
    ("new_release", {"sort_by": "Released_DESC"}, 1500, 5, 70),
    ("indie", {"tags": 492, "sort_by": "Reviews_DESC"}, 1500, 10, 0),
    ("multiplayer", {"tags": 3859, "sort_by": "Reviews_DESC"}, 1500, 10, 0),
]

ROW_SPLIT_RE = re.compile(r'(?=<a href="https://store\.steampowered\.com/app/)')
APPID_RE = re.compile(r'data-ds-appid="(\d+)"')
NAME_RE = re.compile(r'<span class="title">([^<]*)</span>')
RELEASED_RE = re.compile(
    r'search_released responsive_secondrow">\s*([^<]*?)\s*</div>', re.S
)
REVIEW_RE = re.compile(r"(\d+)% of the ([\d,]+) user reviews")

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def parse_results_html(html: str) -> list[dict]:
    rows = ROW_SPLIT_RE.split(html)
    parsed = []
    for row in rows:
        appid_match = APPID_RE.search(row)
        if not appid_match:
            continue
        name_match = NAME_RE.search(row)
        released_match = RELEASED_RE.search(row)
        review_match = REVIEW_RE.search(row)
        parsed.append(
            {
                "appid": int(appid_match.group(1)),
                # HTML에서 뽑은 값이라 &amp; 같은 문자 참조를 풀어야 한다
                "name": unescape(name_match.group(1)).strip() if name_match else "",
                "release_date": released_match.group(1).strip()
                if released_match
                else None,
                "review_pct": int(review_match.group(1)) if review_match else None,
                "review_count": int(review_match.group(2).replace(",", ""))
                if review_match
                else None,
            }
        )
    return parsed


def released_within(release_date: str | None, max_age_days: int, today: date) -> bool:
    """날짜를 읽지 못하면 True — 스토어의 표기 형식이 바뀌었을 때 섹션이 통째로 비지 않게."""
    for fmt in RELEASE_DATE_FORMATS:
        try:
            released = datetime.strptime(release_date or "", fmt).date()
        except ValueError:
            continue
        return (today - released).days <= max_age_days
    return True


def fetch_section(
    section_key: str,
    params: dict,
    target: int,
    min_reviews: int,
    min_review_pct: int = 0,
    max_age_days: int | None = None,
) -> tuple[list[dict], bool]:
    """(후보 목록, 끝까지 받았는지). 끝 = 목표 개수를 채웠거나 검색 결과를 다 넘김."""
    collected: list[dict] = []
    start = 0
    complete = False
    while len(collected) < target:
        query = {
            "query": "",
            "start": start,
            "count": PAGE_SIZE,
            "category1": 998,
            "infinite": 1,
            **params,
        }
        try:
            data = get_json(SEARCH_API, query, label=f"[{section_key}] start={start}")
        except FetchError as exc:
            print(f"  중단 — {exc}")
            break
        items = parse_results_html(data.get("results_html", ""))
        if not items:
            break

        for item in items:
            if min_reviews and (item["review_count"] or 0) < min_reviews:
                continue
            if min_review_pct and (item["review_pct"] or 0) < min_review_pct:
                continue
            if max_age_days and not released_within(
                item["release_date"], max_age_days, date.today()
            ):
                continue
            collected.append(item)

        start += PAGE_SIZE
        if "total_count" in data and start >= data["total_count"]:
            complete = True
            break
        time.sleep(REQUEST_DELAY_SEC)

    complete = complete or len(collected) >= target
    collected = collected[:target]
    print(f"  [{section_key}] {len(collected)}개 수집 (목표 {target})")
    return collected, complete


def main() -> None:
    conn = get_connection()
    now = datetime.now(timezone.utc).isoformat()

    seen_appids: set[int] = set()
    total_inserted = 0
    for section_key, params, target, min_reviews, min_review_pct in SECTIONS:
        if total_inserted >= TOTAL_TARGET:
            break
        print(f"섹션 수집 중: {section_key}")
        items, complete = fetch_section(
            section_key,
            params,
            target,
            min_reviews,
            min_review_pct,
            MAX_AGE_DAYS.get(section_key),
        )
        for item in items:
            if total_inserted >= TOTAL_TARGET and item["appid"] not in seen_appids:
                continue
            upsert_section_candidate(
                conn,
                item["appid"],
                item["name"],
                item["release_date"],
                item["review_pct"],
                item["review_count"],
                section_key,
                now,
            )
            if item["appid"] not in seen_appids:
                seen_appids.add(item["appid"])
                total_inserted += 1
        if section_key in EXPIRING_SECTIONS:
            if complete and items:
                pruned = prune_section(conn, section_key, {i["appid"] for i in items}, now)
                print(f"  [{section_key}] 목록에서 빠진 게임 {pruned}개의 섹션 해제")
            else:
                print(f"  [{section_key}] 결과를 끝까지 받지 못해 기존 섹션을 유지")
        conn.commit()
        time.sleep(REQUEST_DELAY_SEC)

    conn.close()
    if total_inserted == 0:
        raise SystemExit("섹션 후보를 하나도 받지 못했습니다 (네트워크 또는 스토어 응답 형식 확인).")
    print(f"섹션 후보 수집 완료: 고유 {total_inserted}개 (목표 {TOTAL_TARGET})")


if __name__ == "__main__":
    main()
