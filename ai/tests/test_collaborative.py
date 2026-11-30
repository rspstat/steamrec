"""CF의 후보 선택과 초기 상태 처리 — scikit-surprise/pandas 없이 돌아간다."""

from models import collaborative
from models.collaborative import rank_candidates


def test_rank_excludes_owned_and_never_owned_games():
    scores = {1: 5.0, 2: 1.0, 3: 3.0, 4: 9.0}
    result = rank_candidates([1, 2, 3, 4], owned={1}, known={1, 2, 3}, score=scores.__getitem__)
    assert result == [(3, 3.0), (2, 1.0)]  # 1은 보유, 4는 학습 정보 없음


def test_rank_is_empty_for_single_user():
    """유저가 1명이면 학습에 등장한 게임이 전부 본인 보유라 추천할 것이 없다."""
    owned = {1, 2}
    assert rank_candidates([1, 2, 3], owned=owned, known=owned, score=lambda a: 1.0) == []


def test_rank_respects_top_n():
    result = rank_candidates(range(10), set(), set(range(10)), score=float, top_n=3)
    assert [a for a, _ in result] == [9, 8, 7]


def test_main_without_app_db_exits_quietly(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(collaborative, "BACKEND_DB_PATH", tmp_path / "missing.db")
    monkeypatch.setattr(collaborative, "GAMES_DB_PATH", tmp_path / "games.db")

    collaborative.main()

    assert "로그인한 유저가 없음" in capsys.readouterr().out
    assert not (tmp_path / "games.db").exists()
