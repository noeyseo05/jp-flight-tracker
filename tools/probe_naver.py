# ruff: noqa: E501
"""네이버 항공권 비공식 조회가 GitHub Actions에서 되는지 확인하는 일회성 점검 스크립트.

수집에는 쓰지 않는다. 결과는 워크플로 주석(::notice::/::warning::)으로 남긴다.
요청은 노선 1개·날짜 1개에 대해 최대 3번만 보낸다.
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import date, timedelta

import requests

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
)
GQL = "https://airline-api.naver.com/graphql"
QUERY = """
query getInternationalList($trip: InternationalList_TripType!, $itinerary: [InternationalList_itinerary]!,
  $adult: Int = 1, $child: Int = 0, $infant: Int = 0, $fareType: InternationalList_CabinClass!,
  $where: InternationalList_DeviceType = pc, $isDirect: Boolean = false, $stayLength: String,
  $galileoKey: String, $galileoFlag: Boolean = true, $travelBizKey: String, $travelBizFlag: Boolean = true) {
  internationalList(input: {trip: $trip, itinerary: $itinerary, person: {adult: $adult, child: $child,
    infant: $infant}, fareType: $fareType, where: $where, isDirect: $isDirect, stayLength: $stayLength,
    galileoKey: $galileoKey, galileoFlag: $galileoFlag, travelBizKey: $travelBizKey,
    travelBizFlag: $travelBizFlag}) {
    galileoKey galileoFlag travelBizKey travelBizFlag totalResCnt resCnt
    results { airlines airports fareTypes schedules fares errors }
  }
}
"""


def note(level: str, msg: str) -> None:
    print(f"::{level}::naver probe: {msg[:900]}")


def hint(text: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", text or "", re.S | re.I)
    title = re.sub(r"\s+", " ", m.group(1)).strip()[:60] if m else "-"
    return f"title '{title}', {len(text or '')}B"


def main() -> int:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    depart = date.today() + timedelta(days=30)
    ymd = depart.strftime("%Y%m%d")

    try:
        r = s.get("https://flight.naver.com/", timeout=15)
        note("notice", f"GET flight.naver.com -> {r.status_code}, {hint(r.text)}")
    except requests.RequestException as exc:
        note("warning", f"GET flight.naver.com 실패: {type(exc).__name__}")

    variables = {
        "adult": 1,
        "child": 0,
        "infant": 0,
        "where": "pc",
        "isDirect": True,
        "fareType": "Y",
        "trip": "OW",
        "itinerary": [{"departureAirport": "ICN", "arrivalAirport": "NRT", "departureDate": ymd}],
        "galileoFlag": True,
        "travelBizFlag": True,
    }
    headers = {
        "Content-Type": "application/json",
        "Origin": "https://flight.naver.com",
        "Referer": f"https://flight.naver.com/flights/international/ICN-NRT-{ymd}?adult=1&isDirect=true&fareType=Y",
    }
    keys: dict = {}
    for attempt in range(3):
        body = {
            "operationName": "getInternationalList",
            "variables": variables | keys,
            "query": QUERY,
        }
        try:
            r = s.post(GQL, json=body, headers=headers, timeout=20)
        except requests.RequestException as exc:
            note("warning", f"POST graphql 실패: {type(exc).__name__}: {str(exc)[:200]}")
            return 0
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            note(
                "warning",
                f"POST graphql -> {r.status_code}, {r.headers.get('content-type')}, {hint(r.text)}",
            )
            return 0
        doc = r.json()
        if doc.get("errors"):
            msgs = "; ".join(str(e.get("message"))[:150] for e in doc["errors"][:3])
            note("warning", f"graphql errors: {msgs}")
            return 0
        data = (doc.get("data") or {}).get("internationalList") or {}
        res = data.get("results") or {}
        sched = res.get("schedules") or []
        fares = res.get("fares") or {}
        n_sched = (
            sum(len(x) for x in sched)
            if isinstance(sched, list) and sched and isinstance(sched[0], dict)
            else len(sched)
        )
        note(
            "notice",
            f"attempt {attempt + 1}: totalResCnt={data.get('totalResCnt')} resCnt={data.get('resCnt')} "
            f"schedules={n_sched} fares={len(fares)} airlines={list(res.get('airlines') or {})[:12]}",
        )
        if attempt == 0 or not fares:
            sample = json.dumps(fares if fares else res, ensure_ascii=False)[:600]
            note("notice", f"sample: {sample}")
        if fares:
            first = next(iter(fares.values()))
            note("notice", f"fare sample: {json.dumps(first, ensure_ascii=False)[:800]}")
            return 0
        keys = {k: data.get(k) for k in ("galileoKey", "travelBizKey") if data.get(k)}
        keys |= {
            "galileoFlag": bool(data.get("galileoKey")),
            "travelBizFlag": bool(data.get("travelBizKey")),
        }
        time.sleep(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
