from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.auth import router as auth_router
from app.api.games import router as games_router
from app.api.users import router as users_router
from app.core.db import GamesDBNotReady

app = FastAPI(title="steamrec API")
app.include_router(games_router)
app.include_router(auth_router)
app.include_router(users_router)


@app.exception_handler(GamesDBNotReady)
def games_db_not_ready(request: Request, exc: GamesDBNotReady) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "게임 데이터가 아직 없습니다. 데이터 파이프라인을 먼저 실행하세요."},
    )


@app.get("/health")
def health():
    return {"status": "ok"}
