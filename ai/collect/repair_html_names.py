"""HTML 문자 참조가 그대로 저장된 게임 이름을 복구한다 (일회성 리페어).

원인: discover_sections.py가 스토어 검색 결과 HTML에서 이름을 뽑을 때 문자
참조를 풀지 않아 "Mount &amp; Blade"처럼 저장됐다. 검색 결과 이름이 기존
이름을 덮어쓰므로 SteamSpy에서 받은 정상 이름도 바뀌었다
(discover_sections.py는 이미 수정됨). 검색 결과에 계속 나오는 게임은 다음
수집에서 고쳐지지만 빠진 게임은 남으므로, 이 스크립트로 한 번에 고친다.

네트워크 호출이 없고, 여러 번 실행해도 된다.
"""

import html
import re
import sys
from datetime import datetime, timezone

from db import get_connection

# 세미콜론으로 끝나는 참조만 푼다 — "Q&A"처럼 이름에 원래 있는 &는 건드리지 않는다.
ENTITY_RE = re.compile(r"&(?:#[0-9]+|#x[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);")

sys.stdout.reconfigure(encoding="utf-8")


def unescape_entities(name: str) -> str:
    return ENTITY_RE.sub(lambda m: html.unescape(m.group(0)), name)


def main() -> None:
    conn = get_connection()
    rows = conn.execute("SELECT appid, name FROM games WHERE name LIKE '%&%;%'").fetchall()
    changes = [
        (fixed, appid) for appid, name in rows if (fixed := unescape_entities(name)) != name
    ]
    now = datetime.now(timezone.utc).isoformat()
    conn.executemany(
        "UPDATE games SET name = ?, last_updated_at = ? WHERE appid = ?",
        [(name, now, appid) for name, appid in changes],
    )
    conn.commit()
    conn.close()
    print(f"완료: 이름 {len(changes)}개 복구")


if __name__ == "__main__":
    main()
