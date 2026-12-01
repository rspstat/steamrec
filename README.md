<div align="center">

# steamrec

### Steam 게임 하이브리드 추천 서비스

**장르·태그**, **헤더 이미지**, **유저 리뷰**를 AI 모델로 벡터화해 결합한<br/>
유사 게임 추천 풀스택 웹 서비스

[![test](https://github.com/rspstat/steamrec/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/rspstat/steamrec/actions/workflows/test.yml)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-EE4C2C?logo=pytorch&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React_18-20232A?logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)

[주요 기능](#features) · [추천 동작](#how) · [성능 평가](#평가) · [아키텍처](#architecture) · [문제 해결](#troubleshooting) · [로컬 실행](#run)

<br/>

<img src="docs/images/main.jpg" alt="steamrec 메인 화면: 신규 인기 급상승, 최신 출시, 인기 인디, 멀티플레이 섹션의 게임 카드 목록" width="900"/>

<sub>메인 화면 · 매일 갱신되는 4개 섹션, 카드 클릭 시 유사 게임 표시</sub>

<br/><br/>

<table>
  <tr>
    <td align="center" width="220"><h3>4,513</h3>추천 대상 게임</td>
    <td align="center" width="220"><h3>64,450</h3>분석한 리뷰</td>
    <td align="center" width="220"><h3>+32%</h3>추천 정밀도 향상</td>
    <td align="center" width="220"><h3>194</h3>자동 테스트</td>
  </tr>
</table>

<sub>2026-11-30 수집 데이터 기준 (리뷰 30개 언어)<br/>+32%: 최고 단일 신호 대비 Precision@10, 태그 기반 대리 지표 (조건: <a href="#평가">성능 평가</a>)</sub>

</div>

<br/>

<a name="features"></a>

## 주요 기능

| 기능 | 내용 |
|---|---|
| **하이브리드 AI 추천** | 장르·태그, 이미지(CLIP), 리뷰(Sentence-BERT) 유사도 결합, 게임별 유사 게임 10개 계산 |
| **큐레이션 섹션** | 신규 인기 급상승 · 최신 출시 · 인기 인디 · 멀티플레이, 기간 지난 게임 자동 해제 |
| **Steam 로그인** | OpenID 2.0 로그인, 보유 게임·플레이타임 수집, 위조·재전송 응답 차단 |
| **개인 추천** | 플레이타임 기반 협업 필터링(SVD), 구조 완성 · **유저 데이터 축적 전까지 빈 목록** |
| **자동 데이터 파이프라인** | 매일 04:00 수집 → 임베딩 → 추천 갱신, 중단 후 이어서 처리 · 실패 시 재시도 |

<a name="how"></a>

## 추천 동작

| 신호 | 모델 | 입력 | 가중치 |
|---|---|---|:---:|
| 장르·태그 | TF-IDF | Steam 장르, 유저 태그 | **0.60** |
| 이미지 | CLIP `ViT-B/32` (512차원) | 헤더 이미지 | **0.25** |
| 리뷰 | 다국어 Sentence-BERT `MiniLM-L12` (384차원) | 게임당 리뷰 최대 20개의 평균 | **0.15** |

> **최종 점수 = 0.60 × 장르·태그 + 0.25 × 이미지 + 0.15 × 리뷰** (각 항은 코사인 유사도)

- CLIP·Sentence-BERT: 파인튜닝 없는 **사전학습 모델** 사용
- 목적: 태그로 잡히지 않는 아트 스타일과 리뷰 표현을 학습 비용 없이 반영

**추천 예시** (2026-11-30 데이터, 상위 4개)

| 선택한 게임 | 유사 게임 |
|---|---|
| **Terraria** | Necesse · Tinkerlands · Starbound · Core Keeper |
| **ELDEN RING** | DARK SOULS™ III · DARK SOULS™: REMASTERED · DARK SOULS II: Scholar of the First Sin · ELDEN RING NIGHTREIGN |
| **Hollow Knight** | Hollow Knight: Silksong · Ori and the Will of the Wisps · Well Dweller · ENDER MAGNOLIA: Bloom in the Mist |
| **Euro Truck Simulator 2** | American Truck Simulator · Motor Town: Behind The Wheel · Cheap Car Repair · Farming Simulator 19 |

<sub>잘 맞는 사례를 선별한 예시 · 전체 품질은 성능 평가 참고</sub>

<a name="평가"></a>

## 성능 평가

네 가지 설정을 **동일한 정답으로 비교** ([`eval_similar.py`](ai/evaluation/eval_similar.py))

| 설정 | Precision@10 | | NDCG@10 | Coverage |
|---|:---:|---|:---:|:---:|
| genre-only | 0.127 | `███████████` | 0.132 | 0.416 |
| cv-only | 0.119 | `███████████` | 0.134 | 0.887 |
| nlp-only | 0.169 | `███████████████` | 0.190 | 0.836 |
| **hybrid** | **0.224** | `████████████████████` | **0.247** | **0.908** |
| (참고) 무작위 기대값 | 0.015 | `█` | - | - |

대상: 게임 4,513개, 쿼리 4,449개 · 지표 정의와 전체 표: [results.md](ai/evaluation/results.md)

**평가 설계**

- **순환 평가 방지**: 정답이 유저 태그(자카드 ≥ 0.3)이므로 모델 입력에서 태그 제외, 위반 시 실패하는 테스트 적용
- **기준선 비교**: 무작위 기대값과 신호별 단독 성능 동시 측정
- **민감도 확인**: K(5, 20), 임계값(0.2, 0.4, 0.5), seed(1, 7, 123)를 하나씩 변경한 **9회 모두 hybrid가
  Precision·NDCG 1위**

<details>
<summary><b>평가 한계</b></summary>

<br/>

- item-item 추천이라 정답 라벨 없음: 태그 겹침은 사람의 판단이 아닌 **대리 지표**
- 장르와 태그가 독립이 아니어서 장르 신호가 유리했을 가능성
- 평가의 genre·hybrid는 태그를 제외한 입력으로 **운영 모델(장르+태그)과 상이** (리뷰가 장르·태그보다 낫다는
  의미 아님)
- nlp는 cv보다 항상 높고 genre보다 대체로 높음 (임계값 0.2의 Precision만 반대), genre·cv 순서는 임계값에 따라 변동
- 가중치(0.6 / 0.25 / 0.15)는 직관값, **다른 가중치와 비교하지 않음**
- 협업 필터링은 유저 데이터 부족으로 미평가

</details>

```bash
cd ai && python -m evaluation.eval_similar --k 10 --jaccard-threshold 0.3 --seed 42
# → ai/evaluation/results.md, results.json 생성
```

<a name="architecture"></a>

## 아키텍처

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 300}}}%%
flowchart TB
    subgraph AI["ai/ · 매일 04:00 갱신"]
        COLLECT["Steam 데이터 수집<br/>Store · API · SteamSpy"]
        TAG["장르·태그<br/>TF-IDF · 0.60"]
        IMG["헤더 이미지<br/>CLIP · 0.25"]
        NLP["유저 리뷰<br/>Sentence-BERT · 0.15"]
        HYBRID["hybrid · 가중 결합"]
    end

    GDB[("games.db")]
    API["backend · FastAPI<br/>games.db 읽기 전용"]
    FE["frontend · React"]
    ADB[("app.db<br/>유저 · 세션")]

    COLLECT --> TAG & IMG & NLP
    TAG & IMG & NLP --> HYBRID
    HYBRID --> GDB
    GDB --> API
    API <--> FE
    API <--> ADB

    classDef default fill:transparent,filter:none
    style AI fill:transparent,filter:none
```

**설계 원칙**

- **연구·서빙 분리**: `ai/`는 PyTorch 등으로 결과 사전 계산, `backend/`는 가벼운 패키지 5개로 결과를 읽어 응답
- **쓰기 방향 고정**: backend는 `games.db` 읽기 전용, 유저 데이터는 `app.db`에만 저장
  - 협업 필터링: `app.db`의 보유 게임으로 학습, 결과는 `games.db`에 저장
- **중단에 강한 파이프라인**: 처리한 항목 건너뛰기, 임베딩 중간 저장, 연속 실패 시 중단

<a name="troubleshooting"></a>

## 문제 해결

| 문제 | 원인 | 해결 | 결과 |
|---|---|---|---|
| **리뷰 수집 불가** | Steam의 기존 리뷰 API 폐기 (첫 화면으로 리다이렉트) | 새 Web API로 교체, 옛 문자열 파라미터가 무시되는 점 확인 | 4,496개 게임 연속 수집, 실패 0건 |
| **태그 결측 30%** | SteamSpy가 최근 게임의 태그를 빈 값으로 응답 | Steam 공식 API로 보충, 태그 이름 일치도(자카드 0.96) 사전 검증 | 태그 없는 게임 1,338개 → 1개 |
| **로그인 응답 재사용** | Steam 서명만 확인해 타 사이트용 응답도 통과 | `state` 쿠키 바인딩, nonce 1회 사용, 서명 범위·ID 형식 검증 | 위조 응답 거부, 실제 계정 로그인 정상 |
| **"신규" 섹션에 오래된 게임** | 검색 필터에 옛 게임 혼입, 섹션 해제 로직 부재 | 출시 1년 이내 조건, 섹션 만료 처리 | 섹션 이름에 맞는 최신작 노출 |
| **최신 게임 이미지 누락** | 추측한 CDN 주소가 최근 게임에서 404 | 공식 API의 실제 주소 저장 | 상위 12개 중 5~6개 누락 → 48개 카드 모두 표시 |

## 기술 스택

| 영역 | 기술 |
|---|---|
| **AI / ML** | PyTorch · Sentence-Transformers (CLIP, MiniLM) · scikit-learn (TF-IDF) · Surprise (SVD) |
| **데이터** | Steam Web API · Steam Store · SteamSpy · SQLite · APScheduler |
| **백엔드** | FastAPI · Pydantic · Steam OpenID 2.0 |
| **프론트엔드** | React 18 · TypeScript · Vite · Axios |
| **품질 / 인프라** | pytest · GitHub Actions (Ubuntu · Windows) · Docker Compose · Nginx <sub>(Docker 미검증)</sub> |

<a name="run"></a>

## 로컬 실행

저장소 루트 기준 · Git Bash 또는 bash/zsh, PowerShell 7

**1. 설정과 의존성 설치**

```bash
cp .env.example .env    # STEAM_API_KEY: 로그인 후 프로필·보유 게임 조회용 (수집에는 불필요)
pip install -r ai/requirements.txt -r backend/requirements.txt
```

**2. 데이터 파이프라인** (최초 1회, 게임 4,500개 기준 약 6시간, 재실행 시 이어서 처리)

```bash
# 수집과 보강
(cd ai/collect && python discover_sections.py && python enrich_selected.py)
(cd ai/collect && python enrich_genre_fallback.py && python enrich_tags.py)
(cd ai/collect && python enrich_images.py && python fetch_reviews.py)
# 임베딩
(cd ai/features && python cv_embed.py && python nlp_embed.py)
# 추천 계산
(cd ai/models && python hybrid.py && python collaborative.py)
```

**3. 서버 실행** (터미널 2개)

```bash
cd backend && uvicorn app.main:app --reload        # API: http://localhost:8000
```

```bash
cd frontend && npm install && npm run dev          # 웹: http://localhost:5173
```

**4. 자동 갱신** (선택, 상시 실행, 하루치 약 10분)

```bash
python ai/scheduler.py
```

<details>
<summary><b>참고 사항</b></summary>

<br/>

- 로그인: `FRONTEND_BASE_URL`(기본 `http://localhost:5173`)과 **같은 주소**로 접속 필요 (`127.0.0.1` 접속 시 거부)
- 개인 추천: 다른 유저의 보유 게임만 대상, 로그인 유저가 1명이면 빈 목록
- Docker: `docker compose -f infra/docker-compose.yml up --build` (실행 미검증)

</details>

## 테스트

```bash
(cd ai && pip install -r requirements-dev.txt && pytest)         # 128개: 수집·임베딩 재개·추천·평가
(cd backend && pip install -r requirements-dev.txt && pytest)    # 66개: API·로그인 검증
```

- 임시 DB·합성 데이터 사용, 네트워크와 모델 대체 (**torch 불필요**)
- push/PR마다 GitHub Actions 실행 (Python 3.11, Ubuntu·Windows)
- 외부 API 미호출: Steam API 변경은 수집 로그로 확인

## 프로젝트 구조

```text
steamrec/
├── ai/                 # 수집 · 학습 · 평가
│   ├── collect/        #   Steam 데이터 수집·보강, SQLite 스키마
│   ├── features/       #   CLIP · Sentence-BERT 임베딩
│   ├── models/         #   하이브리드 추천, 협업 필터링
│   ├── evaluation/     #   평가 지표, 신호별 비교
│   ├── tests/
│   └── scheduler.py    #   매일 파이프라인 실행
├── backend/            # FastAPI 서빙 (api · core · schemas · tests)
├── frontend/           # React + TypeScript + Vite
├── infra/              # Docker Compose, Nginx
└── docs/               # 기획 · 아키텍처 · 데이터 파이프라인
```

## 향후 과제

| 한계 | 개선 방향 |
|---|---|
| 직관으로 정한 가중치 | 검증/테스트 분할 후 가중치 탐색 |
| 태그 기반 대리 평가 지표 | 사람이 판단한 유사도 라벨로 보완 |
| 유저 부족으로 빈 개인 추천 | 데이터 축적 후 홀드아웃 평가, 하이브리드에 결합 |
| 로컬 실행만 지원 | Docker 검증 후 서버 배포 |
| USD 가격만 지원, 일부 유료 게임의 "무료" 표시 가능 | 스토어 가격 교차 확인, 원화 지원 |

## 문서

| 문서 | 내용 |
|---|---|
| [아키텍처](docs/ARCHITECTURE.md) | 현재 시스템 구조 |
| [데이터 파이프라인](docs/DATA_PIPELINE_DESIGN.md) | 수집 로직, 이슈 기록 |
| [AI 모듈](ai/README.md) | 평가 설계, 실행 옵션 |
| [기획](docs/PROJECT_PLAN.md) | 초기 기획, 계획 대비 진행 |

---

<div align="center">
<sub>Steam 및 게임의 명칭·이미지는 각 권리자의 자산 · Valve와 무관한 비공식 프로젝트</sub>
</div>
