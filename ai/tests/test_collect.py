"""수집 로직 테스트 — 임시 SQLite를 쓰고 네트워크 호출은 대체한다."""

import json
import re
from datetime import date
from pathlib import Path

import pytest
import requests

import db
import discover_sections
import enrich_images
import enrich_selected
import enrich_tags
import fetch_reviews
import net
import repair_html_names
import store_items

NOW = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "games.db")
    connection = db.get_connection()
    yield connection
    connection.close()


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr("time.sleep", waits.append)
    return waits


def add_candidate(conn, appid, section="trending"):
    db.upsert_section_candidate(conn, appid, f"g{appid}", None, 90, 10, section, NOW)
    conn.commit()


def column(conn, appid, name):
    return conn.execute(f"SELECT {name} FROM games WHERE appid = ?", (appid,)).fetchone()[0]


def spy(appid, genre="", tags=None, **extra):
    return {"appid": appid, "name": f"g{appid}", "genre": genre, "tags": tags or [], **extra}


# --- SteamSpy upsert ----------------------------------------------------


@pytest.mark.parametrize("empty_tags", [[], {}, None])
def test_empty_steamspy_values_do_not_overwrite(conn, empty_tags):
    add_candidate(conn, 1)
    db.upsert_steamspy_game(conn, spy(1, "RPG", {"RPG": 5}, price="999"), NOW)
    db.upsert_steamspy_game(
        conn, {"appid": 1, "name": "", "genre": "", "tags": empty_tags, "price": None}, NOW
    )

    assert column(conn, 1, "name") == "g1"
    assert column(conn, 1, "genre") == "RPG"
    assert json.loads(column(conn, 1, "tags")) == {"RPG": 5}
    assert column(conn, 1, "price") == 999


def test_new_steamspy_values_replace_old(conn):
    add_candidate(conn, 1)
    db.upsert_steamspy_game(conn, spy(1, "RPG", {"RPG": 5}, price="999"), NOW)
    db.upsert_steamspy_game(conn, spy(1, "Action", {"Action": 9}, price="499"), NOW)

    assert column(conn, 1, "genre") == "Action"
    assert json.loads(column(conn, 1, "tags")) == {"Action": 9}
    assert column(conn, 1, "price") == 499


# --- 태그 보강 대상 ------------------------------------------------------


def test_game_filled_by_store_fallback_stays_pending_until_tags_arrive(conn):
    add_candidate(conn, 1)
    db.upsert_store_genre_fallback(conn, 1, "Action", 999, None, NOW)
    assert enrich_selected.pending_appids(conn) == [1]

    db.upsert_steamspy_game(conn, spy(1, "Action", {"Roguelike": 3}), NOW)
    assert enrich_selected.pending_appids(conn) == []


@pytest.mark.parametrize("tags", [None, "", "{}", "[]"])
def test_every_empty_tag_form_is_pending(conn, tags):
    add_candidate(conn, 1)
    conn.execute("UPDATE games SET genre = 'RPG', tags = ?", (tags,))
    assert enrich_selected.pending_appids(conn) == [1]


def test_inactive_and_non_section_games_are_not_pending(conn):
    add_candidate(conn, 1)
    conn.execute("UPDATE games SET is_active = 0")
    db.upsert_new_appid(conn, 2, "g2", 0, NOW)
    assert enrich_selected.pending_appids(conn) == []


def test_enrich_does_not_write_when_steamspy_has_no_data(conn, monkeypatch):
    add_candidate(conn, 1)
    db.upsert_store_genre_fallback(conn, 1, "Action", None, None, NOW)
    conn.commit()
    monkeypatch.setattr(
        enrich_selected,
        "fetch_game_details",
        lambda appid: spy(appid, price="0", positive=0, negative=0),
    )

    enrich_selected.main(limit=None)

    assert column(conn, 1, "price") is None  # SteamSpy의 기본값 0이 "무료"로 저장되지 않음
    assert column(conn, 1, "genre") == "Action"


def test_enrich_skips_failed_game_and_continues(conn, monkeypatch):
    add_candidate(conn, 1)
    add_candidate(conn, 2)

    def fake(appid):
        if appid == 1:
            raise net.FetchError("boom")
        return spy(appid, "RPG", {"RPG": 1})

    monkeypatch.setattr(enrich_selected, "fetch_game_details", fake)
    enrich_selected.main(limit=None)

    assert column(conn, 1, "genre") is None
    assert column(conn, 2, "genre") == "RPG"


def test_enrich_aborts_after_consecutive_failures(conn, monkeypatch):
    for appid in range(1, 30):
        add_candidate(conn, appid)
    calls = []

    def fake(appid):
        calls.append(appid)
        raise net.FetchError("down")

    monkeypatch.setattr(enrich_selected, "fetch_game_details", fake)
    with pytest.raises(SystemExit):
        enrich_selected.main(limit=None)
    assert len(calls) == net.MAX_CONSECUTIVE_FAILURES


def test_failure_guard_counts_only_consecutive_failures():
    guard = net.FailureGuard(limit=2)
    guard.failure()
    guard.success()
    guard.failure()
    with pytest.raises(SystemExit):
        guard.failure()


# --- 재시도 --------------------------------------------------------------


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code, self._payload = status, payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def respond_with(monkeypatch, *responses):
    queue = list(responses)

    def fake_get(url, params=None, timeout=None):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(net.requests, "get", fake_get)


def test_get_json_retries_until_success(monkeypatch, no_sleep):
    respond_with(
        monkeypatch,
        requests.ConnectionError("reset"),
        FakeResponse(200, None),
        FakeResponse(200, {"ok": 1}),
    )
    assert net.get_json("u", {}, label="t") == {"ok": 1}
    assert no_sleep == [net.BACKOFF_SEC, net.BACKOFF_SEC * 2]


def test_get_json_waits_longer_when_rate_limited(monkeypatch, no_sleep):
    respond_with(monkeypatch, FakeResponse(429), FakeResponse(200, {}))
    net.get_json("u", {}, label="t")
    assert no_sleep == [net.RATE_LIMIT_WAIT_SEC]


def test_get_json_raises_after_max_retries(monkeypatch):
    respond_with(monkeypatch, *[FakeResponse(502)] * net.MAX_RETRIES)
    with pytest.raises(net.FetchError):
        net.get_json("u", {}, label="t")


# --- Steam 공식 태그 ------------------------------------------------------


def fake_steam_tags(requested: list):
    def fake(url, params, **kwargs):
        if url == enrich_tags.TAG_LIST_API:
            names = [{"tagid": 1, "name": "RPG"}, {"tagid": 2, "name": "Co-op"}]
            return {"response": {"tags": names}}
        ids = [i["appid"] for i in json.loads(params["input_json"])["ids"]]
        requested.append(ids)
        items = [
            {
                "appid": a,
                "tags": [
                    {"tagid": 2, "weight": 9},
                    {"tagid": 1, "weight": 5},
                    {"tagid": 999, "weight": 1},  # 이름을 모르는 태그
                ],
            }
            for a in ids
            if a != 3  # 3번은 태그가 없는 게임
        ]
        return {"response": {"store_items": items}}

    return fake


def test_enrich_tags_fills_only_missing_tags_in_batches(conn, monkeypatch):
    for appid in (1, 2, 3, 4):
        add_candidate(conn, appid)
    db.upsert_steamspy_game(conn, spy(4, "RPG", {"Keep": 1}), NOW)
    conn.commit()
    requested: list = []
    fake = fake_steam_tags(requested)
    monkeypatch.setattr(enrich_tags, "get_json", fake)  # 태그 이름 목록
    monkeypatch.setattr(store_items, "get_json", fake)  # 게임별 태그
    monkeypatch.setattr(enrich_tags, "BATCH_SIZE", 2)

    enrich_tags.main(limit=None)

    assert requested == [[1, 2], [3]]
    assert json.loads(column(conn, 1, "tags")) == {"Co-op": 9, "RPG": 5}
    assert column(conn, 3, "tags") is None
    assert json.loads(column(conn, 4, "tags")) == {"Keep": 1}
    assert enrich_tags.pending_appids(conn) == [3]


def test_fill_missing_tags_never_overwrites(conn):
    add_candidate(conn, 1)
    db.fill_missing_tags(conn, 1, {"A": 1}, NOW)
    db.fill_missing_tags(conn, 1, {"B": 1}, NOW)
    assert json.loads(column(conn, 1, "tags")) == {"A": 1}


@pytest.mark.parametrize("payload", [{}, {"response": {}}, {"response": {"tags": []}}])
def test_enrich_tags_stops_when_tag_names_unavailable(conn, monkeypatch, payload):
    add_candidate(conn, 1)
    monkeypatch.setattr(enrich_tags, "get_json", lambda *a, **k: payload)
    with pytest.raises(SystemExit):
        enrich_tags.main(limit=None)


def test_enrich_images_stores_hashed_urls_and_refreshes_them(conn, monkeypatch):
    for appid in (1, 2, 3):
        add_candidate(conn, appid)
    version = {"value": "aaa"}

    def fake(url, params, **kwargs):
        ids = [i["appid"] for i in json.loads(params["input_json"])["ids"]]
        assets = {
            "asset_url_format": "steam/apps/1/${FILENAME}?t=9",
            "header": f"{version['value']}/header.jpg",
        }
        # 2번은 이미지 정보가 없는 게임
        return {
            "response": {
                "store_items": [{"appid": a, "assets": assets if a != 2 else {}} for a in ids]
            }
        }

    monkeypatch.setattr(store_items, "get_json", fake)
    enrich_images.main(limit=None)
    base = enrich_images.ASSET_BASE_URL
    assert column(conn, 1, "header_image") == f"{base}steam/apps/1/aaa/header.jpg?t=9"
    assert column(conn, 2, "header_image") is None

    version["value"] = "bbb"
    enrich_images.main(limit=None)
    assert column(conn, 1, "header_image") == f"{base}steam/apps/1/bbb/header.jpg?t=9"


def test_scheduler_pipeline_scripts_exist():
    """파이프라인에 적힌 스크립트가 실제 경로에 있어야 한다 (README 경로 오류 재발 방지)."""
    root = Path(__file__).resolve().parents[1]
    source = (root / "scheduler.py").read_text(encoding="utf-8")
    entries = re.findall(r'\((COLLECT|FEATURES|MODELS)_DIR, "([\w.]+)"\)', source)
    assert len(entries) >= 9
    for folder, script in entries:
        assert (root / folder.lower() / script).is_file(), script


def test_readme_pipeline_commands_point_at_real_scripts():
    root = Path(__file__).resolve().parents[2]
    readme = (root / "README.md").read_text(encoding="utf-8")
    lines = re.findall(r"^\(cd (ai/\w+) && (.+)\)$", readme, re.M)
    assert lines
    for folder, command in lines:
        for script in re.findall(r"python (\w+\.py)", command):
            assert (root / folder / script).is_file(), f"{folder}/{script}"


# --- 리뷰 -----------------------------------------------------------------


def review(rid, up=True):
    return {
        "recommendationid": rid,
        "review": f"text {rid}",
        "voted_up": up,
        "votes_up": 3,
        "language": "koreana",
        "author": {"playtime_forever": 42},
    }


def test_reviews_request_asks_for_all_languages_and_purchases(monkeypatch):
    sent = {}

    def fake(url, params, **kwargs):
        sent.update(url=url, query=json.loads(params["input_json"]))
        return {"response": {"reviews": [review("a")]}}

    monkeypatch.setattr(fetch_reviews, "get_json", fake)

    assert fetch_reviews.fetch_reviews_for(7) == [review("a")]
    assert sent["url"].endswith("/IUserReviewsService/GetAppReviews/v1/")
    # 문자열 "all"은 새 API에서 조용히 무시된다 — 배열/정수여야 한다
    assert sent["query"] == {
        "appid": 7,
        "languages": ["all"],
        "review_type": 0,
        "purchase_type": 1,
        "num_per_page": fetch_reviews.REVIEWS_PER_GAME,
    }


def test_reviews_are_stored(conn, monkeypatch):
    add_candidate(conn, 1)
    add_candidate(conn, 2)
    responses = {1: [review("a"), review("b", up=False)], 2: []}
    monkeypatch.setattr(fetch_reviews, "fetch_reviews_for", responses.__getitem__)

    fetch_reviews.main(limit=None)

    rows = conn.execute(
        "SELECT appid, recommendationid, voted_up, playtime_forever, language FROM reviews ORDER BY 2"
    ).fetchall()
    assert rows == [(1, "a", 1, 42, "koreana"), (1, "b", 0, 42, "koreana")]
    assert fetch_reviews.pending_appids(conn) == [2]


@pytest.mark.parametrize("payload", [{}, {"success": 1}, [], {"response": None}])
def test_unexpected_review_response_is_a_failure(monkeypatch, payload):
    monkeypatch.setattr(fetch_reviews, "get_json", lambda *a, **k: payload)
    with pytest.raises(net.FetchError):
        fetch_reviews.fetch_reviews_for(1)


def test_reviews_abort_when_endpoint_is_gone(conn, monkeypatch):
    """API가 폐기돼 모든 요청이 실패하면 몇 시간 헛돌지 않고 실패로 끝난다."""
    for appid in range(1, 30):
        add_candidate(conn, appid)
    respond_with(monkeypatch, *[FakeResponse(200, None)] * 100)

    with pytest.raises(SystemExit):
        fetch_reviews.main(limit=None)


# --- 섹션 만료 -----------------------------------------------------------


def test_prune_section_removes_only_missing_games(conn):
    add_candidate(conn, 1, "trending")
    add_candidate(conn, 2, "trending")
    add_candidate(conn, 2, "indie")
    add_candidate(conn, 3, "trending")

    assert db.prune_section(conn, "trending", {3}, NOW) == 2

    assert column(conn, 1, "sections") == "catalog"  # 추천 대상(sections IS NOT NULL)에는 남음
    assert column(conn, 2, "sections") == "indie"
    assert column(conn, 3, "sections") == "trending"


def search_page(appids, total):
    html = "".join(
        f'<a href="https://store.steampowered.com/app/{a}/" data-ds-appid="{a}">'
        f'<span class="title">g{a}</span>'
        f'<span data-tooltip-html="95% of the 100 user reviews"></span></a>'
        for a in appids
    )
    return {"results_html": html, "total_count": total}


def test_fetch_section_complete_when_results_exhausted(monkeypatch):
    monkeypatch.setattr(discover_sections, "get_json", lambda *a, **k: search_page([1, 2], 2))
    items, complete = discover_sections.fetch_section("trending", {}, 50, 0)
    assert [i["appid"] for i in items] == [1, 2]
    assert complete


@pytest.mark.parametrize("second", ["error", "empty", "no_total"])
def test_fetch_section_incomplete_on_broken_pagination(monkeypatch, second):
    def fake(url, params, **kwargs):
        if params["start"] == 0:
            return search_page([1], 500)
        if second == "error":
            raise net.FetchError("boom")
        if second == "empty":
            return search_page([], 500)
        return {"results_html": ""}

    monkeypatch.setattr(discover_sections, "get_json", fake)
    items, complete = discover_sections.fetch_section("trending", {}, 50, 0)
    assert [i["appid"] for i in items] == [1]
    assert not complete


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Mount &amp; Blade", "Mount & Blade"),
        ("Gemini Lost&trade;", "Gemini Lost™"),
        ("Kane&#39;s Wrath &#x2764;", "Kane's Wrath ❤"),
        ("  Q&A Quest  ", "Q&A Quest"),
    ],
)
def test_search_result_names_are_unescaped(raw, expected):
    page = search_page([1], 1)["results_html"].replace(">g1<", f">{raw}<")
    (item,) = discover_sections.parse_results_html(page)
    assert item["name"] == expected


def test_repair_html_names_fixes_only_escaped_names(conn, capsys):
    names = {
        1: "Mount &amp; Blade",
        2: "Gemini Lost&trade;",
        3: "Q&A; Quest&Copy",  # &A;는 문자 참조 형태지만 없는 이름이라 그대로
        4: "Tom & Jerry; Part 2",
        5: "Plain",
    }
    for appid, name in names.items():
        db.upsert_new_appid(conn, appid, name, 0, NOW)
    conn.commit()

    repair_html_names.main()
    repair_html_names.main()  # 다시 실행해도 안전

    assert [column(conn, a, "name") for a in sorted(names)] == [
        "Mount & Blade",
        "Gemini Lost™",
        "Q&A; Quest&Copy",
        "Tom & Jerry; Part 2",
        "Plain",
    ]
    assert capsys.readouterr().out.splitlines() == ["완료: 이름 2개 복구", "완료: 이름 0개 복구"]


@pytest.mark.parametrize(
    "release_date, expected",
    [
        ("30 Nov, 2026", True),
        ("30 Nov, 2025", True),  # 경계: 365일 전
        ("29 Nov, 2025", False),
        ("Nov 29, 2025", False),
        ("21 Aug, 2012", False),
        ("Q4 2026", True),  # 읽지 못하는 형식은 남긴다
        ("", True),
        (None, True),
    ],
)
def test_released_within(release_date, expected):
    assert discover_sections.released_within(release_date, 365, date(2026, 11, 30)) is expected


def test_fetch_section_drops_old_releases_only_when_age_limit_given(monkeypatch):
    page = search_page([1, 2], 2)
    old = '<div class="search_released responsive_secondrow">21 Aug, 2012</div>'
    page["results_html"] = page["results_html"].replace("g2</span>", f"g2</span>{old}")
    monkeypatch.setattr(discover_sections, "get_json", lambda *a, **k: page)

    limited, _ = discover_sections.fetch_section("trending", {}, 50, 0, max_age_days=365)
    unlimited, _ = discover_sections.fetch_section("indie", {}, 50, 0)

    assert [i["appid"] for i in limited] == [1]
    assert [i["appid"] for i in unlimited] == [1, 2]


@pytest.mark.parametrize("complete", [True, False])
def test_discover_expires_only_time_bound_sections_when_complete(conn, monkeypatch, complete):
    for section in ("trending", "new_release", "indie", "multiplayer"):
        add_candidate(conn, 1, section)

    def fake_fetch(section_key, *args):
        return [
            {"appid": 2, "name": "g2", "release_date": None, "review_pct": 90, "review_count": 9}
        ], complete

    monkeypatch.setattr(discover_sections, "fetch_section", fake_fetch)
    discover_sections.main()

    expected = "indie,multiplayer" if complete else "indie,multiplayer,new_release,trending"
    assert column(conn, 1, "sections") == expected
