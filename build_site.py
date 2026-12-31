#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""쿠팡 특가 요일별 보드 — 정적 사이트 빌더 (살림줍줍 특가 보드).

drafts/*.md (쿠팡 핫딜 공장이 매 실행마다 남기는 초안)을 읽어
  · data/deals.json — 보드가 fetch 해서 그리는 실제 수집 데이터
  · dist/           — Cloudflare Pages 로 그대로 올리는 정적 사이트 (web/ + data/)
를 만든다.

원칙
  · 없는 특가·가짜 할인율을 만들지 않는다. drafts 에 실제로 적힌 값만 그대로 옮긴다.
  · 상태(status)는 active | closed.
      - 수집 당시 품절/종료(sold_out=true, "품절/종료: 예")
      - 원문 제목·본문에 [종료] · [품절] · [마감] · 종료됨 · 품절됨 표시
      - 라이브 재확인(기본 켜짐): 원문/중계 페이지가 404·410 이거나 재고 OutOfStock 표시
      → closed 로 판정한다.
  · closed 특가는 data/deals.json 의 "deals"(보드 노출 목록)에서 빠지고 "closed" 에 기록만 남긴다.
  · 원가(original_price)·할인율(discount_pct): partners/links.json overrides 에서 확인된
    원가가 판매가보다 클 때만 계산한다 — round((원가-판매가)/원가*100). 없거나 판매가 이하면 표시 안 함.
  · 제휴 링크: partners/links.json 에 링크를 넣으면 그 특가의 partners_url 이 채워진다.
    partners_url 이 있는 active 특가만 보드에 노출한다(링크 없는 특가는 자동 숨김 — 남 좋은 일 방지).
  · 공개본(data/deals.json)에는 출처(원문 URL·커뮤니티명·상품 URL·초안 경로)를 넣지 않는다.
    원문 URL 은 내부 상태(state/status.json)·종료 확인용으로만 쓴다.
  · 정렬: 본 게임(≥2만 원) → 중간가 → 미끼, 같은 가격대는 높은 가격 순.

사용
  python3 build_site.py               # 파싱 + 라이브 재확인 + data/deals.json + dist/
  python3 build_site.py --no-recheck  # 라이브 재확인 끄기 (drafts + 상태 기록만으로 빌드)
  python3 build_site.py --help
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
KST = ZoneInfo("Asia/Seoul")

DRAFTS_DIR = ROOT / "drafts"
WEB_DIR = ROOT / "web"
DIST_DIR = ROOT / "dist"
DATA_FILE = ROOT / "data" / "deals.json"
STATE_FILE = ROOT / "state" / "status.json"
PARTNERS_FILE = ROOT / "partners" / "links.json"
BOARD_FILE = ROOT / "board.json"
CONFIG_FILE = ROOT / "config.json"

SCHEMA_VERSION = 1
WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]  # datetime.weekday(): 월=0 … 일=6

UA = ("Mozilla/5.0 (compatible; salim-jupjup-hotdeal-board/1.0; "
      "+https://github.com/viewpointlab/coupang-hotdeal-factory)")

DEFAULT_BOARD = {
    "title": "살림줍줍 특가 보드",
    "subtitle": "쿠팡 특가만 모아서 · 요일별로 한눈에",
    "notice": "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.",
    "refresh_note": "매일 09·13·18·21시 자동 갱신",
    "openchat_url": None,
}

# 공개 보드(data/deals.json)에 넣는 필드 — 출처 관련(source_url·source_label·product_url·draft·id)은 제외
PUBLIC_DEAL_FIELDS = (
    "product_name", "price_display", "price_krw", "price_bucket",
    "original_price_krw", "original_price_display", "discount_pct",
    "point_line", "delivery", "discount",
    "posted_at", "posted_display", "date", "weekday", "weekday_num",
    "status", "partners_url", "badge", "meta",
)
BUCKET_RANK = {"main": 0, "mid": 1, "bait": 2}

# --------------------------------------------------------------------------- #
# 종료·품절 판정 규칙
# --------------------------------------------------------------------------- #
# 대괄호 표시([종료]·[품절]·[마감]) · '~됨' · 판매 종료 · sold out/out of stock
CLOSED_PATTERNS = [
    ("종료·품절·마감 표시", re.compile(r"\[\s*(?:종료|품절|마감)\s*\]")),
    ("종료됨·품절됨 표시", re.compile(r"(?:종료|품절|마감)\s*됨")),
    ("판매 종료 표시", re.compile(r"판매\s*(?:종료|중단|마감)")),
    ("품절 표시", re.compile(r"\b(?:sold\s*-?\s*out|out\s+of\s+stock|discontinued)\b", re.I)),
]
OUT_OF_STOCK_VALUES = ("outofstock", "soldout", "discontinued")


def log(msg: str) -> None:
    print(msg, flush=True)


def parse_price_krw(s: str) -> int | None:
    """'2,880원' / '26.9만' 에서 숫자만 뽑는다 (표기된 것만 — 추측 금지)."""
    if not s:
        return None
    t = s.replace(",", "").replace(" ", "")
    m = re.search(r"(\d+(?:\.\d+)?)만", t)
    if m:
        return int(round(float(m.group(1)) * 10000))
    m = re.search(r"(\d{3,})", t)
    return int(m.group(1)) if m else None


def pct_discount(original_krw: int | None, sale_krw: int | None) -> int | None:
    """할인율(%) = round((원가 - 판매가) / 원가 * 100). 원가가 없거나 판매가보다
    크지 않으면 None — 할인율을 지어내지 않는다."""
    if not original_krw or not sale_krw:
        return None
    if original_krw <= sale_krw:
        return None
    return int((original_krw - sale_krw) / original_krw * 100 + 0.5)


def parse_posted_kst(s: str) -> datetime | None:
    """'2026-12-31 12:33 KST' / ISO 문자열 → KST datetime."""
    if not s:
        return None
    t = re.sub(r"\s*KST\s*$", "", s.strip())
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt).replace(tzinfo=KST)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST)
    except ValueError:
        return None


def match_closed_marker(text: str, cfg: dict) -> str | None:
    """글자에 종료·품절 표시가 있으면 그 근거를 돌려준다."""
    if not text:
        return None
    for label, rx in CLOSED_PATTERNS:
        m = rx.search(text)
        if m:
            return f"{label} '{m.group(0).strip()}'"
    low = text.lower()
    for kw in cfg.get("soldout_keywords", []):
        k = str(kw).strip().lower()
        if k and k in low:
            return f"종료·품절 키워드 '{kw}'"
    return None


# --------------------------------------------------------------------------- #
# 1) drafts/*.md 파싱
# --------------------------------------------------------------------------- #
DEAL_HEADING_RE = re.compile(r"^##\s+(\d+)\.\s+(.*)$")
DEAL_DATA_RE = re.compile(r"<!--\s*deal-data:(.*?)\s*-->", re.S)
BODY_RE = re.compile(r"````text\s*\n(.*?)\n````", re.S)
SOURCE_URL_RE = re.compile(r"^-\s*원문 글:\s*<([^>]+)>", re.M)
PRODUCT_URL_RE = re.compile(r"^-\s*쿠팡 상품 페이지[^:]*:\s*<([^>]+)>", re.M)
DRAFT_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(\d{2})$")


def _clean(v) -> str:
    return (str(v) if v is not None else "").strip()


def _dash_to_empty(v) -> str:
    v = _clean(v)
    return "" if v in ("-", "–", "—", "N/A", "n/a") else v


def parse_copy_body(body: str) -> tuple[str, str]:
    """복붙 본문에서 💰 가격 줄 · ✨ 포인트 줄을 꺼낸다."""
    price_line, point_line = "", ""
    for ln in (body or "").splitlines():
        s = ln.strip()
        if s.startswith("💰"):
            price_line = s.lstrip("💰").strip()
        elif s.startswith("✨"):
            point_line = s.lstrip("✨").strip()
    return price_line, point_line


def parse_draft_file(path: Path) -> list[dict]:
    """초안 파일 1개 → 특가 목록(원시 레코드). deal-data 가 있으면 그걸 우선한다."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    parts = re.split(r"(?m)^(?=##\s+\d+\.\s)", text)
    out: list[dict] = []
    for part in parts[1:]:
        lines = part.splitlines()
        m = DEAL_HEADING_RE.match(lines[0].strip())
        if not m:
            continue
        heading = m.group(2).strip()
        if " — " in heading:
            name_md, price_md = heading.rsplit(" — ", 1)
        else:
            name_md, price_md = heading, ""

        rec: dict = {}
        dm = DEAL_DATA_RE.search(part)
        if dm:
            try:
                parsed = json.loads(dm.group(1))
                if isinstance(parsed, dict):
                    rec = parsed
            except json.JSONDecodeError:
                rec = {}

        # 마크다운 메타 줄: "- 출처: … · 게시: … · 가격: … · 배송: … · 할인: … · 품절/종료: 아니오 · 추천 …"
        meta_line = next((ln[1:].strip() for ln in lines if ln.startswith("- 출처:")), "")
        mm: dict[str, str] = {}
        rest_meta: list[str] = []
        for seg in meta_line.split(" · "):
            seg = seg.strip()
            if not seg:
                continue
            if ":" in seg:
                k, v = seg.split(":", 1)
                k, v = k.strip(), v.strip()
                # "품절/종료: 아니오" 처럼 슬래시가 있는 키도 그대로 둔다.
                if k not in mm:
                    mm[k] = v
            else:
                rest_meta.append(seg)

        sm = SOURCE_URL_RE.search(part)
        pm = PRODUCT_URL_RE.search(part)
        bm = BODY_RE.search(part)
        body = bm.group(1).strip() if bm else ""
        price_from_body, point_from_body = parse_copy_body(body)

        ex_line = next((ln for ln in lines if ln.startswith("> 원문 발췌:")), "")
        excerpt = ex_line.split(":", 1)[1].strip() if ":" in ex_line else ""

        sold_out = bool(rec.get("sold_out")) or mm.get("품절/종료", "").strip() in ("예", "Y", "y", "yes", "true", "True")

        source_url = _clean(rec.get("source_url")) or (sm.group(1).strip() if sm else "")
        product_name = _clean(rec.get("product_name")) or name_md.strip()
        price_display = (_clean(rec.get("price_display")) or price_from_body
                         or price_md.strip())
        point_line = _clean(rec.get("point_line")) or point_from_body
        posted_display = _clean(rec.get("posted_display")) or mm.get("게시", "")
        source_label = _clean(rec.get("source_label")) or mm.get("출처", "")
        delivery = _dash_to_empty(rec.get("delivery")) or _dash_to_empty(mm.get("배송", ""))
        discount = _dash_to_empty(rec.get("discount")) or _dash_to_empty(mm.get("할인", ""))
        meta = _clean(rec.get("meta")) or " · ".join(rest_meta)

        deal_id = _clean(rec.get("id"))
        if not deal_id:
            seed = f"{source_url}|{product_name}|{price_display}"
            deal_id = "src:" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]

        out.append({
            "id": deal_id,
            "product_name": product_name,
            "price_display": price_display,
            "original_price": _clean(rec.get("original_price")),
            "price_line": _clean(rec.get("price_line")) or price_from_body,
            "point_line": point_line,
            "delivery": delivery,
            "discount": discount,
            "source_label": source_label,
            "source_url": source_url,
            "product_url": _clean(rec.get("product_url")) or (pm.group(1).strip() if pm else ""),
            "posted_display": posted_display,
            "sold_out": sold_out,
            "meta": meta,
            "excerpt": excerpt,
            "copy_text": body,
            "partners_url": _clean(rec.get("partners_url")),
            "draft": f"drafts/{path.name}",
        })
    return out


def draft_file_date(path: Path) -> str | None:
    m = DRAFT_NAME_RE.match(path.stem)
    return m.group(1) if m else None


# --------------------------------------------------------------------------- #
# 2) 정규화 — 날짜·요일·가격숫자·상태
# --------------------------------------------------------------------------- #
def normalise(raw: dict, cfg: dict) -> dict:
    posted = parse_posted_kst(raw.get("posted_display"))
    if posted is None:
        # 게시 시각이 비어 있으면 초안 파일 이름의 날짜(00:00)로라도 자리를 잡는다.
        d = re.search(r"(\d{4}-\d{2}-\d{2})", raw.get("draft", ""))
        if d:
            posted = datetime.strptime(d.group(1), "%Y-%m-%d").replace(tzinfo=KST)
        else:
            posted = datetime.now(KST)

    price_krw = parse_price_krw(raw.get("price_display", ""))
    todayish = posted.strftime("%Y-%m-%d")
    wd_num = posted.weekday()

    status = "active"
    closed_reason = None
    if raw.get("sold_out"):
        status, closed_reason = "closed", "수집 당시 품절/종료 표시(sold_out=true)"

    if status == "active":
        scan = " ".join([
            raw.get("product_name", ""),
            raw.get("excerpt", ""),
            raw.get("copy_text", ""),
        ])
        hit = match_closed_marker(scan, cfg)
        if hit:
            status, closed_reason = "closed", f"원문 표시 감지 — {hit}"

    bucket = _clean(raw.get("price_bucket"))
    if bucket not in BUCKET_RANK:
        mix = cfg.get("price_mix") or {}
        main_min = int(mix.get("main_min_krw", 20000))
        bait_max = int(mix.get("bait_max_krw", 10000))
        if price_krw is None:
            bucket = "mid"
        elif price_krw >= main_min:
            bucket = "main"
        elif price_krw <= bait_max:
            bucket = "bait"
        else:
            bucket = "mid"

    # 원가(할인 전 정가)는 검증된 값이 있을 때만 — 없거나 판매가 이하면 원가·번개·할인율을 내보내지 않는다.
    original_price_krw = parse_price_krw(raw.get("original_price", ""))
    discount_pct = pct_discount(original_price_krw, price_krw)
    if discount_pct is None:
        original_price_krw = None
    original_price_display = f"{original_price_krw:,}원" if original_price_krw else ""

    deal = {
        "id": raw["id"],
        "product_name": raw["product_name"],
        "price_display": raw.get("price_display", ""),
        "price_krw": price_krw,
        "original_price_krw": original_price_krw,
        "original_price_display": original_price_display,
        "discount_pct": discount_pct,
        "price_bucket": bucket,
        "point_line": raw.get("point_line", ""),
        "delivery": raw.get("delivery", ""),
        "discount": raw.get("discount", ""),
        "source_label": raw.get("source_label", ""),
        "source_url": raw.get("source_url", ""),
        "product_url": raw.get("product_url", ""),
        "posted_at": posted.isoformat(timespec="seconds"),
        "posted_display": raw.get("posted_display", "") or posted.strftime("%Y-%m-%d %H:%M KST"),
        "date": todayish,
        "weekday": WEEKDAYS[wd_num],
        "weekday_num": wd_num,
        "status": status,
        "closed_reason": closed_reason,
        "closed_at": None,
        "partners_url": None,
        "link_status": "source_only",
        "badge": "출처 확인",
        "meta": raw.get("meta", ""),
        "draft": raw.get("draft", ""),
    }
    return deal


def attach_partner_link(deal: dict, links: dict) -> None:
    """partners/links.json 의 링크를 붙인다 — 없으면 partners_url=null 유지."""
    url = ""
    if links:
        url = _clean(links.get(deal["id"])) or _clean(links.get(deal.get("source_url", "")))
        if not url and deal.get("product_url"):
            url = _clean(links.get(deal["product_url"]))
    if not url:
        url = _clean(deal.get("partners_url") or "")  # deal-data 에 직접 적힌 경우
    if url and not re.match(r"^https?://", url):
        url = ""  # 링크가 아닌 값은 무시 — 허위 링크 금지
    if url:
        deal["partners_url"] = url
        deal["link_status"] = "partners"
        deal["badge"] = "쿠팡 파트너스"
    else:
        deal["partners_url"] = None
        deal["link_status"] = "source_only"
        deal["badge"] = ""


def public_view(deal: dict) -> dict:
    """공개 보드용 — 출처(원문 URL·커뮤니티명·상품 URL·딜 id·초안 경로)를 뺀 사본."""
    return {k: deal.get(k) for k in PUBLIC_DEAL_FIELDS}


# --------------------------------------------------------------------------- #
# 3) 라이브 재확인 — 특가가 닫혔는지 원문/중계 페이지를 다시 본다
# --------------------------------------------------------------------------- #
def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _is_coupang(host: str) -> bool:
    return host == "coupang.com" or host.endswith(".coupang.com")


def fetch_html(url: str, timeout: int = 12) -> tuple[int, bytes]:
    """URL 한 번 가져오기. 쿠팡 직접 요청은 금지 가드로 막는다."""
    host = host_of(url)
    if not host or _is_coupang(host):
        raise RuntimeError(f"쿠팡 직접 요청 금지 가드: {host or '?'}")
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return int(getattr(r, "status", 200) or 200), r.read(800_000)
    except urllib.error.HTTPError as e:
        return int(e.code), b""


def _plain(html_fragment: str) -> str:
    s = re.sub(r"(?is)<(script|style|noscript|svg|template)[^>]*>.*?</\1>", " ", html_fragment or "")
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", unescape(s)).strip()


def detect_closed_html(html: str, cfg: dict) -> str | None:
    """받아온 HTML 에서 종료·품절 신호를 찾는다 (제목 · h1 · JSON-LD 상품명 · 재고 상태)."""
    for av in re.findall(r'"availability"\s*:\s*"([^"]+)"', html or ""):
        tail = av.rsplit("/", 1)[-1]
        if tail.lower().replace(" ", "") in OUT_OF_STOCK_VALUES:
            return f"재고 상태 '{tail}'"
    texts: list[str] = []
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.S | re.I)
    if m:
        texts.append(_plain(m.group(1)))
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html or "", re.S | re.I)
    if m:
        texts.append(_plain(m.group(1)))
    for m in re.finditer(r'"@type"\s*:\s*"Product".{0,600}?"name"\s*:\s*"((?:[^"\\]|\\.)*)"',
                         html or "", re.S):
        texts.append(m.group(1))
    for t in texts:
        hit = match_closed_marker(t, cfg)
        if hit:
            return f"제목 표시 — {hit}"
    return None


def recheck_live(deal: dict, cfg: dict, timeout: int = 12) -> tuple[str | None, str]:
    """특가가 아직 살아 있는지 다시 확인한다.
    반환: (status | None, 근거 메모) — None 이면 이번엔 판단할 수 없음(기존 상태 유지).
    """
    urls: list[str] = []
    if deal["id"].startswith("moeum:"):
        # 핫딜모음 중계 페이지(id)가 원문 커뮤니티(eomisae 등) 403 을 대신한다.
        urls.append("https://hotdealmoeum.com/deal/" + deal["id"].split(":", 1)[1])
    src = deal.get("source_url") or ""
    if src and src not in urls:
        urls.append(src)

    notes: list[str] = []
    for url in urls:
        host = host_of(url)
        if not host or _is_coupang(host):
            notes.append(f"{host or '?'} 건너뜀(쿠팡 직접 요청 금지)")
            continue
        try:
            code, raw = fetch_html(url, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            notes.append(f"{host} {type(e).__name__}")
            continue
        if code in (404, 410):
            return "closed", f"{host} HTTP {code} — 원문/중계 글이 내려갔어요"
        if code >= 400:
            notes.append(f"{host} HTTP {code}")
            continue
        html = raw.decode("utf-8", "ignore")
        reason = detect_closed_html(html, cfg)
        if reason:
            return "closed", f"{host}: {reason}"
        return "active", f"{host} HTTP {code} 정상"
    return None, "재확인 불가(" + " / ".join(notes) + ")"


# --------------------------------------------------------------------------- #
# 4) 상태 기록 state/status.json — 라이브 재확인 결과를 다음 빌드에도 유지
# --------------------------------------------------------------------------- #
def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("deals"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"updated_at": None, "deals": {}}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def apply_state(deal: dict, state: dict) -> None:
    """이전에 closed 로 기록된 특가는 그대로 닫힌 상태로 유지(삭제 규칙 고정)."""
    rec = (state.get("deals") or {}).get(deal["id"])
    if isinstance(rec, dict) and rec.get("status") == "closed":
        deal["status"] = "closed"
        deal["closed_reason"] = rec.get("reason") or "이전 확인에서 종료·품절 판정"
        deal["closed_at"] = rec.get("checked_at")


# --------------------------------------------------------------------------- #
# 5) 빌드
# --------------------------------------------------------------------------- #
def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def build(args) -> int:
    cfg = load_json(CONFIG_FILE, {})
    board = {**DEFAULT_BOARD, **(load_json(BOARD_FILE, {}) or {})}
    partners_doc = load_json(PARTNERS_FILE, {}) or {}
    links = partners_doc.get("links", {}) if isinstance(partners_doc, dict) else {}
    if not isinstance(links, dict):
        links = {}

    draft_files = sorted(DRAFTS_DIR.glob("*.md"))
    if not draft_files:
        log("drafts/*.md 가 없습니다 — 보드를 만들 데이터가 없어요.")
        return 1

    raw_by_id: dict[str, dict] = {}
    for f in draft_files:
        items = parse_draft_file(f)
        if not args.quiet:
            log(f"[draft] drafts/{f.name} → {len(items)}건")
        for it in items:
            raw_by_id[it["id"]] = it  # 시간순 정렬이므로 나중 파일이 이긴다

    deals = [normalise(r, cfg) for r in raw_by_id.values()]
    # partners/links.json 의 overrides — 링크 발급 시점에 확인한 실제 상품명·현재 판매가로 초안 값을 고친다
    overrides = partners_doc.get("overrides", {}) if isinstance(partners_doc, dict) else {}
    if isinstance(overrides, dict):
        n_ov = 0
        for did, ov in overrides.items():
            if did in raw_by_id and isinstance(ov, dict):
                for key in ("product_name", "price_display", "original_price", "discount", "delivery", "point_line"):
                    val = _clean(ov.get(key))
                    if val:
                        raw_by_id[did][key] = val
                        n_ov += 1
                if _clean(ov.get("price_display")):
                    raw_by_id[did].pop("price_bucket", None)  # 가격이 바뀌었으면 가격대로 다시 분류
                if _clean(ov.get("delivery")):
                    raw_by_id[did].pop("delivery_tag", None)
        if n_ov and not args.quiet:
            log(f"[overrides] {n_ov}개 값 반영 (partners/links.json)")
        deals = [normalise(r, cfg) for r in raw_by_id.values()]
    for d in deals:
        attach_partner_link(d, links)

    state = load_state(STATE_FILE)
    for d in deals:
        apply_state(d, state)

    # --- 라이브 재확인 ---
    now_iso = datetime.now(KST).isoformat(timespec="seconds")
    if args.no_recheck:
        if not args.quiet:
            log("[recheck] 건너뜀 (--no-recheck)")
    else:
        pend = [d for d in deals if d["status"] == "active"]
        if pend:
            with ThreadPoolExecutor(max_workers=min(4, len(pend))) as ex:
                results = list(ex.map(lambda d: recheck_live(d, cfg, timeout=args.timeout), pend))
            for d, (st, note) in zip(pend, results):
                (state["deals"]).setdefault(d["id"], {})
                rec = state["deals"][d["id"]]
                if st == "closed":
                    d["status"] = "closed"
                    d["closed_reason"] = note
                    d["closed_at"] = now_iso
                    rec.update({"status": "closed", "reason": note, "checked_at": now_iso})
                    log(f"[closed] {d['id']} — {d['product_name']} :: {note}")
                elif st == "active":
                    rec.update({"status": "active", "reason": note, "checked_at": now_iso})
                    if not args.quiet:
                        log(f"[recheck] {d['id']} active — {note}")
                else:
                    rec.setdefault("status", "active")
                    rec["last_note"] = note
                    rec["last_tried_at"] = now_iso
                    if not args.quiet:
                        log(f"[recheck] {d['id']} 판단 보류 — {note}")
            ids = {d["id"] for d in deals}
            state["deals"] = {k: v for k, v in state["deals"].items() if k in ids}
            state["updated_at"] = now_iso
            save_state(STATE_FILE, state)

    active_all = [d for d in deals if d["status"] == "active"]
    # 제휴 링크가 붙은 active 특가만 공개한다 — 링크 없는 특가는 자동 숨김
    active = sorted([d for d in active_all if d.get("partners_url")],
                    key=lambda d: (BUCKET_RANK.get(d.get("price_bucket"), 1),
                                   -(d.get("price_krw") or 0),
                                   d["posted_at"], d["id"]))
    hidden = sorted([d for d in active_all if not d.get("partners_url")],
                    key=lambda d: d["posted_at"], reverse=True)
    closed = sorted([d for d in deals if d["status"] == "closed"],
                    key=lambda d: (d["posted_at"], d["id"]), reverse=True)

    draft_dates = [x for x in (draft_file_date(f) for f in draft_files) if x]
    all_dates = draft_dates + [d["date"] for d in deals]
    today = max(all_dates) if all_dates else datetime.now(KST).strftime("%Y-%m-%d")
    today_dt = datetime.strptime(today, "%Y-%m-%d").replace(tzinfo=KST)

    days = []
    by_date: dict[str, int] = {}
    for d in active:
        by_date[d["date"]] = by_date.get(d["date"], 0) + 1
    for date_str in sorted(by_date, reverse=True):
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        days.append({
            "date": date_str,
            "weekday": WEEKDAYS[dt.weekday()],
            "weekday_num": dt.weekday(),
            "count": by_date[date_str],
        })

    payload = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_iso,
        "timezone": "Asia/Seoul",
        "board": {
            "title": board["title"],
            "subtitle": board["subtitle"],
            "notice": board["notice"],
            "refresh_note": board["refresh_note"],
            "openchat_url": board.get("openchat_url") or None,
        },
        "today": today,
        "today_weekday": WEEKDAYS[today_dt.weekday()],
        "counts": {
            "total": len(deals),
            "active": len(active),
            "hidden": len(hidden),
            "closed": len(closed),
        },
        "days": days,
        "deals": [public_view(d) for d in active],
        "closed": [{"product_name": d["product_name"], "date": d["date"],
                    "closed_at": d.get("closed_at")} for d in closed],
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(text, encoding="utf-8")

    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    if not WEB_DIR.is_dir():
        log(f"web/ 소스가 없습니다: {WEB_DIR}")
        return 1
    shutil.copytree(WEB_DIR, DIST_DIR)
    (DIST_DIR / "data").mkdir(parents=True, exist_ok=True)
    (DIST_DIR / "data" / "deals.json").write_text(text, encoding="utf-8")

    log(f"[write] data/deals.json — 공개 {len(active)} · 숨김(링크 없음) {len(hidden)} · closed {len(closed)} · today {today}({WEEKDAYS[today_dt.weekday()]})")
    log(f"[write] dist/ — index.html · styles.css · app.js · favicon.svg · data/deals.json")
    for d in active:
        pct = f"  ({d['discount_pct']}% 할인 ← 원가 {d['original_price_display']})" if d.get("discount_pct") else ""
        log(f"  · [{d.get('price_bucket')}] {d['product_name']}  {d['price_display']}{pct}  {d['partners_url']}")
    for d in hidden:
        log(f"  (숨김) {d['product_name']}  {d['price_display']} — 제휴 링크 없음")
    for d in closed:
        log(f"  x {d['product_name']}  — {d['closed_reason']}")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="build_site.py",
        description="drafts/*.md → data/deals.json → dist/ (살림줍줍 특가 보드)",
    )
    ap.add_argument("--no-recheck", action="store_true",
                    help="라이브 재확인(원문/중계 페이지 404·품절 확인)을 끄고 빌드한다")
    ap.add_argument("--timeout", type=int, default=12, help="재확인 요청 타임아웃 초 (기본 12)")
    ap.add_argument("--quiet", action="store_true", help="성공 로그 줄이기")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    return build(args)


if __name__ == "__main__":
    raise SystemExit(main())
