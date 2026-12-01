<div align="center">

# 🎮 steamrec

### 리뷰 · 이미지 · 태그를 함께 읽는 Steam 게임 추천 서비스

게임의 **장르·태그**, **헤더 이미지**, **유저 리뷰**를 AI 모델로 벡터화하고<br/>
세 신호를 결합해 "이 게임과 비슷한 게임"을 찾아 주는 풀스택 웹 서비스입니다.

[![test](https://github.com/rspstat/steamrec/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/rspstat/steamrec/actions/workflows/test.yml)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-EE4C2C?logo=pytorch&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React_18-20232A?logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)

[주요 기능](#features) · [추천 방식](#how) · [성능 평가](#평가) · [아키텍처](#architecture) · [문제 해결](#troubleshooting) · [실행 방법](#run)

<br/>

<img src="docs/images/main.jpg" alt="steamrec 메인 화면: 신규 인기 급상승, 최신 출시, 인기 인디, 멀티플레이 섹션에 게임 카드가 나열되어 있다" width="900"/>

<sub>메인 화면 — 매일 갱신되는 4개 섹션. 카드를 누르면 AI가 고른 비슷한 게임이 나타납니다.</sub>

<br/><br/>

<table>
  <tr>
    <td align="center" width="220"><h3>4,513</h3>추천 대상 게임</td>
    <td align="center" width="220"><h3>64,450</h3>분석한 리뷰</td>
    <td align="center" width="220"><h3>+32%</h3>추천 정밀도 향상</td>
    <td align="center" width="220"><h3>194</h3>자동 테스트</td>
  </tr>
</table>

<sub>2026-11-30 수집 데이터 기준 (리뷰 30개 언어). +32%는 가장 좋은 단일 신호 대비 Precision@10이며,<br/>태그 기반 대리 지표로 잰 값입니다. 자세한 조건은 <a href="#평가">성능 평가</a>를 보세요.</sub>

</div>

<br/>

<a name="features"></a>

## ✨ 주요 기능

| 기능 | 내용 |
|---|---|
| 🧠 **하이브리드 AI 추천** | 장르·태그, 이미지(CLIP), 리뷰(Sentence-BERT) 유사도를 결합해 게임마다 비슷한 게임 10개를 계산 |
| 🗂️ **큐레이션 섹션** | 신규 인기 급상승 · 최신 출시 · 인기 인디 · 멀티플레이. 기간이 지난 게임은 자동으로 해제 |
| 🔐 **Steam 로그인** | OpenID 2.0 로그인 후 보유 게임과 플레이타임 수집. 위조·재전송 응답 차단 |
| 👤 **개인 추천** | 플레이타임 기반 협업 필터링(SVD). 구조는 완성, **유저 데이터가 쌓이기 전까지는 비어 있음** |
| ⏰ **자동 데이터 파이프라인** | 매일 04:00 수집 → 임베딩 → 추천 갱신. 중단 후 이어서 처리, 실패 시 재시도 |

<a name="how"></a>

## 🧠 추천은 이렇게 동작합니다

| 신호 | 모델 | 입력 | 가중치 |
|---|---|---|:---:|
| 🏷️ 장르·태그 | TF-IDF | Steam 장르, 유저 태그 | **0.60** |
| 🖼️ 이미지 | CLIP `ViT-B/32` (512차원) | 헤더 이미지 | **0.25** |
| 💬 리뷰 | 다국어 Sentence-BERT `MiniLM-L12` (384차원) | 게임당 리뷰 최대 20개의 평균 | **0.15** |

> **최종 점수 = 0.60 × 장르·태그 + 0.25 × 이미지 + 0.15 × 리뷰** (각 항은 코사인 유사도)

CLIP과 Sentence-BERT는 **사전학습 모델**을 파인튜닝 없이 사용합니다. 학습 비용 없이 "태그로는 잡히지 않는 아트
스타일"과 "유저가 그 게임을 어떻게 말하는지"를 추천에 반영하기 위한 선택입니다.

**실제 추천 결과 예시** (2026-11-30 데이터, 상위 4개)

| 고른 게임 | 추천된 비슷한 게임 |
|---|---|
| **Terraria** | Necesse · Tinkerlands · Starbound · Core Keeper |
| **ELDEN RING** | DARK SOULS™ III · DARK SOULS™: REMASTERED · DARK SOULS II: Scholar of the First Sin · ELDEN RING NIGHTREIGN |
| **Hollow Knight** | Hollow Knight: Silksong · Ori and the Will of the Wisps · Well Dweller · ENDER MAGNOLIA: Bloom in the Mist |
| **Euro Truck Simulator 2** | American Truck Simulator · Motor Town: Behind The Wheel · Cheap Car Repair · Farming Simulator 19 |

<sub>잘 맞는 예시를 고른 것입니다. 전체 품질은 아래 정량 평가로 확인하세요.</sub>

<a name="평가"></a>

## 📊 성능 평가

"하이브리드가 정말 더 나은가?"를 확인하려고, **네 가지 설정을 같은 정답으로 비교**하는 평가 파이프라인을
만들었습니다 ([`eval_similar.py`](ai/evaluation/eval_similar.py)).

| 설정 | Precision@10 | | NDCG@10 | Coverage |
|---|:---:|---|:---:|:---:|
| genre-only | 0.127 | `███████████` | 0.132 | 0.416 |
| cv-only | 0.119 | `███████████` | 0.134 | 0.887 |
| nlp-only | 0.169 | `███████████████` | 0.190 | 0.836 |
| **hybrid** | **0.224** | `████████████████████` | **0.247** | **0.908** |
| (참고) 무작위 기대값 | 0.015 | `█` | - | - |

게임 4,513개, 정답이 있는 쿼리 4,449개. 지표 정의와 전체 표는 [results.md](ai/evaluation/results.md).

**평가 설계에서 신경 쓴 점**

- **순환 평가 방지** — 정답을 유저 태그(자카드 ≥ 0.3)로 만들었기 때문에 모델 입력에서는 태그를 제외했고, 이를
  어기면 실패하는 테스트를 두었습니다.
- **기준선 비교** — 무작위 기대값과 신호별 단독 성능을 함께 측정했습니다.
- **민감도 확인** — K(5, 20), 임계값(0.2, 0.4, 0.5), seed(1, 7, 123)를 기본 설정에서 하나씩 바꾼 것까지
  **9번 모두 hybrid가 Precision과 NDCG 1위**였습니다.

<details>
<summary><b>⚠️ 이 수치를 읽을 때의 한계 (펼치기)</b></summary>

<br/>

- 서비스 추천은 게임 간 유사도(item-item)라 정답 라벨이 없습니다. 태그 겹침은 **대리 지표**이며 사람의 판단이 아닙니다.
- 장르와 태그는 완전히 독립이 아니라서 장르 신호가 유리했을 수 있습니다.
- 평가의 genre·hybrid는 태그를 뺀 입력이라 **운영 모델(장르+태그)과 다릅니다.** 따라서 "리뷰가 장르·태그보다 낫다"는
  뜻이 아닙니다.
- 단일 신호 중 nlp는 cv보다 항상 높았고 genre보다도 대체로 높았습니다(임계값 0.2의 Precision만 반대).
  genre와 cv의 순서는 임계값에 따라 바뀝니다.
- 가중치(0.6 / 0.25 / 0.15)는 직관으로 정한 값이며 **다른 가중치와는 비교하지 않았습니다.**
- 협업 필터링은 유저 데이터가 부족해 평가하지 않았습니다.

</details>

```bash
cd ai && python -m evaluation.eval_similar --k 10 --jaccard-threshold 0.3 --seed 42
# → ai/evaluation/results.md, results.json 생성
```

<a name="architecture"></a>

## 🏗️ 아키텍처

```mermaid
flowchart TB
    subgraph AI["ai/ · 매일 04:00 갱신"]
        COLLECT["Steam 데이터 수집<br/>Store · API · SteamSpy"]
        TAG["장르·태그<br/>TF-IDF"]
        IMG["헤더 이미지<br/>CLIP"]
        NLP["유저 리뷰<br/>Sentence-BERT"]
        HYBRID["hybrid · 가중 결합"]
    end

    GDB[("games.db")]
    API["backend · FastAPI"]
    FE["frontend · React"]
    ADB[("app.db<br/>유저 · 세션")]

    COLLECT --> TAG & IMG & NLP
    TAG -- 0.60 --> HYBRID
    IMG -- 0.25 --> HYBRID
    NLP -- 0.15 --> HYBRID
    HYBRID --> GDB
    GDB -- 읽기 전용 --> API
    API <-- /api --> FE
    API <--> ADB
```

**설계 원칙**

- **연구와 서빙 분리** — `ai/`는 PyTorch 등 무거운 의존성으로 결과를 미리 계산하고, `backend/`는 5개의 가벼운
  패키지만으로 그 결과를 읽어 응답합니다.
- **쓰기 방향 고정** — backend는 `games.db`를 읽기 전용으로 열고, 유저 데이터는 별도의 `app.db`에만 씁니다.
  협업 필터링은 `app.db`의 보유 게임을 읽어 학습하고 결과를 `games.db`에 저장합니다.
- **중단에 강한 파이프라인** — 처리한 항목은 건너뛰고, 임베딩은 중간 저장하며, 연속 실패하면 멈춰서 알립니다.

<a name="troubleshooting"></a>

## 🔧 문제 해결 기록

실제 데이터를 끝까지 돌리며 발견하고 해결한 문제들입니다.

| 문제 | 원인 | 해결 | 결과 |
|---|---|---|---|
| **리뷰를 하나도 받지 못함** | Steam이 기존 리뷰 API를 폐기해 첫 화면으로 리다이렉트 | 새 Web API로 교체. 옛 문자열 파라미터는 조용히 무시된다는 점까지 확인 | 4,496개 게임 연속 수집, 실패 0건 |
| **게임 30%에 태그 없음** | SteamSpy가 최근 게임의 태그를 비워서 응답 | Steam 공식 API로 보충. 두 출처의 태그 이름 일치도(자카드 0.96)를 먼저 검증 | 태그 없는 게임 1,338개 → 1개 |
| **로그인 응답 재사용 가능** | Steam 서명만 확인해 다른 사이트용 응답도 통과 | `state` 쿠키 바인딩, nonce 1회 사용, 서명 범위·ID 형식 검증 | 위조 응답 거부, 실제 계정 로그인 정상 |
| **"신규" 섹션에 10년 넘은 게임** | 검색 필터에 옛 게임이 섞이고, 한 번 담긴 게임은 빠지지 않음 | 출시 1년 이내 조건과 섹션 만료 처리 | 섹션 이름에 맞는 최신작 노출 |
| **최신 게임 이미지가 빈칸** | 추측한 CDN 주소가 최근 게임에서 404 | 공식 API가 주는 실제 주소를 저장 | 상위 12개 중 5~6개 빈칸 → 48개 카드 모두 표시 |

## 🛠️ 기술 스택

| 영역 | 기술 |
|---|---|
| **AI / ML** | PyTorch · Sentence-Transformers (CLIP, MiniLM) · scikit-learn (TF-IDF) · Surprise (SVD) |
| **데이터** | Steam Web API · Steam Store · SteamSpy · SQLite · APScheduler |
| **백엔드** | FastAPI · Pydantic · Steam OpenID 2.0 |
| **프론트엔드** | React 18 · TypeScript · Vite · Axios |
| **품질 / 인프라** | pytest · GitHub Actions (Ubuntu · Windows) · Docker Compose · Nginx <sub>(Docker는 미검증)</sub> |

<a name="run"></a>

## 🚀 로컬 실행

명령은 저장소 루트에서 시작합니다. `&&`를 쓰므로 Git Bash(또는 bash/zsh, PowerShell 7) 기준입니다.

**1. 설정과 의존성 설치**

```bash
cp .env.example .env    # STEAM_API_KEY 입력: 로그인 후 프로필·보유 게임 조회용 (수집은 키 없이 동작)
pip install -r ai/requirements.txt -r backend/requirements.txt
```

**2. 데이터 파이프라인** — 최초 1회, 약 6시간(게임 4,500개 기준, 대부분 요청 간격 대기). 중단되어도 같은 명령을
다시 실행하면 이어서 처리합니다.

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

**3. 서버 실행** — 터미널 두 개를 사용합니다.

```bash
cd backend && uvicorn app.main:app --reload        # API: http://localhost:8000
```

```bash
cd frontend && npm install && npm run dev          # 웹: http://localhost:5173
```

**4. 매일 자동 갱신** (선택) — 계속 떠 있어야 하며, 하루치 갱신은 10분 안팎입니다.

```bash
python ai/scheduler.py
```

<details>
<summary><b>알아둘 점</b></summary>

<br/>

- 로그인은 `FRONTEND_BASE_URL`(기본 `http://localhost:5173`)과 **같은 주소**로 접속해야 됩니다
  (`127.0.0.1`로 접속하면 거부됩니다).
- 개인 추천은 다른 유저가 보유한 게임만 추천하므로, 로그인 유저가 1명이면 비어 있습니다.
- Docker: `docker compose -f infra/docker-compose.yml up --build` — 설정은 작성했지만 실행은 검증하지 못했습니다.

</details>

## 🧪 테스트

```bash
(cd ai && pip install -r requirements-dev.txt && pytest)         # 128개: 수집·임베딩 재개·추천·평가
(cd backend && pip install -r requirements-dev.txt && pytest)    # 66개: API·로그인 검증
```

임시 DB와 합성 데이터를 쓰고 네트워크와 모델은 대체해 **torch 없이 빠르게** 돕니다. push/PR마다 GitHub Actions가
Python 3.11, Ubuntu·Windows에서 실행합니다. 외부 API를 호출하지 않으므로 Steam 쪽 API 변경은 수집 로그로 확인합니다.

## 📁 프로젝트 구조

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

## 🗺️ 한계와 다음 단계

| 현재 한계 | 다음 단계 |
|---|---|
| 가중치를 직관으로 정함 | 게임을 검증/테스트로 나눠 가중치 탐색 |
| 평가 정답이 태그 기반 대리 지표 | 사람이 판단한 유사도 라벨로 보완 |
| 유저가 적어 협업 필터링이 비어 있음 | 유저 데이터 축적 후 홀드아웃 평가, 하이브리드에 결합 |
| 로컬 실행만 지원 | Docker 검증 후 서버 배포 |
| 가격은 USD만, 일부 유료 게임이 "무료"로 보일 수 있음 | 스토어 가격으로 교차 확인, 원화 지원 |

## 📚 문서

| 문서 | 내용 |
|---|---|
| [아키텍처](docs/ARCHITECTURE.md) | 지금 실제로 어떻게 동작하는지 |
| [데이터 파이프라인](docs/DATA_PIPELINE_DESIGN.md) | 수집 로직과 겪은 문제들 |
| [AI 모듈](ai/README.md) | 평가 설계와 실행 옵션 |
| [기획](docs/PROJECT_PLAN.md) | 초기 의도와 계획 대비 진행 상황 |

---

<div align="center">
<sub>Steam 및 게임의 명칭과 이미지는 각 권리자의 자산입니다. 이 프로젝트는 Valve와 관계없는 비공식 프로젝트입니다.</sub>
</div>
