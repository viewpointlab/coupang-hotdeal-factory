# coupang-hotdeal-factory — 쿠팡 핫딜 감시 → 오픈채팅방 복붙 초안 자동 공장

쿠팡(`coupang.com`)에 **직접 접속하지 않고**(봇 차단 회피), 공개 핫딜 커뮤니티/RSS에 올라온 **쿠팡 특가 글만** 모아
**오픈채팅방에 바로 붙여넣을 초안**(가격·배송·한 줄 포인트 + 출처 URL + `[여기에 쿠팡 파트너스 링크 붙여넣기]` + 공정위 고지)을
만들어 두는 0원 파이프라인입니다.

- 두뇌: **Gemini 무료 API** (`gemini-3.5-flash-lite` → 실패 시 `gemini-3.5-flash` … 자동 전환)
- 손발: **GitHub Actions** — 매일 4회(09:00 · 13:00 · 18:00 · 21:00 KST) + `workflow_dispatch` 수동 실행
- 결과물: `drafts/YYYY-MM-DD-HH.md` · **GitHub Issue** `[쿠팡 핫딜] YYYY-MM-DD · N건`(그날 이슈에 누적 갱신) · Actions Summary
- **한 회차에 자동화가 최대 10건**을 가격대 믹스로 골라 올리고(2만 원 이상 먼저 · 1만 원 이하 미끼는 2~3건 상한), **최종 게시할 5건(미끼 1 + 2만 원 이상 4)은 클레어와 오빠가 그 10건 중에서 추린다** (아래 「가격대 믹스 · 운영 방식」 절)
- **요일별 특가 보드**: <https://salim-hotdeal-board.pages.dev/> — `drafts/` 를 요일별 탭으로 보여주는 Cloudflare Pages 보드 (아래 「살림줍줍 특가 보드」 절)
- **자동 게시·자동 발송은 없습니다.** 초안만 만들어 두고, 사람이 폰에서 파트너스 링크를 넣어 복붙합니다.

## 매 실행마다 하는 일

1. **수집** — 아래 공개 소스에서 목록을 읽고 `쿠팡 / 로켓 / 와우 / coupang`이 포함된 글만 남긴다(최근 24시간, 부족하면 48시간까지).
2. **상세 추출** — 각 글의 상세 페이지에서 상품명·가격·배송비·할인율·품절/종료 여부·게시 시각·원문 URL·(있으면) 쿠팡 상품 URL을 **있는 그대로** 뽑는다.
   - 할인율은 원문에 적힌 것만 쓴다. 계산·창작하지 않는다.
   - 파싱한 가격으로 `price_num`·`price_bucket`(main 2만 원 이상 / mid 1만~2만 원 / bait 1만 원 이하)을 붙인다.
3. **중복 제거** — `state/seen.json`(본 글 id) + 상품명+가격 키(교차 출처 중복) + 쿠팡 상품 id.
4. **가격대 믹스 후보 선별** — 위 버킷으로 Gemini에 보낼 후보를 고른다(본 게임 6 → 중간가 2 → 미끼 2 → 빈자리 → 예비).
5. **초안** — Gemini가 후보별로 `product_name` · `price_line` · `point_line`을 JSON으로 작성. 검증을 통과한 초안도 코드가 한 번 더 믹스 규칙으로 골라 **2만 원 이상 먼저 정렬**한다.
6. **조립·검증** — 스크립트가 출처 URL(확인용)·게시 시각·`[여기에 쿠팡 파트너스 링크 붙여넣기]`·공정위 문구를 붙이고,
   - 후보(원문)에 없는 숫자(가짜 할인율 등)가 있으면 탈락
   - `price_line`에 확인된 가격이 없으면 탈락
   - 근거 없는 과장 표현(`역대 최저`, `완판`, `품절 임박`, `100%`, `보장` …)이 있으면 탈락
   - URL·`파트너스`·`수수료` 문구가 생성문에 들어가면 탈락
7. **저장** — `drafts/YYYY-MM-DD-HH.md` 커밋 · GitHub Issue 생성/갱신 · `state/seen.json` 기록.

## 가격대 믹스 · 운영 방식 (자동화 10건 → 최종 5건)

한 회차에 싼 것(3~4천 원대)만 몰리지 않도록, **자동화는 가격대별로 균형 잡힌 최대 10건**을 Issue에 올리고,
**최종 게시 5건(미끼 1 + 2만 원 이상 4)** 은 클레어와 오빠가 그 10건 중에서 고른다.

| 구간 | 가격 | 자동화(10건) 목표 | 규칙 |
| --- | --- | --- | --- |
| **main · 본 게임** | 20,000원 이상 | **6건 우선** | 대용량 생필품·가전·디지털·육아·생활용품 등 수수료가 실제로 나오는 단가. 가장 먼저 고르고 출력도 맨 앞에 온다 |
| **mid · 중간가** | 10,001~19,999원 | **2건** | 2만 원 이상이 6건이 안 될 때 부족분 먼저 채움 |
| **bait · 미끼** | 10,000원 이하 | **2건** (절대 상한 **3건**) | 방 유입·클릭용. 다른 구간이 비었을 때만 3건까지 허용 |

- 목표대로 10건이 안 차면 **있는 후보로만** 채운다(본 게임 예비 → 중간가 예비 → 미끼는 3건 상한 안에서). **없는 상품을 지어내지 않는다** — 모자라면 적게 올린다.
- 모든 후보가 1만 원 이하뿐인 회차는 **최대 3건**에서 멈춘다(싼 것 10건을 억지로 채우지 않음).
- 출력 정렬·표기: `## 1. [본 게임 · 2만 원 이상] 상품명 — 29,900원` 처럼 **2만 원 이상이 먼저**, 제목과 메타 줄에 가격대가 붙는다.
- **최종 5건 고르기(사람)**: Issue의 10건 중 ① 2만 원 이상 4건 + ② 1만 원 이하 1건을 고른다. 파트너스 링크를 붙여 오픈채팅방에 붙여넣고, 특가 보드(`drafts/` → `./refresh_board.sh`)에 올린다.
- 규칙은 `config.json` 의 `price_mix`(아래 표)와 `prompts/hotdeal_ko.md` 에 함께 들어 있고, 코드(`select_mixed_drafts`)가 최종 강제한다.

## 실제로 뚫린 공개 소스 (2026-12-31 KST 실측)

| 소스 | 주소 | 응답 | 뽑히는 것 | 하루 쿠팡 특가 |
| --- | --- | --- | --- | --- |
| **아카라이브 핫딜** | `https://arca.live/b/hotdeal` (+`?p=2`) | 200 HTML | 목록: 쇼핑몰 배지·가격·배송·작성시각(UTC) / 상세: 링크·쇼핑몰·상품명·가격·배송비·본문 | 10건+ |
| **개드립 핫딜** | `https://www.dogdrip.net/hotdeal` | 200 HTML | 목록 8건: 제목·카테고리·시각(썸네일 `t=` epoch) / 상세 표: 링크·쇼핑몰·상품명·가격 + 본문 | 1~2건 |
| **핫딜모음 RSS** | `https://hotdealmoeum.com/rss.xml` → `/deal/{id}` | 200 XML/HTML | 50건 중 쿠팡 8~10건: 제목·가격·무료배송·판매처(쿠팡)·원문 커뮤니티(뽐뿌·루리웹·어미새·맘이베베 등)·원문 글 링크·추천/댓글/조회 | 8~10건 |
| **클리앙 알뜰구매** | `https://www.clien.net/service/search?q=쿠팡&sort=recency&boardCd=jirum` | 200 HTML | 제목·가격·게시시각·본문, 상세 `<h1>[품절]`로 품절 감지 | 월 1~2건(희소) |

### 데이터센터 IP에서 직접 막힌 곳 (그래서 핫딜모음 RSS로 대신 받음)

| 소스 | 결과 |
| --- | --- |
| 뽐뿌 `ppomppu.co.kr` (RSS·핫딜) | 403 (nginx) |
| 루리웹 `bbs.ruliweb.com/market/board/1020` | 연결 타임아웃 |
| 쿨엔조이 `coolenjoy.net/bbs/jirum` | 연결 타임아웃 |
| 어미새 `eomisae.co.kr` | 403 |
| 퀘이사존 `quasarzone.com` | Cloudflare 403 |
| 에펨코리아 `fmkorea.com/hotdeal` | 430 보안 차단 |
| 오늘의유머·다모앙 | Cloudflare 차단 |

→ 뽐뿌·루리웹·어미새·맘이베베 등의 쿠팡 특가는 **핫딜모음 RSS**가 5분마다 중계하므로, 그 RSS를 통해 간접 수집한다.

### GitHub Actions 러너 실측 (2026-12-31 12:47 KST, Run #2)

- GitHub Actions 러너(해외 데이터센터 IP)에서는 **아카라이브가 HTTP 403** → 오류를 기록하고 자동으로 건너뛴다.
- 실제 Actions 수집: 핫딜모음 RSS 12건 · 개드립 1건 · 클리앙 0건 · 아카라이브 0건(403) → 후보 8건 → Gemini 초안 3건 생성 성공. (2026-12-31 첫 세팅 당시 `draft_count=3` 실측 — 이후 **10건 · 가격대 믹스**로 변경)
- 즉 Actions에서는 **핫딜모음 RSS + 개드립**으로 동작하고, 국내 IP(로컬 실행)에서는 아카라이브가 추가로 붙는다.

## 복붙 본문 형식

```
🔥 쿠팡 핫딜 · 해표 양조식초, 1.8L, 2개

💰 2,880원 · 무료배송
✨ 1.8L 두 병 2,880원 — 집에 하나 두면 두고두고 쓰는 식초

🔎 출처(확인용): https://arca.live/b/hotdeal/193877410
🕒 게시: 2026-12-31 10:11 KST · 아카라이브 핫딜
🛒 [여기에 쿠팡 파트너스 링크 붙여넣기]

이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.
```

## 폰에서 쓰는 법

1. GitHub 앱 알림에서 `[쿠팡 핫딜] YYYY-MM-DD · N건` Issue를 연다 (또는 `drafts/최신.md`).
2. `복붙 본문` 코드 블록을 복사한다.
3. `[여기에 쿠팡 파트너스 링크 붙여넣기]` 자리에 본인 파트너스 링크를 넣어 오픈채팅방에 붙여넣는다.

## 설정 (`config.json` · `prompts/hotdeal_ko.md`)

| 키 | 뜻 |
| --- | --- |
| `window_hours` / `fallback_window_hours` | 1차 수집 범위(24시간) / 초안이 모자랄 때 넓힐 범위(48시간) |
| `candidate_limit` | Gemini에 검토시킬 후보 수(14 — 초안 10건 + 예비) |
| `enrich_limit` | 상세 페이지를 받아볼 최신 후보 수(기본 `candidate_limit × 2`) |
| `draft_count` | 한 실행의 최대 초안 수(10) |
| `price_mix.main_min_krw` / `bait_max_krw` | 본 게임 가격 하한(20000) / 미끼 가격 상한(10000) |
| `price_mix.main_target` / `mid_target` / `bait_target` | 10건 목표 배분 — 본 게임 6 · 중간가 2 · 미끼 2 |
| `price_mix.bait_hard_max` | 미끼 절대 상한(3) — 다른 구간이 비었을 때 빈자리를 메워도 넘지 않음 |
| `max_body_chars` | 복붙 본문 최대 길이(900자) |
| `models` | Gemini 모델 우선순위(무료 티어) |
| `keyword_include` | 통과시킬 키워드(`쿠팡`, `로켓`, `와우`, `coupang`) |
| `soldout_keywords` | 품절/종료로 보고 제외할 낱말 |
| `claim_words` | 원문에 없으면 초안에서 막을 과장 표현 |
| `sources.*` | 소스별 on/off·주소·페이지 수 |
| `prompt_file` | 초안 작성 지시문 |

## 시크릿

`Settings → Secrets and variables → Actions → New repository secret`

- `GEMINI_API_KEY` — Google AI Studio 무료 키 (이 워크플로가 쓰는 유일한 시크릿)

`GITHUB_TOKEN`은 워크플로가 자동 제공합니다 (`permissions: contents: write, issues: write`).

## 수동 실행

- Actions 탭 → `coupang-hotdeal-watch` → **Run workflow**
  - `limit` 기본값은 **10** (비우면 `config.json`의 `draft_count`)
  - `dry_run` 체크 시 수집·선별만 하고 Gemini 호출 안 함

로컬 실행 (키는 환경변수로만 — 파일에 적지 않음):

```bash
export GEMINI_API_KEY="..."
python3 fetch_hotdeals.py              # 전체 실행 (drafts/ 저장)
python3 fetch_hotdeals.py --dry-run     # 수집·선별만
python3 fetch_hotdeals.py --no-issue    # GitHub Issue 없이 로컬만
python3 fetch_hotdeals.py --no-state    # seen.json 갱신 안 함
```

의존성은 파이썬 표준 라이브러리뿐입니다 (pip install 없음).

## 안전·한계

- **쿠팡 직접 요청 금지**: `assert_not_coupang()`이 `coupang.com`·`*.coupang.com` 요청을 코드 수준에서 막습니다.
  상품 URL은 원문 글에 적힌 **텍스트만** 옮겨 적고, 접속하지 않습니다. (원문 글에 붙은 파트너스 링크는 재사용하지 않습니다.)
- 자동 게시·자동 발송 없음 — 초안 파일과 이슈만 만듭니다.
- 없는 숫자·할인율을 만들지 못하도록 프롬프트 + 검증 코드가 이중으로 막습니다.
- 개드립은 상대 시각(예: `20 시간 전`)과 썸네일 타임스탬프로 게시 시각을 **근사**합니다.
- 같은 상품이 여러 커뮤니티에 올라오면 상품명+가격 키로 하나만 남기며, 이름이 크게 다르면(예: 브랜드명 차이) 둘 다 남을 수 있습니다.
- GitHub 크론은 예정 시각보다 몇 분~수십 분 늦게 돌 수 있습니다.
- 무료 Gemini API는 가끔 503(과부하)을 내서 다음 모델로 자동 전환합니다.
- 공개 저장소는 Actions 무료 한도가 사실상 무제한입니다.

---

## 🗓️ 살림줍줍 특가 보드 (Cloudflare Pages · 0원)

**라이브**: https://salim-hotdeal-board.pages.dev/

공장이 `drafts/*.md` 에 쌓아 둔 **실제 수집 특가만** 요일별 탭(`오늘`·`월`·`화`·`수`·`목`·`금`·`토`·`일`)으로 보여주는 정적 보드입니다.
외부 빌드 툴 없이 순수 HTML/CSS/JS + `data/deals.json` 하나로 돌고, 호스팅은 Cloudflare Pages 무료 플랜(상업용 OK)입니다.
없는 특가·가짜 할인율은 만들지 않으며, 초안에 적힌 값만 그대로 옮깁니다.

### 구성

| 경로 | 역할 |
| --- | --- |
| `build_site.py` | `drafts/*.md` 파싱 → `data/deals.json` → `dist/` 빌드 (+ 종료·품절 라이브 재확인) |
| `web/` | 정적 사이트 소스 — `index.html` · `styles.css` · `app.js` · `favicon.svg` · `_headers` |
| `board.json` | 보드 설정 — 제목·부제·공정위 고지·오픈채팅방 링크(`openchat_url`, 미정이면 `null` → 배너 숨김) |
| `partners/links.json` | 쿠팡 파트너스 링크를 넣는 곳 (키: 딜 id 또는 원문 URL) |
| `data/deals.json` | 빌드 결과 — 보드가 fetch 하는 실제 데이터 |
| `state/status.json` | 라이브 재확인 결과 기록 (`closed` 판정은 다음 빌드에서도 유지) |
| `dist/` | Cloudflare Pages 로 올리는 배포본 (`web/` + `data/deals.json`) |
| `deploy_pages.py` | Cloudflare Pages Direct Upload 배포 (프로젝트 `salim-hotdeal-board`) |
| `refresh_board.sh` | **원클릭 갱신** — `git pull` → `build_site.py` → `deploy_pages.py` |

### 원클릭 갱신

```bash
cd projects/coupang-hotdeal-factory
./refresh_board.sh                 # 최신 drafts 당기기 → 빌드(+라이브 재확인) → 배포
./refresh_board.sh --no-recheck    # 라이브 재확인 없이 빌드 + 배포
python3 build_site.py              # 빌드만 (data/deals.json · dist/)
CF_API_TOKEN=... python3 deploy_pages.py   # 배포만 (dist/ → https://salim-hotdeal-board.pages.dev)
```

`CF_API_TOKEN` 은 금고의 이름 있는 시크릿(`CF_API_TOKEN`)이 환경변수로 들어옵니다. `CF_ACCOUNT_ID` 는 `3b9ca590d44dceb1a3bdf593b300c2dc`.
`deploy_pages.py` 는 `dist/` 에 핵심 파일이 없거나 `deals` 목록에 `active` 가 아닌 특가가 섞여 있으면 배포를 거부합니다(exit 1).

> GitHub Actions 자동 재배포는 아직 연결하지 않았습니다. 붙이려면 저장소 시크릿에 `CF_API_TOKEN` 을 추가하고
> `hotdeal-watch.yml` 마지막에 `python build_site.py && python deploy_pages.py` 스텝을 넣으면 됩니다.

### 데이터 스키마 (`data/deals.json`)

```json
{
  "schema_version": 1,
  "generated_at": "2026-12-31T13:05:38+09:00",
  "timezone": "Asia/Seoul",
  "board": {
    "title": "살림줍줍 특가 보드",
    "subtitle": "쿠팡 특가만 모아서 · 요일별로 한눈에",
    "notice": "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.",
    "refresh_note": "매일 09·13·18·21시 자동 갱신",
    "openchat_url": null,
    "repo_url": "https://github.com/viewpointlab/coupang-hotdeal-factory"
  },
  "today": "2026-12-31",
  "today_weekday": "목",
  "counts": { "total": 3, "active": 3, "closed": 0 },
  "days": [ { "date": "2026-12-31", "weekday": "목", "weekday_num": 3, "count": 3 } ],
  "deals": [
    {
      "id": "moeum:264774",
      "product_name": "아빠새) 붙이는 키재기 동물스티커",
      "price_display": "3,890원",
      "price_krw": 3890,
      "point_line": "붙이는 키재기 동물스티커 3,890원에 나왔어요",
      "delivery": "",
      "discount": "",
      "source_label": "핫딜모음·어미새",
      "source_url": "https://eomisae.co.kr/rt/218357249",
      "posted_at": "2026-12-31T12:33:00+09:00",
      "posted_display": "2026-12-31 12:33 KST",
      "date": "2026-12-31",
      "weekday": "목",
      "weekday_num": 3,
      "status": "active",
      "closed_reason": null,
      "closed_at": null,
      "partners_url": null,
      "link_status": "source_only",
      "badge": "출처 확인"
    }
  ],
  "closed": []
}
```

- **`status`**: `active` | `closed`. 보드가 그리는 목록은 **`deals`(active만)** 이고, `closed` 특가는 `closed` 배열에 기록만 남기고 노출 목록에서 빠집니다(자동 삭제).
- `deals`·`closed` 의 모든 특가 항목에 `status` 필드가 들어 있습니다.
- `days` 는 active 특가가 있는 날짜별 요약, `today` 는 가장 최근 수집일(요일 탭 `오늘` 의 기준).

### 특가 종료·품절 감지 → 보드 자동 제외(삭제) 규칙

`build_site.py` 가 아래 중 하나라도 잡히면 그 특가를 **`closed`** 로 판정하고 **`deals` 노출 목록에서 뺍니다**(삭제):

1. **정적 감지(초안 파싱)** — 원문 제목·발췌·본문에 `[종료]` · `[품절]` · `[마감]` · `종료됨` · `품절됨` · `마감됨` · `판매종료` 표시, 또는 수집 당시 `sold_out=true`("품절/종료: 예"), 또는 `config.json` 의 `soldout_keywords`.
2. **라이브 재확인(기본 켜짐, 빌드마다)** — active 특가의 **핫딜모음 중계 페이지(`https://hotdealmoeum.com/deal/{id}`) → 원문 글 URL** 순으로 다시 받아서
   - HTTP **404 · 410** (글이 내려감) → `closed`
   - JSON-LD 재고 상태 `OutOfStock` · `SoldOut` · `Discontinued` → `closed`
   - `<title>` · `<h1>` · 상품명에 위 종료·품절 표시 → `closed`
   - 200 정상 → `active`
   - 403 · 타임아웃 등으로 판단 불가 → 기존 상태 유지
   - 쿠팡(`coupang.com`) 직접 요청은 코드 가드로 막혀 있습니다.
   닫힌 판정은 `state/status.json` 에 남아 다음 빌드에서도 유지되며, 끄려면 `--no-recheck`.

### 제휴 링크(파트너스 링크) 넣는 법

`partners/links.json`:

```json
{
  "links": {
    "moeum:264774": "https://link.coupang.com/re/AFFSDP?lptag=...",
    "https://eomisae.co.kr/rt/218368017": "https://link.coupang.com/re/AFFSDP?lptag=..."
  }
}
```

- 키는 딜 id(`moeum:264774`) 또는 원문 글 URL 둘 다 지원합니다. 링크를 넣고 다시 빌드하면 `partners_url` 이 채워지고
  배지가 **`파트너스 링크`**, 버튼이 **`쿠팡 최저가 보기 →`** 로 바뀝니다(`rel="sponsored noopener noreferrer"`).
- 링크가 없으면 `partners_url: null` · 배지 **`출처 확인`** · 버튼은 `원문 글 보기 ↗` + `파트너스 링크 준비 중` 문구만 노출됩니다(허위 링크 없음).
- `overrides` — 링크 발급 시점에 상품 화면에서 확인한 값으로 초안을 고쳐 쓰는 자리: `product_name` · `price_display` · `original_price`(원가, 예 `"26,500원"`) · `discount`("쿠폰 적용가" 같은 안내 문구) · `delivery` · `point_line`.
  `original_price` 가 판매가보다 클 때만 `discount_pct = round((원가-판매가)/원가*100)` 와 `original_price_krw`·`original_price_display` 가 `data/deals.json` 에 들어가고, 없거나 판매가 이하면 셋 다 비웁니다(할인율을 지어내지 않음).
- `excluded` — 노출에서 뺀 특가 기록(사유·원래 링크 보관용). `links` 에서 링크를 빼면 보드에서 자동 숨김됩니다(예: 타 판매자 최저가보다 비싼 링크 2건, 2026-12-31).

### 화면 구성

- 상단: **`살림줍줍 특가 보드`** · 최근 갱신 시각(KST) · 오픈채팅방 배너 자리(`openchat_url` 이 생기면 입장 버튼, 미정이면 숨김).
- 요일 탭: `오늘` · `월` · `화` · `수` · `목` · `금` · `토` · `일` (기본 `오늘` = 가장 최근 수집일, 요일 탭은 그 요일의 최근 날짜 기준).
  상품이 없는 요일은 `아직 수집된 특가가 없어요` + `매일 09·13·18·21시 자동 갱신`.
- 카드: 상태 배지(`쿠팡 파트너스`) · 게시 시각 · 상품명(전체 폭) · 가격 블록(위: 원가 진한 남색 `#1e293b` 25px bold → 아래: 할인가 빨간 `#e53935` 33px extra-bold + 바로 오른쪽에 **`-OO%`**(`-28%`·`-56%`… 32px extra-bold 빨강 `#e53935`, `tabular-nums`, 한 줄 고정) — 그 위에 **한 획 빨간 화살표 SVG(`.price-arrow-svg`)를 겹쳐 그림** — 원가 왼쪽 위에서 오른쪽 아래로 대각선 관통(취소선)한 뒤 오른쪽 끝에서 왼쪽 아래로 꺾어 **할인가 숫자(`.price-deal`)** 중앙~오른쪽 위에 화살촉이 꽂힘(`-OO%`는 화살표 기준에서 뺀다). 선 `#e53935` 3.2px 둥근 모서리, 좌표는 글자 폭을 재서 `drawPriceArrow()` 가 채움) · 한 줄 포인트 · 배송/쿠폰 태그 · 게시 시각(KST) · 버튼. 정가 = 판매가인 상품(할인율 0%)은 원가·화살표·할인율 없이 판매가만 표시. 다크 모드는 원가 `#e5e7eb` · 할인가·할인율·화살표 `#ff6b5a`.
- 지난 요일은 `지난 요일 · 가격 변동 가능` 칩 + 안내 문구.
- 하단 고정 공정위 고지: `이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.`
- 라이트/다크 자동(`prefers-color-scheme`), 모바일 우선(390px 기준), 700px 이상 2열 그리드.

### 초안 파일의 구조화 기록 (`<!-- deal-data:{...} -->`)

`fetch_hotdeals.py` 가 초안 파일(`drafts/*.md`)에도 이슈 본문과 같은 `<!-- deal-data:{...} -->` 주석을 남깁니다.
`build_site.py` 는 이 기록에서 `id`·`source_url`·`posted_display`·`sold_out` 등을 읽고, 기록이 없는 옛 초안은 마크다운을 직접 파싱합니다.
