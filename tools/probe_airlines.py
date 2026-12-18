# ruff: noqa: E501
"""항공사 공식 사이트가 GitHub Actions에서 열리는지, 봇 차단이 있는지 확인하는 일회성 점검.

수집에는 쓰지 않는다. 공개 페이지에 GET 한 번씩만 보낸다.
"""

from __future__ import annotations

import re

import requests

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
)
PAGES = {
    "Peach 홈": "https://www.flypeach.com/ko",
    "제주항공 홈": "https://www.jejuair.net/ko/main/base/index.do",
    "진에어 홈": "https://www.jinair.com/",
    "대한항공 홈": "https://www.koreanair.com/",
    "대한항공 노선 페이지": "https://www.koreanair.com/flights/ko/flights-from-seoul-to-tokyo",
}
SIGNS = {
    "akamai": ("akamai", "_abck", "bm_sz", "reference #"),
    "imperva": ("incapsula", "_incap_", "visid_incap"),
    "cloudflare": ("cf-ray", "cf_chl", "just a moment"),
    "captcha": ("captcha", "unusual traffic"),
    "access denied": ("access denied", "request unsuccessful", "forbidden"),
}


def main() -> None:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9", "Accept": "text/html"})
    for name, url in PAGES.items():
        try:
            r = s.get(url, timeout=20)
        except requests.RequestException as exc:
            print(f"::warning::{name}: 연결 실패 {type(exc).__name__}")
            continue
        text = r.text or ""
        blob = (
            text[:20000]
            + " "
            + " ".join(f"{k}={v}" for k, v in r.headers.items())
            + " "
            + " ".join(r.cookies.keys())
        ).lower()
        found = [k for k, words in SIGNS.items() if any(w in blob for w in words)]
        m = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
        title = re.sub(r"\s+", " ", m.group(1)).strip()[:50] if m else "-"
        price = re.search(r"KRW\s?[\d,]+", text)
        level = (
            "notice"
            if r.status_code == 200 and "captcha" not in found and "access denied" not in found
            else "warning"
        )
        print(
            f"::{level}::{name}: {r.status_code}, {len(text)}B, title '{title}', "
            f"server={r.headers.get('server', '-')}, 신호={found or '-'}"
            + (f", 가격표시 {price.group(0)}" if price else "")
        )


if __name__ == "__main__":
    main()
