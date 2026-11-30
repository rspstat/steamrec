"""임베딩 저장/재개 테스트 — 모델(sentence-transformers)과 PIL은 가짜 모듈로 대체한다."""

import importlib
import sqlite3
import sys
import types

import numpy as np
import pytest

from embedding_io import load_embeddings, save_embeddings


class FakeModel:
    """입력마다 [길이, 1] 벡터를 돌려준다. fail_after번째 encode 호출부터는 중단을 흉내 낸다."""

    fail_after: int | None = None

    def __init__(self, name):
        self.calls = 0

    def encode(self, items, **kwargs):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise KeyboardInterrupt
        return np.array(
            [[len(x) if isinstance(x, str) else x, 1] for x in items], dtype=np.float32
        )


@pytest.fixture
def load_script(monkeypatch):
    """features/ 스크립트를 가짜 의존성으로 import."""

    def _load(name):
        st = types.ModuleType("sentence_transformers")
        st.SentenceTransformer = FakeModel
        pil = types.ModuleType("PIL")
        pil.Image = types.SimpleNamespace(Image=object)
        monkeypatch.setitem(sys.modules, "sentence_transformers", st)
        monkeypatch.setitem(sys.modules, "PIL", pil)
        monkeypatch.delitem(sys.modules, name, raising=False)
        module = importlib.import_module(name)
        monkeypatch.delitem(sys.modules, name)  # 가짜를 물고 있는 모듈이 남지 않게
        return module

    return _load


def make_db(path, games=(), reviews=()):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE games (appid INTEGER PRIMARY KEY, sections TEXT)")
    conn.execute("CREATE TABLE reviews (appid INTEGER, review TEXT)")
    conn.executemany("INSERT INTO games VALUES (?, 'trending')", [(a,) for a in games])
    conn.executemany("INSERT INTO reviews VALUES (?, ?)", reviews)
    conn.commit()
    conn.close()


def test_save_and_load_roundtrip_overwrites_in_place(tmp_path):
    path = tmp_path / "artifacts" / "x_embeddings.npz"
    assert load_embeddings(path) == {}

    save_embeddings(path, {1: np.array([1.0, 2.0])})
    loaded = load_embeddings(path)
    loaded[2] = np.array([3.0, 4.0])
    save_embeddings(path, loaded)

    again = load_embeddings(path)
    assert sorted(again) == [1, 2]
    np.testing.assert_array_equal(again[2], [3.0, 4.0])
    assert [p.name for p in path.parent.iterdir()] == ["x_embeddings.npz"]


def test_nlp_without_reviews_exits_with_message(tmp_path, load_script):
    nlp = load_script("nlp_embed")
    nlp.DB_PATH = tmp_path / "games.db"
    nlp.ARTIFACT_PATH = tmp_path / "nlp.npz"
    make_db(nlp.DB_PATH)

    with pytest.raises(SystemExit, match="fetch_reviews"):
        nlp.main()


def test_nlp_averages_per_game_even_when_rows_are_interleaved(tmp_path, load_script):
    nlp = load_script("nlp_embed")
    nlp.DB_PATH = tmp_path / "games.db"
    nlp.ARTIFACT_PATH = tmp_path / "nlp.npz"
    nlp.CHUNK_GAMES = 1
    make_db(nlp.DB_PATH, reviews=[(1, "aa"), (2, "bbbbbb"), (1, "aaaa")])

    nlp.main()

    vectors = load_embeddings(nlp.ARTIFACT_PATH)
    np.testing.assert_array_equal(vectors[1], [3, 1])
    np.testing.assert_array_equal(vectors[2], [6, 1])


def test_nlp_keeps_finished_chunks_when_interrupted(tmp_path, load_script, monkeypatch):
    nlp = load_script("nlp_embed")
    nlp.DB_PATH = tmp_path / "games.db"
    nlp.ARTIFACT_PATH = tmp_path / "nlp.npz"
    nlp.CHUNK_GAMES = 2
    make_db(nlp.DB_PATH, reviews=[(a, "x") for a in range(1, 6)])
    monkeypatch.setattr(FakeModel, "fail_after", 1)

    with pytest.raises(KeyboardInterrupt):
        nlp.main()

    assert sorted(load_embeddings(nlp.ARTIFACT_PATH)) == [1, 2]


def test_cv_keeps_checkpoint_when_interrupted_and_resumes(tmp_path, load_script, monkeypatch):
    cv = load_script("cv_embed")
    cv.DB_PATH = tmp_path / "games.db"
    cv.ARTIFACT_PATH = tmp_path / "cv.npz"
    cv.BATCH_SIZE = cv.CHECKPOINT_EVERY = 2
    make_db(cv.DB_PATH, games=range(1, 6))
    fetched = []

    def fake_fetch(appid):
        fetched.append(appid)
        return appid

    cv.fetch_image = fake_fetch
    monkeypatch.setattr(FakeModel, "fail_after", 1)
    with pytest.raises(KeyboardInterrupt):
        cv.main(limit=None)
    assert sorted(load_embeddings(cv.ARTIFACT_PATH)) == [1, 2]

    monkeypatch.setattr(FakeModel, "fail_after", None)
    fetched.clear()
    cv.main(limit=None)
    assert fetched == [3, 4, 5]
    assert sorted(load_embeddings(cv.ARTIFACT_PATH)) == [1, 2, 3, 4, 5]


def test_cv_with_no_images_exits_with_message(tmp_path, load_script):
    cv = load_script("cv_embed")
    cv.DB_PATH = tmp_path / "games.db"
    cv.ARTIFACT_PATH = tmp_path / "cv.npz"
    make_db(cv.DB_PATH, games=[1])
    cv.fetch_image = lambda appid: None

    with pytest.raises(SystemExit, match="헤더 이미지"):
        cv.main(limit=None)
    assert not cv.ARTIFACT_PATH.exists()
