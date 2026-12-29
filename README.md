# jp-flight-tracker

인천·김포 출발 일본 4개 도시(도쿄·오사카·후쿠오카·삿포로) 편도 항공권 시세를 매시간 수집해
저장소 안 JSON 파일에 쌓습니다. 서버 없이 GitHub Actions, GitHub Pages, Discord Webhook만 사용합니다.

## 현재 단계

| 단계 | 내용 | 상태 |
| --- | --- | --- |
| 1 | 수집 파이프라인 (`tracker/`, `collect.yml`) | 완료 |
| 2 | 시세 비교 분석 + Discord 특가 알림 (`analysis.py`, `alerts.py`) | 완료 |
| 3 | GitHub Pages 대시보드 (`docs/`, `pages.yml`) | 완료 |

## 수집 방식

`config/settings.yaml`의 `sources` 순서대로 시도하고, 실패하거나 결과가 비면 다음 소스로 넘어갑니다.

1. **travelpayouts**: [Aviasales Data API](https://support.travelpayouts.com/hc/en-us/articles/203956163)
   `prices_for_dates`. 사용자 검색 캐시 기반이라 날짜 공백이 있을 수 있습니다.
2. **google_flights**: [fast-flights](https://pypi.org/project/fast-flights/)로 Google Flights를 파싱.
   키가 필요 없지만 구글 페이지가 바뀌면 깨질 수 있어 폴백으로만 씁니다.

모든 레코드에 `source`가 남으므로 소스가 바뀌어도 통계에서 구분할 수 있습니다.

### 수집 대상 항공편

`config/settings.yaml`의 `filters`에 맞는 항공편만 수집·분석합니다. 지금은 **제주항공(7C)·진에어(LJ)·대한항공(KE) 직항**만 봅니다.

- Travelpayouts는 날짜마다 최저가 1건만 주므로 `direct=true`로 직항 최저가를 받은 뒤 대상 항공사만 남깁니다.
  그 날짜 최저가가 다른 항공사면 그 날짜는 비게 됩니다.
- 빈 출발일을 Google Flights로 날짜별 조회해 채우는 `gap_fill` 기능이 있지만 **꺼 두었습니다**.
  GitHub Actions에서 보내는 요청에 Google이 보안 확인(captcha) 페이지를 돌려줘서 조회가 되지 않습니다.
  켜면 실행 1회에 노선당 8일씩 매시간 다른 날짜를 조회하고, 연속 4회 실패하면 그 실행의 남은 조회를 건너뜁니다.
- 조건이 바뀌기 전에 쌓인 `history.json` 레코드도 분석할 때 같은 조건으로 거릅니다.
- 소스가 3회 연속 실패하면 Discord로 경고를 보내고(실패가 이어지면 24시간마다 다시), 복구되면 한 번 알립니다.
  Google Flights가 막혀도 Travelpayouts 값만으로 계속 돕니다.

## 데이터 파일

| 파일 | 내용 |
| --- | --- |
| `data/history.json` | 누적 시세. 한 줄에 한 레코드. (수집일, 노선, 출발일, 소스)당 하루 한 건, 최신 관측으로 갱신 |
| `data/runs.json` | 실행 기록. 노선별 사용 소스·건수·오류, 연속 전체 실패 횟수 |
| `data/baseline_2024_2025.json` | 도시·월별 기준치. 출처가 확인된 값만 채움 |
| `data/alert_cache.json` | 보낸 알림 기록 (노선·출발일별 마지막 알림가). 중복 알림 차단 |
| `data/series/YYYY-MM.csv` | 실행마다 노선별 최저가·최저가 출발일·평균가 (scope=`all`, 출발 월, 항공사). 큰 변동 감지용 |
| `data/ticks/YYYY-MM.csv` | 노선·출발일 가격이 바뀐 경우만 한 줄 (`prev_krw` = 직전 가격). 마지막 가격은 `ticks/latest.json`. 같은 출발일 변동률 계산용 |
| `data/report_state.json` | 정기 리포트·즉시 알림 마지막 발송 기록 |
| `data/analysis.json` | 대시보드용. 노선·출발 월별 요약(`months`), 출발일별 현재가와 기준 대비(`current`), 수집일별 최저가 추이(`trend`) |
| `data/alert_log.json` | 보낸 알림 목록 (최근 200건, 대시보드 '최근 특가 알림') |

## 특가 판정과 알림

수집 직후 `python -m tracker analyze --notify`가 돌고, 최신 수집분 각 출발일을 아래 기준과 비교합니다.
같은 수집일·노선·출발일에 소스가 여럿이면 최저가 하나만 씁니다.

| 기준 | 계산 | 기본 임계치 |
| --- | --- | --- |
| 월 평균가 | 같은 노선, 같은 출발 월의 다른 출발일 평균 (최근 7일 수집분, 출발일 5개 이상) | 25% |
| 최근 7일 평균가 | 같은 노선·같은 출발일을 지난 7일 동안 본 가격 평균 (3일 이상 관측) | 15% |
| 작년 동기 평균가 | 작년 같은 출발 월 실측 평균. 실측이 부족하면 `baseline_2024_2025.json` 기준치 | 20% |

- 하나라도 넘으면 Discord embed로 알립니다. 출발 2일 이내 편은 제외합니다.
- 이미 알린 노선·출발일은 마지막 알림가보다 5% 이상 더 싸져야 다시 알립니다.
- 실행 1회당 노선별 3건, 전체 10건까지 보내고, 넘친 건은 캐시에 넣지 않아 다음 실행에서 다시 후보가 됩니다.
- 발송에 실패한 건도 캐시에 넣지 않으므로 다음 실행에서 재시도합니다. 출발일이 지난 캐시는 지웁니다.
- 기준치는 `source`가 채워진 값만 씁니다. 출처 없는 기준치는 무시합니다.
- 임계치와 상한은 `config/settings.yaml`의 `analysis`, `alerts`에서 바꿉니다.
- 저렴/보통/비쌈 판정은 작년·재작년 동기 대비 ±10% 기준이며, 기준이 없으면 판정하지 않습니다.

## 시세 변동 리포트

`python -m tracker report --notify`가 노선마다 아래 내용을 Discord로 보냅니다.
시간은 한국 시간 기준이고, 정기 리포트는 `reports.active_months`(기본 12·1·2월)에만 보냅니다.

- **출발 월별** 중간 가격, 최저가(출발일·항공사), 그 달에 가격이 잡힌 출발일 수
- **변동률**: 두 시점에 모두 가격이 있는 **같은 출발일끼리** 평균 가격을 비교합니다(`tracker/fares.py`).
  겹치는 출발일이 3일보다 적으면 `비교 부족`으로 적습니다. 괄호 안은 비교한 날짜 수입니다.
- **그래프**(`tracker/charts.py`): 출발일별 가격(점 하나가 출발일 하나, 색은 항공사)과 도시별 가격 흐름.
  그래프를 만들지 못하면 글만 보냅니다.

Travelpayouts는 출발일마다 가장 싼 직항 1건만 주므로, 여기 나오는 값은 항공사별 평소 시세가 아니라
그 출발일의 최저가입니다. 위탁 수하물이 빠진 편도 가격일 수 있습니다.

| 리포트 | 시점 | 내용 |
| --- | --- | --- |
| 시세 요약 | 0·3·6…21시 구간마다 첫 실행 | 월별 가격, 24시간 변동, 출발일별 가격 그래프 |
| 일간 요약 | 매일 9시 (그 구간의 시세 요약 대신) | 월별 가격, 24시간·7일 변동, 그래프 2장(출발일별 가격, 7일 흐름) |
| 주간 변동 | 월요일 9시 (일간과 함께) | 7일·28일 변동, 28일 흐름 그래프(비교할 기록이 쌓인 뒤부터) |
| 큰 변동 | 항공사별 최저가 출발일의 가격이 직전 실행보다 5% 이상 변동, 노선·항공사별 3시간 쿨다운 | 같은 출발일의 직전 가격 → 지금 가격 (1년 내내) |

큰 변동은 직전 수집이 4시간 안에 있을 때만 비교합니다. 싼 날짜가 새로 잡히거나 사라진 것은 알리지 않습니다.

발송에 실패하면 기록을 남기지 않아 다음 실행에서 다시 보냅니다. 수동 발송: `python -m tracker report --notify --force daily`.
미리보기: `python -m tracker report --dry-run --force daily --save-charts /tmp/charts`.
그래프 글꼴은 나눔고딕(`tracker/assets/`, SIL OFL 1.1)입니다.

## 대시보드

주소: https://noeyseo05.github.io/jp-flight-tracker/

- 도시별 지금 최저가와 판정(같은 노선 출발 월 평균가·최근 7일 평균가 대비 ±10%)
- 수집일별 최저가 추이 차트(도시별, 또는 한 도시의 노선별)
- 노선별 출발일 달력: 칸마다 최저가(만원), 같은 달 평균 대비 색, 특가 조건이면 ★
- 출발 월별 요약표(작년·재작년 비교는 실측 1년이 쌓이는 2027년 12월부터)
- 최근 특가 알림 30건

정적 HTML/CSS/JS(`docs/`)와 Chart.js(`docs/vendor/`, MIT)만 쓰고 비밀값은 없습니다.
`pages.yml`이 `collect`가 끝날 때마다 `docs/`와 `data/`의 `analysis.json`, `alert_log.json`,
`runs.json`을 묶어 배포합니다. `history.json`은 계속 커지므로 사이트에 싣지 않고,
필요한 집계는 `analyze`가 `analysis.json`에 미리 계산해 둡니다.

처음 한 번만: Settings → Pages → Build and deployment → Source를 **GitHub Actions**로 바꿉니다.

로컬 미리보기:

```bash
python -m tracker analyze          # data/analysis.json 생성
mkdir -p docs/data && cp data/{analysis,alert_log,runs}.json docs/data/ 2>/dev/null
python -m http.server -d docs 8000 # http://localhost:8000
```

## 설정

- 노선: `config/routes.yaml`
- 수집 기간·소스 순서·재시도: `config/settings.yaml`
- Secrets (Settings → Secrets and variables → Actions)
  - `TRAVELPAYOUTS_TOKEN`: Travelpayouts API 토큰
  - `DISCORD_WEBHOOK_URL`: Discord 특가 알림

토큰은 코드나 로그에 남기지 않고 `X-Access-Token` 헤더로만 보냅니다.

## 로컬 실행

```bash
pip install -r requirements-dev.txt
pytest -q && ruff check .
TRAVELPAYOUTS_TOKEN=... python -m tracker collect --dry-run --routes ICN-NRT
python -m tracker analyze --dry-run   # 지금 데이터로 알림 후보만 출력
```

`--dry-run`은 파일을 쓰지 않고, `--dump-raw DIR`은 원본 응답을 저장합니다(테스트 픽스처용).

## 워크플로

- `collect.yml`: 매시간 17분에 수집 후 `data/` 변경분을 커밋.
  PR에서는 dry-run으로 실제 응답만 확인하고 원본 응답을 아티팩트로 올립니다.
- `collect.yml`은 수집 뒤 `analyze --notify`(특가)와 `report --notify`(변동 리포트)를 돌리고 `data/`를 함께 커밋합니다.
- `pages.yml`: `collect` 완료 후, 또는 `docs/` 변경이 main에 들어오면 GitHub Pages에 배포.
- `ci.yml`: ruff + pytest.
