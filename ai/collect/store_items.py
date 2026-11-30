"""Steam 공식 Web API(키 불필요)의 공통 부분.

IStoreBrowseService/GetItems는 여러 게임의 스토어 정보를 한 번에 돌려준다
(enrich_tags.py, enrich_images.py가 사용).
"""

import json

from net import FetchError, get_json

GET_ITEMS_API = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
BATCH_SIZE = 50


def response_object(data, label: str) -> dict:
    """Web API 응답의 'response' 객체. 형식이 다르면 FetchError."""
    if not isinstance(data, dict) or not isinstance(data.get("response"), dict):
        raise FetchError(f"{label}: 응답에 'response' 객체가 없음")
    return data["response"]


def get_store_items(appids: list[int], data_request: dict, label: str) -> list[dict]:
    query = {
        "ids": [{"appid": a} for a in appids],
        "context": {"language": "english", "country_code": "US"},
        "data_request": data_request,
    }
    data = get_json(
        GET_ITEMS_API,
        {"input_json": json.dumps(query, separators=(",", ":"))},
        label=label,
        timeout=30,
    )
    return response_object(data, label).get("store_items", [])
