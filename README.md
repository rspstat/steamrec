# steamrec
Hybrid AI recommender for Steam games combining NLP, computer vision, and collaborative filtering

## 문서
- [기획](docs/PROJECT_PLAN.md) — 초기 기획 의도 + 계획 대비 실제 진행 상황
- [아키텍처](docs/ARCHITECTURE.md) — 지금 실제로 어떻게 동작하는지
- [데이터 파이프라인](docs/DATA_PIPELINE_DESIGN.md) — 수집 로직 세부

## 로컬 실행

명령은 저장소 루트에서 시작한다. `&&`를 쓰므로 Git Bash(또는 bash/zsh, PowerShell 7) 기준이다.

```bash
# 1. .env.example을 .env로 복사하고 STEAM_API_KEY 설정
#    (Steam 로그인 후 프로필/보유 게임 조회에 필요. 아래 수집 단계는 키 없이 동작)

# 2. 의존성 설치 (ai는 torch 등을 포함해 용량이 크다)
pip install -r ai/requirements.txt -r backend/requirements.txt

# 3. 데이터 파이프라인 (최초 1회, ai/data/games.db와 ai/artifacts/ 생성)
#    순서대로 돌리면 약 6시간 (2026-11-30, 게임 4,500개 기준. 대부분 요청 간격 대기).
#    중단되어도 같은 명령을 다시 실행하면 남은 것부터 이어서 처리한다
(cd ai/collect && python discover_sections.py && python enrich_selected.py && python enrich_genre_fallback.py && python enrich_tags.py && python enrich_images.py && python fetch_reviews.py)
(cd ai/features && python cv_embed.py && python nlp_embed.py)
(cd ai/models && python hybrid.py && python collaborative.py)

# 4. 매일 자동 갱신 (선택, 계속 떠 있어야 함. 하루치 갱신은 10분 안팎)
python ai/scheduler.py

# 5. backend (새 터미널)
cd backend && uvicorn app.main:app --reload

# 6. frontend (새 터미널) → http://localhost:5173
cd frontend && npm install && npm run dev
```

- 로그인은 `FRONTEND_BASE_URL`(기본 `http://localhost:5173`)과 **같은 주소**로 접속해야 된다
  (`127.0.0.1`로 접속하면 거부된다).
- 개인 추천(CF)은 다른 유저가 보유한 게임만 추천하므로, 로그인 유저가 1명이면 비어 있다.

Docker로 띄우려면 `docker compose -f infra/docker-compose.yml up --build`
(설정은 작성되어 있으나 개발 환경에 Docker가 없어 실행 자체는 미검증).

## 테스트

```bash
# ai — 임시 DB와 합성 데이터만 쓰고 네트워크/모델은 대체한다. torch 없이 numpy, scikit-learn, requests, pytest만 필요
(cd ai && pip install -r requirements-dev.txt && pytest)

# backend — 임시 파일 DB로 games.db/app.db를 대체하고 Steam 요청은 대체한다
(cd backend && pip install -r requirements-dev.txt && pytest)
```

push/PR마다 GitHub Actions(`.github/workflows/test.yml`)가 위 두 테스트를 Python 3.11, Ubuntu/Windows에서 돌린다.
테스트는 외부 API를 호출하지 않으므로 **Steam 쪽 API 변경은 잡지 못한다** — 수집 스크립트의 실패 로그로 확인해야 한다.

## 평가

신호별(장르 / CV 이미지 / NLP 리뷰 / 하이브리드) 유사 게임 추천 품질을 **같은 정답으로 비교**하는
평가 스크립트가 있다 (`ai/evaluation/eval_similar.py`). 상세는 [ai/README.md](ai/README.md#평가).

```bash
cd ai && python -m evaluation.eval_similar --k 10 --jaccard-threshold 0.3 --seed 42
# → ai/evaluation/results.md, results.json 생성
```

2026-11-30에 수집한 데이터(게임 4,513개, 정답이 있는 쿼리 4,449개)의 결과. 지표 정의와 전체 표는
[results.md](ai/evaluation/results.md).

| 설정 | Precision@10 | NDCG@10 | Coverage |
|---|---|---|---|
| genre-only | 0.127 | 0.132 | 0.416 |
| cv-only | 0.119 | 0.134 | 0.887 |
| nlp-only | 0.169 | 0.190 | 0.836 |
| **hybrid** | **0.224** | **0.247** | **0.908** |
| (참고) 무작위 기대값 | 0.015 | - | - |

- 기본 설정에서 K(5, 20), 임계값(0.2, 0.4, 0.5), seed(1, 7, 123)를 하나씩 바꾼 것까지 **9번 모두
  hybrid가 Precision과 NDCG 1위**였다.
- 단일 신호 중에서는 nlp가 cv보다 항상 높았고, genre보다도 대체로 높았다 (임계값 0.2의 Precision만 반대).
  genre와 cv의 순서는 임계값에 따라 바뀐다.
- **"리뷰(NLP)가 장르/태그보다 낫다"는 뜻은 아니다.** 여기의 genre는 태그를 뺀 장르 필드뿐이라, 운영
  모델의 장르+태그 신호보다 훨씬 거칠다.
- 하이브리드 가중치(장르 0.6 / CV 0.25 / NLP 0.15)는 직관으로 정한 값 그대로다. 단일 신호보다 낫다는
  것만 확인했고, **다른 가중치와는 비교하지 않았다.**

평가의 핵심 한계 (전체는 `results.md`에 같이 기록됨):

- 서비스 추천은 게임 간 유사도(item-item)라 정답 라벨이 없다. 정답은 **유저 태그 자카드 ≥ 0.3**이라는 **대리 지표**다.
- 정답이 태그라서 모델 입력에서 태그를 빼고 장르만 쓴다(순환 평가 방지). 그래도 장르와 태그는 독립이 아니라서 장르 신호가 유리할 수 있다.
- 따라서 평가에서 재는 하이브리드는 운영 하이브리드(장르+태그)와 입력이 다르다.
- **CF(협업 필터링)는 평가하지 않는다.** 로그인 유저가 1명뿐이라 지표가 의미가 없다.
