# coupang-hotdeal-factory — 쿠팡 핫딜 감시 → 오픈채팅방 복붙 초안 자동 공장

쿠팡(`coupang.com`)에 **직접 접속하지 않고**(봇 차단 회피), 공개 핫딜 커뮤니티/RSS에 올라온 **쿠팡 특가 글만** 모아
**오픈채팅방에 바로 붙여넣을 초안**(가격·배송·한 줄 포인트 + 출처 URL + `[여기에 쿠팡 파트너스 링크 붙여넣기]` + 공정위 고지)을
만들어 두는 0원 파이프라인입니다.

- 두뇌: **Gemini 무료 API** (`gemini-3.5-flash-lite` → 실패 시 `gemini-3.5-flash` … 자동 전환)
- 손발: **GitHub Actions** — 매일 4회(09:00 · 13:00 · 18:00 · 21:00 KST) + `workflow_dispatch` 수동 실행
- 결과물: `drafts/YYYY-MM-DD-HH.md` · **GitHub Issue** `[쿠팡 핫딜] YYYY-MM-DD · N건`(그날 이슈에 누적 갱신) · Actions Summary
- **자동 게시·자동 발송은 없습니다.** 초안만 만들어 두고, 사람이 폰에서 파트너스 링크를 넣어 복붙합니다.

## 매 실행마다 하는 일

1. **수집** — 아래 공개 소스에서 목록을 읽고 `쿠팡 / 로켓 / 와우 / coupang`이 포함된 글만 남긴다(최근 24시간, 부족하면 48시간까지).
2. **상세 추출** — 각 글의 상세 페이지에서 상품명·가격·배송비·할인율·품절/종료 여부·게시 시각·원문 URL·(있으면) 쿠팡 상품 URL을 **있는 그대로** 뽑는다.
   - 할인율은 원문에 적힌 것만 쓴다. 계산·창작하지 않는다.
3. **중복 제거** — `state/seen.json`(본 글 id) + 상품명+가격 키(교차 출처 중복) + 쿠팡 상품 id.
4. **초안** — Gemini가 후보별로 `product_name` · `price_line` · `point_line`을 JSON으로 작성.
5. **조립·검증** — 스크립트가 출처 URL(확인용)·게시 시각·`[여기에 쿠팡 파트너스 링크 붙여넣기]`·공정위 문구를 붙이고,
   - 후보(원문)에 없는 숫자(가짜 할인율 등)가 있으면 탈락
   - `price_line`에 확인된 가격이 없으면 탈락
   - 근거 없는 과장 표현(`역대 최저`, `완판`, `품절 임박`, `100%`, `보장` …)이 있으면 탈락
   - URL·`파트너스`·`수수료` 문구가 생성문에 들어가면 탈락
6. **저장** — `drafts/YYYY-MM-DD-HH.md` 커밋 · GitHub Issue 생성/갱신 · `state/seen.json` 기록.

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
- 실제 Actions 수집: 핫딜모음 RSS 12건 · 개드립 1건 · 클리앙 0건 · 아카라이브 0건(403) → 후보 8건 → Gemini 초안 3건 생성 성공.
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
| `candidate_limit` | Gemini에 검토시킬 후보 수(8) |
| `enrich_limit` | 상세 페이지를 받아볼 최신 후보 수(기본 `candidate_limit × 2`) |
| `draft_count` | 한 실행의 최대 초안 수(3) |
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
  - `limit` 비우면 `config.json`의 `draft_count`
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
