"""리뷰 텍스트에서 Sentence-BERT로 게임별 임베딩을 뽑는다.

ai/collect/fetch_reviews.py가 모아둔 games.db의 reviews 테이블(게임당 최대
20개, Steam이 도움순으로 골라준 긍정/부정 혼합 리뷰)을 입력으로 쓴다.

리뷰마다 따로 임베딩을 구한 뒤 게임 단위로 평균(mean-pooling)해서 하나의
벡터로 합친다 — 리뷰 하나하나의 뉘앙스보다는 "이 게임에 대해 유저들이
전반적으로 뭐라고 하는지"를 하나의 게임 표현으로 뭉치는 것이 목적이다.

다국어 리뷰(영어/한국어/러시아어 등)가 섞여 있어서 언어별 모델 대신 다국어
Sentence-BERT(paraphrase-multilingual-MiniLM-L12-v2)를 쓴다.

결과는 ai/artifacts/nlp_embeddings.npz에 저장 (appids + embeddings 행렬) —
backend가 무거운 sentence-transformers 의존성 없이 이 배열만 가져다 쓰도록
하기 위함 (ai/backend 분리 원칙). 장르/태그 기반 유사도(content_based.py)와
결합하는 건 하이브리드 단계(models/hybrid.py)에서 한다.

기존 아티팩트에 이미 임베딩이 있는 appid는 건너뛴다 — scheduler.py가
매일 재실행해도 그날 새로 리뷰가 생긴 게임만 인코딩한다. CHUNK_GAMES개 게임마다
저장하므로 중단 후 재실행해도 이어서 처리된다 (resumable).
"""

import sqlite3
import sys
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer

from embedding_io import load_embeddings, save_embeddings

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "games.db"
ARTIFACT_PATH = Path(__file__).resolve().parents[1] / "artifacts" / "nlp_embeddings.npz"
MODEL_NAME = "paraphrase-multilingual-MiniLM-L12-v2"
CHUNK_GAMES = 500

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def load_reviews(conn: sqlite3.Connection) -> tuple[list[int], list[str]]:
    rows = conn.execute(
        "SELECT appid, review FROM reviews WHERE review IS NOT NULL AND review != ''"
    ).fetchall()
    return [r[0] for r in rows], [r[1] for r in rows]


def main() -> None:
    existing = load_embeddings(ARTIFACT_PATH)

    conn = sqlite3.connect(DB_PATH)
    review_appids, texts = load_reviews(conn)
    conn.close()

    pending: dict[int, list[str]] = {}
    for appid, text in zip(review_appids, texts):
        if appid not in existing:
            pending.setdefault(appid, []).append(text)

    if not existing and not pending:
        raise SystemExit(
            "임베딩할 리뷰가 없습니다. 먼저 ai/collect/fetch_reviews.py를 실행하세요."
        )
    print(
        f"기존 {len(existing)}개 재사용, 신규 리뷰 {sum(map(len, pending.values()))}건 인코딩 "
        f"({len(pending)}개 게임)"
    )

    if pending:
        model = SentenceTransformer(MODEL_NAME)
        appids = list(pending)
        for start in range(0, len(appids), CHUNK_GAMES):
            chunk = appids[start : start + CHUNK_GAMES]
            vectors = model.encode(
                [t for a in chunk for t in pending[a]], show_progress_bar=False, batch_size=64
            )
            offset = 0
            for appid in chunk:
                n = len(pending[appid])
                existing[appid] = np.mean(vectors[offset : offset + n], axis=0)
                offset += n
            save_embeddings(ARTIFACT_PATH, existing)
            print(f"[{start + len(chunk)}/{len(appids)}] 저장")

    dim = next(iter(existing.values())).shape[0]
    print(f"저장 완료: {ARTIFACT_PATH} (총 {len(existing)}개 게임, {dim}차원)")


if __name__ == "__main__":
    main()
