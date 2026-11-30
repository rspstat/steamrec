"""ai/data/games.db (SQLite)에 대한 공용 접근 헬퍼.

로컬 개발 단계라 SQLite로 시작한다. Docker 환경에서는 GAMES_DB_PATH 환경
변수로 마운트된 경로를 가리키게 오버라이드한다 (infra/docker-compose.yml
참고) — 로컬에서 직접 실행할 땐 환경 변수가 없으면 기존 상대경로를 쓴다.
"""

import json
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(
    os.environ.get("GAMES_DB_PATH")
    or (Path(__file__).resolve().parents[1] / "data" / "games.db")
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    appid INTEGER PRIMARY KEY,
    name TEXT,
    type TEXT,
    genre TEXT,
    tags TEXT,
    price INTEGER,
    positive INTEGER,
    negative INTEGER,
    owners_estimate TEXT,
    release_date TEXT,
    last_modified INTEGER,
    first_seen_at TEXT,
    last_updated_at TEXT,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS reviews (
    recommendationid TEXT PRIMARY KEY,
    appid INTEGER NOT NULL,
    review TEXT,
    voted_up INTEGER,
    votes_up INTEGER,
    playtime_forever INTEGER,
    language TEXT,
    collected_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_reviews_appid ON reviews(appid);
"""

# 기존에 만들어둔 games.db에는 없을 수 있는 컬럼들 (Job 3, 섹션 큐레이션에서 추가됨).
_MIGRATION_COLUMNS = {
    "type": "TEXT",
    "release_date": "TEXT",
    "sections": "TEXT",  # 콤마 구분: trending,indie,multiplayer,new_release
    "review_pct": "INTEGER",
    "review_count": "INTEGER",
    "header_image": "TEXT",  # enrich_images.py가 채우는 헤더 이미지 주소
}


def get_connection() -> sqlite3.Connection:
    """games/reviews 테이블 + 인덱스를 보장한 뒤 연결을 반환한다.

    sections 컬럼에 대한 인덱스는 CREATE TABLE 시점엔 아직 없는 컬럼이라
    (마이그레이션으로 나중에 추가됨) SCHEMA 안에 넣으면 완전히 새로운 DB에서
    "no such column: sections"로 깨진다 — 그래서 마이그레이션 이후에 따로
    만든다.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(games)")}
    for col, col_type in _MIGRATION_COLUMNS.items():
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE games ADD COLUMN {col} {col_type}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_games_sections ON games(sections)")
    return conn


def existing_appids(conn: sqlite3.Connection) -> set[int]:
    return {row[0] for row in conn.execute("SELECT appid FROM games")}


def _parse_price(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def upsert_steamspy_game(conn: sqlite3.Connection, game: dict, now: str) -> None:
    """SteamSpy 'all'/'appdetails' 응답 한 건을 upsert (Job 1, Job 4용).

    응답에 없는(빈) 값은 이미 저장된 값을 덮어쓰지 않는다 — 'all' 벌크에는
    genre/tags가 아예 없고, 신작은 appdetails도 비어 있어서 Store 폴백으로
    채운 값이 지워질 수 있다.
    """
    conn.execute(
        """
        INSERT INTO games (appid, name, genre, tags, price, positive, negative,
                            owners_estimate, first_seen_at, last_updated_at, is_active)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        ON CONFLICT(appid) DO UPDATE SET
            name=COALESCE(NULLIF(excluded.name, ''), games.name),
            genre=COALESCE(NULLIF(excluded.genre, ''), games.genre),
            tags=CASE WHEN excluded.tags = '{}' THEN COALESCE(games.tags, excluded.tags)
                      ELSE excluded.tags END,
            price=COALESCE(excluded.price, games.price),
            positive=COALESCE(excluded.positive, games.positive),
            negative=COALESCE(excluded.negative, games.negative),
            owners_estimate=COALESCE(excluded.owners_estimate, games.owners_estimate),
            last_updated_at=excluded.last_updated_at,
            is_active=1
        """,
        (
            game["appid"],
            game.get("name"),
            game.get("genre") or "",
            # SteamSpy는 태그가 없으면 []를 주기도 한다 — 빈 값은 모두 '{}'로 통일.
            json.dumps(game.get("tags") or {}, ensure_ascii=False),
            _parse_price(game.get("price")),
            game.get("positive"),
            game.get("negative"),
            game.get("owners"),
            now,
            now,
        ),
    )


def upsert_store_genre_fallback(
    conn: sqlite3.Connection,
    appid: int,
    genre: str,
    price: int | None,
    release_date: str | None,
    now: str,
) -> None:
    """Store appdetails 기반 genre/price/release_date 보강.

    SteamSpy가 아직 못 따라잡은 신작(genre가 비어있는 섹션 후보)용 — 이미
    값이 있는 컬럼은 덮어쓰지 않는다 (COALESCE).
    """
    conn.execute(
        """
        UPDATE games
        SET genre = COALESCE(NULLIF(genre, ''), ?),
            price = COALESCE(price, ?),
            release_date = COALESCE(release_date, ?),
            last_updated_at = ?
        WHERE appid = ?
        """,
        (genre, price, release_date, now, appid),
    )


def fill_missing_tags(
    conn: sqlite3.Connection, appid: int, tags: dict[str, int], now: str
) -> None:
    """태그가 빈 게임에만 태그를 채운다 (SteamSpy에서 받은 태그는 덮어쓰지 않음)."""
    conn.execute(
        """
        UPDATE games SET tags = ?, last_updated_at = ?
        WHERE appid = ? AND (tags IS NULL OR tags IN ('', '{}', '[]'))
        """,
        (json.dumps(tags, ensure_ascii=False), now, appid),
    )


def upsert_store_classification(
    conn: sqlite3.Connection,
    appid: int,
    app_type: str,
    release_date: str | None,
    now: str,
) -> None:
    """Store appdetails로 얻은 type/release_date 반영 (Job 3용).

    type이 'game'이 아니면 추천 대상에서 제외하되 행 자체는 남긴다.
    """
    is_active = 1 if app_type == "game" else 0
    conn.execute(
        """
        UPDATE games
        SET type = ?, release_date = ?, is_active = ?, last_updated_at = ?
        WHERE appid = ?
        """,
        (app_type, release_date, is_active, now, appid),
    )


def upsert_section_candidate(
    conn: sqlite3.Connection,
    appid: int,
    name: str,
    release_date: str | None,
    review_pct: int | None,
    review_count: int | None,
    section: str,
    now: str,
) -> None:
    """웹사이트 섹션(신규 인기 급상승/인디/멀티/최신 출시) 후보로 뽑힌 게임을 upsert.

    이미 다른 섹션 후보로 등록된 appid면 `sections`에 섹션 이름을 합쳐 넣는다
    (예: Indie이면서 Multiplayer인 게임은 "indie,multiplayer"가 됨).
    Store 검색 결과 기준이라 category1=998(게임) 필터가 이미 적용돼 있으므로
    DLC/사운드트랙/툴이 섞일 걱정은 없다.
    """
    row = conn.execute(
        "SELECT sections FROM games WHERE appid = ?", (appid,)
    ).fetchone()
    if row and row[0]:
        existing_sections = set(row[0].split(","))
        existing_sections.add(section)
        merged_sections = ",".join(sorted(existing_sections))
    else:
        merged_sections = section

    conn.execute(
        """
        INSERT INTO games (appid, name, type, release_date, review_pct, review_count,
                            sections, first_seen_at, last_updated_at, is_active)
        VALUES (?, ?, 'game', ?, ?, ?, ?, ?, ?, 1)
        ON CONFLICT(appid) DO UPDATE SET
            name=COALESCE(NULLIF(excluded.name, ''), games.name),
            release_date=COALESCE(games.release_date, excluded.release_date),
            review_pct=COALESCE(excluded.review_pct, games.review_pct),
            review_count=COALESCE(excluded.review_count, games.review_count),
            sections=excluded.sections,
            last_updated_at=excluded.last_updated_at
        """,
        (
            appid,
            name,
            release_date,
            review_pct,
            review_count,
            merged_sections,
            now,
            now,
        ),
    )


def prune_section(
    conn: sqlite3.Connection, section: str, keep_appids: set[int], now: str
) -> int:
    """`keep_appids`에 없는 게임에서 `section`을 뺀다. 뺀 게임 수를 반환.

    남는 섹션이 없으면 'catalog'로 바꾼다 — 섹션 목록에서는 사라지지만, 파이프라인
    전체가 `sections IS NOT NULL`을 추천 대상 기준으로 쓰므로 NULL로 만들면 이미
    수집한 게임이 추천에서 통째로 빠진다.
    """
    rows = conn.execute(
        "SELECT appid, sections FROM games WHERE (',' || sections || ',') LIKE ?",
        (f"%,{section},%",),
    ).fetchall()
    pruned = 0
    for appid, sections in rows:
        if appid in keep_appids:
            continue
        remaining = [s for s in sections.split(",") if s != section] or ["catalog"]
        conn.execute(
            "UPDATE games SET sections = ?, last_updated_at = ? WHERE appid = ?",
            (",".join(remaining), now, appid),
        )
        pruned += 1
    return pruned


def upsert_new_appid(
    conn: sqlite3.Connection, appid: int, name: str, last_modified: int, now: str
) -> None:
    """IStoreService/GetAppList로 발견한 신규 appid를 최소 정보로 upsert (Job 2용)."""
    conn.execute(
        """
        INSERT INTO games (appid, name, last_modified, first_seen_at, last_updated_at, is_active)
        VALUES (?, ?, ?, ?, ?, 1)
        ON CONFLICT(appid) DO UPDATE SET
            name=excluded.name,
            last_modified=excluded.last_modified,
            last_updated_at=excluded.last_updated_at
        """,
        (appid, name, last_modified, now, now),
    )


def insert_reviews(conn: sqlite3.Connection, appid: int, reviews: list[dict], now: str) -> None:
    """Steam 리뷰 API 응답을 reviews 테이블에 저장 (이미 있는 리뷰는 스킵)."""
    conn.executemany(
        """
        INSERT OR IGNORE INTO reviews
            (recommendationid, appid, review, voted_up, votes_up, playtime_forever, language, collected_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                r["recommendationid"],
                appid,
                r.get("review", ""),
                1 if r.get("voted_up") else 0,
                r.get("votes_up", 0),
                r.get("author", {}).get("playtime_forever", 0),
                r.get("language"),
                now,
            )
            for r in reviews
        ],
    )
