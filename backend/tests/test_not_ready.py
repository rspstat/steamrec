"""파이프라인을 아직(또는 일부만) 실행한 상태와 잘못된 입력."""

import sqlite3

import pytest

from app.core import user_db


def drop(db_path, table):
    conn = sqlite3.connect(db_path)
    conn.execute(f"DROP TABLE {table}")
    conn.commit()
    conn.close()


def log_in(client, steamid="1"):
    conn = user_db.get_connection()
    user_db.upsert_user(conn, steamid, "me", None)
    client.cookies.set("session_token", user_db.create_session(conn, steamid))
    conn.close()


@pytest.mark.parametrize("path", ["/games/1", "/games/1/similar", "/games/sections/trending"])
def test_missing_games_db_is_503(client, db_path, path):
    db_path.unlink()
    r = client.get(path)
    assert r.status_code == 503
    assert "파이프라인" in r.json()["detail"]
    assert not db_path.exists()  # 읽기 전용: 빈 파일을 만들지 않음


def test_similar_before_hybrid_has_run_is_empty(client, db_path, add_game):
    add_game(1)
    drop(db_path, "similar_games")
    r = client.get("/games/1/similar")
    assert (r.status_code, r.json()) == (200, [])


def test_recommendations_before_cf_has_run_is_empty(client):
    log_in(client)
    r = client.get("/users/me/recommendations")
    assert (r.status_code, r.json()) == (200, [])


def test_recommendations_are_served_in_rank_order(client, db_path, add_game):
    add_game(10)
    add_game(20)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE cf_recommendations (steamid TEXT, appid INTEGER, score REAL, rank INTEGER)")
    conn.executemany(
        "INSERT INTO cf_recommendations VALUES (?, ?, 1.0, ?)",
        [("1", 20, 1), ("1", 10, 2), ("2", 10, 1)],
    )
    conn.commit()
    conn.close()
    log_in(client)

    assert [g["appid"] for g in client.get("/users/me/recommendations").json()] == [20, 10]


def test_recommendations_require_login(client):
    assert client.get("/users/me/recommendations").status_code == 401


@pytest.mark.parametrize(
    "url",
    [
        "/games/sections/trending?limit=-1",
        "/games/sections/trending?limit=0",
        "/games/sections/trending?limit=101",
        "/games/sections/trending?offset=-1",
        "/games/1/similar?limit=-1",
        "/games/1/similar?limit=51",
        "/users/me/recommendations?limit=-1",
    ],
)
def test_out_of_range_paging_is_422(client, url):
    assert client.get(url).status_code == 422
