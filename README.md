# jp-flight-tracker

인천·김포 출발 일본 4개 도시(도쿄·오사카·후쿠오카·삿포로) 편도 항공권 시세를 6시간마다 수집해
저장소 안 JSON 파일에 쌓습니다. 서버 없이 GitHub Actions, GitHub Pages, Discord Webhook만 사용합니다.

## 현재 단계

| 단계 | 내용 | 상태 |
| --- | --- | --- |
| 1 | 수집 파이프라인 (`tracker/`, `collect.yml`) | 진행 중 |
| 2 | 시세 비교 분석 + Discord 특가 알림 | 예정 |
| 3 | GitHub Pages 대시보드 (`docs/`) | 예정 |

## 수집 방식

`config/settings.yaml`의 `sources` 순서대로 시도하고, 실패하거나 결과가 비면 다음 소스로 넘어갑니다.

1. **travelpayouts**: [Aviasales Data API](https://support.travelpayouts.com/hc/en-us/articles/203956163)
   `prices_for_dates`. 사용자 검색 캐시 기반이라 날짜 공백이 있을 수 있습니다.
2. **google_flights**: [fast-flights](https://pypi.org/project/fast-flights/)로 Google Flights를 파싱.
   키가 필요 없지만 구글 페이지가 바뀌면 깨질 수 있어 폴백으로만 씁니다.

모든 레코드에 `source`가 남으므로 소스가 바뀌어도 통계에서 구분할 수 있습니다.

## 데이터 파일

| 파일 | 내용 |
| --- | --- |
| `data/history.json` | 누적 시세. 한 줄에 한 레코드. (수집일, 노선, 출발일, 소스)당 하루 한 건, 최신 관측으로 갱신 |
| `data/runs.json` | 실행 기록. 노선별 사용 소스·건수·오류, 연속 전체 실패 횟수 |
| `data/baseline_2024_2025.json` | 도시·월별 기준치. 출처가 확인된 값만 채움 |
| `data/alert_cache.json` | 중복 알림 차단용 (2단계부터 사용) |

## 설정

- 노선: `config/routes.yaml`
- 수집 기간·소스 순서·재시도: `config/settings.yaml`
- Secrets (Settings → Secrets and variables → Actions)
  - `TRAVELPAYOUTS_TOKEN`: Travelpayouts API 토큰
  - `DISCORD_WEBHOOK_URL`: 2단계부터 사용

토큰은 코드나 로그에 남기지 않고 `X-Access-Token` 헤더로만 보냅니다.

## 로컬 실행

```bash
pip install -r requirements-dev.txt
pytest -q && ruff check .
TRAVELPAYOUTS_TOKEN=... python -m tracker collect --dry-run --routes ICN-NRT
```

`--dry-run`은 파일을 쓰지 않고, `--dump-raw DIR`은 원본 응답을 저장합니다(테스트 픽스처용).

## 워크플로

- `collect.yml`: 6시간마다(UTC 00:17, 06:17, 12:17, 18:17) 수집 후 `data/` 변경분을 커밋.
  PR에서는 dry-run으로 실제 응답만 확인하고 원본 응답을 아티팩트로 올립니다.
- `ci.yml`: ruff + pytest.
