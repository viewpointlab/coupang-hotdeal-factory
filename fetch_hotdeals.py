#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""쿠팡 핫딜 감시 → 오픈채팅방 복붙 초안 자동 공장.

목적
  쿠팡(coupang.com)에 **직접 접속하지 않고**(봇 차단 회피) 공개 핫딜 커뮤니티/RSS에
  올라온 '쿠팡 특가' 글만 모아, Gemini 무료 API로 오픈채팅방에 바로 붙여넣을 초안을 만든다.
  → drafts/YYYY-MM-DD-HH.md 저장 + GitHub Issue 알림. 자동 발송은 없다.

흐름
  1) 수집  : 아카라이브 핫딜 · 개드립 핫딜 · 핫딜모음 RSS · 클리앙 알뜰구매(검색)
  2) 선별  : '쿠팡/로켓/와우/coupang' 포함 글 · 최근 24시간 · 중복(state/seen.json) 제외
             상세 페이지에서 가격·배송비·할인율·품절 여부·상품 URL을 '있는 그대로' 추출
             가격대 믹스(price_num·price_bucket): 한 회차 10건을 균형 있게 — 2만 원 이상(본 게임) 6건 우선
             · 1만~2만 원(중간가) 2건 · 1만 원 이하(미끼) 2건(절대 상한 3건) · 부족분은 있는 만큼만
  3) 초안  : Gemini(gemini-3.5-flash-lite → 자동 폴백)가 가격대 믹스에 맞는 후보만 골라 상품명·가격/혜택 줄·한 줄 포인트 작성
  4) 조립  : 스크립트가 출처 URL(확인용)·[여기에 쿠팡 파트너스 링크 붙여넣기]·공정위 고지 문구를 붙인다
  5) 검증  : 출처에 없는 숫자(가짜 할인율 등)·과장 표현·URL/제휴 문구를 거른다
  6) 저장  : drafts/YYYY-MM-DD-HH.md · GitHub Issue '[쿠팡 핫딜] YYYY-MM-DD · N건'(당일 이슈에 누적) · state/seen.json

금지 규칙: coupang.com (link/ads-partners 포함) 으로는 어떤 요청도 보내지 않는다. (http_get에서 차단)

의존성: 파이썬 표준 라이브러리만 사용 (pip install 없음).
환경변수: GEMINI_API_KEY(필수) · GITHUB_TOKEN/GH_TOKEN · GITHUB_REPOSITORY · GITHUB_STEP_SUMMARY
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
KST = ZoneInfo("Asia/Seoul")
UA = "Mozilla/5.0 (compatible; coupang-hotdeal-factory/1.0; +https://github.com/viewpointlab/coupang-hotdeal-factory)"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

FTC_NOTICE = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
PARTNER_SLOT = "[여기에 쿠팡 파트너스 링크 붙여넣기]"

DRAFT_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "drafts": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "candidate_id": {"type": "STRING"},
                    "product_name": {"type": "STRING"},
                    "price_line": {"type": "STRING"},
                    "point_line": {"type": "STRING"},
                },
                "required": ["candidate_id", "product_name", "price_line", "point_line"],
            },
        },
        "skipped": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "candidate_id": {"type": "STRING"},
                    "reason": {"type": "STRING"},
                },
                "required": ["candidate_id", "reason"],
            },
        },
    },
    "required": ["drafts", "skipped"],
}

SOURCE_PRIORITY = {"arca": 0, "dogdrip": 1, "clien": 2, "hotdealmoeum": 3}


def log(msg: str) -> None:
    print(f"[coupang-hotdeal-factory] {msg}", flush=True)


# --------------------------------------------------------------------------- #
# HTTP helpers — 쿠팡 직접 요청 금지 가드 포함
# --------------------------------------------------------------------------- #
def _host_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def assert_not_coupang(url: str) -> None:
    host = _host_of(url)
    if host == "coupang.com" or host.endswith(".coupang.com"):
        raise RuntimeError(f"쿠팡 직접 요청 금지 가드에 막힘: {host}")


def http_get(url: str, timeout: int = 20, headers: dict | None = None) -> bytes:
    assert_not_coupang(url)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ko-KR,ko;q=0.9",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def decode_html(raw: bytes) -> str:
    m = re.search(rb'charset=["\']?([\w-]+)', raw[:5000], re.I)
    enc = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    try:
        return raw.decode(enc, "ignore")
    except Exception:  # noqa: BLE001
        return raw.decode("utf-8", "ignore")


def clean_text(html: str) -> str:
    if not html:
        return ""
    s = re.sub(r"(?is)<(script|style|noscript|svg|template)[^>]*>.*?</\1>", " ", html)
    s = re.sub(r"(?s)<!--.*?-->", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = unescape(s).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def first(pattern: str, s: str, flags: int = re.S) -> str:
    m = re.search(pattern, s, flags)
    return m.group(1) if m else ""


def parse_price_krw(s: str) -> int | None:
    """'2,880원' / '176,000 원' / '26.9만' / '10.3만' 형태에서 숫자만 뽑는다 (추측 금지: 표기된 것만)."""
    if not s:
        return None
    t = s.replace(",", "").replace(" ", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*만", t)
    if m:
        return int(round(float(m.group(1)) * 10000))
    m = re.search(r"(\d{3,})\s*원", t) or re.search(r"(\d{3,})", t)
    if m:
        return int(m.group(1))
    return None


def fmt_krw(n: int | None, original: str = "") -> str:
    if original:
        return original.strip()
    if n is None:
        return ""
    return f"{n:,}원"


# --------------------------------------------------------------------------- #
# 가격대 믹스 — 자동화는 한 회차 10건을 가격대별로 균형 있게(본 게임 6 · 중간가 2 · 미끼 2)
#   최종 게시 5건(미끼 1 + 2만 원 이상 4)은 사람(클레어·오빠)이 이 10건 중에서 추린다.
# --------------------------------------------------------------------------- #
DEFAULT_PRICE_MIX = {
    "enabled": True,
    "main_min_krw": 20000,   # 본 게임: 이 가격 이상
    "bait_max_krw": 10000,   # 미끼 특가: 이 가격 이하
    "main_target": 6,        # 본 게임(2만 원 이상) 목표 건수
    "mid_target": 2,         # 중간가(1만~2만 원) 목표 건수
    "bait_target": 2,        # 미끼(1만 원 이하) 목표 건수
    "bait_hard_max": 3,      # 다른 구간이 비었을 때 빈자리를 메워도 되는 미끼 절대 상한
}
BUCKET_ORDER = {"main": 0, "mid": 1, "bait": 2, "unknown": 3}
BUCKET_LABEL_KO = {"main": "본 게임 · 2만 원 이상", "mid": "중간가 · 1만~2만 원",
                   "bait": "미끼 · 1만 원 이하", "unknown": "가격 미상"}


def price_mix_cfg(cfg: dict) -> dict:
    mix = dict(DEFAULT_PRICE_MIX)
    mix.update(cfg.get("price_mix") or {})
    return mix


def extract_price_num(c: dict) -> int | None:
    """후보에서 파싱 가능한 가격(원)을 꺼낸다. price_krw·price_num 우선, 없으면 표시 가격/제목에서 파싱."""
    for key in ("price_krw", "price_num"):
        v = c.get(key)
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and v > 0:
            return int(v)
        if isinstance(v, str) and v.strip().isdigit():
            return int(v.strip())
    for key in ("price_display", "title", "product_name"):
        p = parse_price_krw(str(c.get(key) or ""))
        if p:
            return p
    return None


def price_bucket(price: int | None, mix: dict) -> str:
    """main(2만 원 이상) / mid(1만~2만 원) / bait(1만 원 이하) / unknown."""
    if not price or price <= 0:
        return "unknown"
    if price >= int(mix.get("main_min_krw", 20000)):
        return "main"
    if price <= int(mix.get("bait_max_krw", 10000)):
        return "bait"
    return "mid"


def _mix_limits(mix: dict, draft_count: int) -> tuple[int, int, int, int]:
    """(본 게임 목표, 중간가 목표, 미끼 목표, 미끼 절대 상한) — 회차 초안 수에 맞춰 비율을 조정한다."""
    main_t = max(0, int(mix.get("main_target", 6)))
    mid_t = max(0, int(mix.get("mid_target", 2)))
    bait_t = max(0, int(mix.get("bait_target", 2)))
    bait_hard = max(bait_t, int(mix.get("bait_hard_max", 3)))
    base = main_t + mid_t + bait_t
    if draft_count <= 0 or base <= 0:
        return 0, 0, 0, 0
    if draft_count != base:
        # 10건(6·2·2) 기준 비율을 유지한 채 회차 초안 수에 맞춘다
        scale = draft_count / base
        bait_t = int(round(bait_t * scale))
        mid_t = int(round(mid_t * scale))
        main_t = max(0, draft_count - bait_t - mid_t)
        bait_hard = max(bait_t, int(round(bait_hard * scale)))
        if draft_count <= 4:
            bait_t = min(bait_t, 1)
            main_t = max(0, draft_count - bait_t - mid_t)
            bait_hard = max(bait_t, min(bait_hard, 1))
    return main_t, mid_t, bait_t, max(bait_t, bait_hard)


def bucket_counts(drafts: list[dict], by_id: dict[str, dict]) -> dict[str, int]:
    """초안 목록의 가격대별 건수(main/mid/bait/unknown)."""
    out = {"main": 0, "mid": 0, "bait": 0, "unknown": 0}
    for d in drafts:
        c = by_id.get(d.get("candidate_id")) or {}
        b = c.get("price_bucket") or "unknown"
        out[b] = out.get(b, 0) + 1
    return out


def pick_mixed_candidates(deduped: list[dict], candidate_limit: int, draft_count: int, mix: dict,
                          have: dict[str, int] | None = None) -> list[dict]:
    """가격대 믹스에 맞춰 Gemini 에 보낼 후보 목록(최대 candidate_limit건)을 고른다.

    순서: 본 게임(≥2만 원, main_target건) → 중간가(1만~2만 원, mid_target건) → 미끼(≤1만 원, bait_target건)
          → 빈자리 채움(본 게임 예비 → 중간가 예비 → 미끼는 절대 상한까지만)
          → 예비(검증 탈락·건너뜀 대비: 본 게임 → 중간가, 미끼는 상한 초과 금지)
    have: 이미 초안으로 뽑힌 가격대별 건수 — 24h→48h 재시도에서도 남은 몫만큼만 고른다.
    """
    if not mix.get("enabled", True):
        return deduped[:candidate_limit]
    main_t, mid_t, bait_t, bait_hard = _mix_limits(mix, draft_count)
    have = have or {}
    main_left = max(0, main_t - have.get("main", 0))
    mid_left = max(0, mid_t - have.get("mid", 0))
    bait_left = max(0, bait_t - have.get("bait", 0))
    bait_hard_left = max(0, bait_hard - have.get("bait", 0))
    total_left = max(0, draft_count - sum(have.values()))
    if total_left <= 0:
        return []

    buckets: dict[str, list[dict]] = {"main": [], "mid": [], "bait": [], "unknown": []}
    for c in deduped:
        buckets.setdefault(c.get("price_bucket", "unknown"), []).append(c)

    picked: list[dict] = []
    picked_ids: set[str] = set()
    bait_picked = 0

    def take(lst: list[dict], n: int) -> int:
        got = 0
        for c in lst:
            if got >= n or len(picked) >= candidate_limit:
                break
            if c["id"] in picked_ids:
                continue
            picked.append(c)
            picked_ids.add(c["id"])
            got += 1
        return got

    def take_bait(n: int) -> None:
        nonlocal bait_picked
        room = min(n, bait_hard_left - bait_picked)
        if room > 0:
            bait_picked += take(buckets["bait"], room)

    take(buckets["main"], min(main_left, total_left))                 # 1) 2만 원 이상 우선
    take(buckets["mid"], min(mid_left, total_left - len(picked)))     # 2) 1만~2만 원
    take_bait(min(bait_left, total_left - len(picked)))               # 3) 1만 원 이하 목표만큼
    take(buckets["main"], total_left - len(picked))                   # 4) 빈자리: 본 게임 예비
    take(buckets["mid"], total_left - len(picked))                    #    → 중간가 예비
    take_bait(total_left - len(picked))                               #    → 미끼(절대 상한 안에서)
    take(buckets["main"], candidate_limit - len(picked))              # 5) 검증 대비 예비 후보
    take(buckets["mid"], candidate_limit - len(picked))
    take(buckets["unknown"], candidate_limit - len(picked))
    return picked[:candidate_limit]


def select_mixed_drafts(ok: list[dict], by_id: dict[str, dict], draft_count: int, mix: dict,
                        have: dict[str, int] | None = None) -> list[dict]:
    """검증을 통과한 초안 중 가격대 믹스 규칙으로 이번 회차에 쓸 것만 고른다.

    - 본 게임(≥2만 원) main_target(6)건 → 중간가(1만~2만 원) mid_target(2)건 → 미끼(≤1만 원) bait_target(2)건
    - 모자라면 빈자리를 본 게임 예비 → 중간가 예비 → 미끼(절대 상한 bait_hard_max 안에서) 순으로 채운다
    - 어떤 구간이든 후보가 없으면 억지로 만들지 않는다
    - 정렬: 2만 원 이상 먼저 → 중간가 → 미끼, 같은 구간은 후보 순서
    """
    have = have or {}
    total_left = max(0, draft_count - sum(have.values()))
    if total_left <= 0:
        return []
    order = {cid: i for i, cid in enumerate(by_id)}
    if not mix.get("enabled", True):
        return sorted(ok[:total_left], key=lambda d: order.get(d["candidate_id"], 999))

    main_t, mid_t, bait_t, bait_hard = _mix_limits(mix, draft_count)
    main_left = max(0, main_t - have.get("main", 0))
    mid_left = max(0, mid_t - have.get("mid", 0))
    bait_left = max(0, bait_t - have.get("bait", 0))
    bait_hard_left = max(0, bait_hard - have.get("bait", 0))

    groups: dict[str, list[dict]] = {"main": [], "mid": [], "bait": [], "unknown": []}
    for d in ok:
        c = by_id.get(d.get("candidate_id")) or {}
        groups.setdefault(c.get("price_bucket", "unknown"), []).append(d)

    chosen: list[dict] = []
    chosen_ids: set[str] = set()

    def take(lst: list[dict], n: int) -> None:
        got = 0
        for d in lst:
            if got >= n or len(chosen) >= total_left:
                break
            if d["candidate_id"] in chosen_ids:
                continue
            chosen.append(d)
            chosen_ids.add(d["candidate_id"])
            got += 1

    take(groups["main"], main_left)                                   # 1) 본 게임 우선 6건
    take(groups["mid"], min(mid_left, total_left - len(chosen)))      # 2) 중간가 2건
    take(groups["bait"], min(bait_left, total_left - len(chosen), bait_hard_left))  # 3) 미끼 목표 2건
    take(groups["main"], total_left - len(chosen))                    # 4) 빈자리: 본 게임 예비
    take(groups["mid"], total_left - len(chosen))                     #    → 중간가 예비
    bait_used = sum(1 for d in chosen
                    if (by_id.get(d["candidate_id"]) or {}).get("price_bucket") == "bait")
    take(groups["bait"], min(bait_hard_left - bait_used, total_left - len(chosen)))  # → 미끼(절대 상한)
    take(groups["unknown"], total_left - len(chosen))

    chosen.sort(key=lambda d: (
        BUCKET_ORDER.get((by_id.get(d["candidate_id"]) or {}).get("price_bucket", "unknown"), 3),
        order.get(d["candidate_id"], 999),
    ))
    return chosen


DISC_RE = re.compile(r"(\d{1,2}(?:\.\d+)?\s*%\s*(?:할인|OFF|off|Off|↓|세일))")


def find_discount(*texts: str) -> str:
    for t in texts:
        if not t:
            continue
        m = DISC_RE.search(t)
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()
    return ""


DELIVERY_RE = re.compile(r"배송비\s*([\d,]+\s*원)|\((무료)\)|무료배송")


def find_delivery(*texts: str) -> str:
    for t in texts:
        if not t:
            continue
        if "무료배송" in t or "(무료)" in t:
            return "무료배송"
        m = re.search(r"배송비\s*([\d,]+\s*원)", t)
        if m:
            return f"배송비 {m.group(1).replace(' ', '')}"
    return ""


def parse_iso_dt(s: str) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:  # noqa: BLE001
        return None


def parse_relative_kst(text: str, now: datetime) -> datetime | None:
    """'20 시간 전' / '2 일 전' / '30분전' 같은 상대 시각 → 대략 시각 (초 단위는 근사)."""
    t = (text or "").strip()
    if not t:
        return None
    if "방금" in t:
        return now
    m = re.search(r"(\d+)\s*(초|분|시간|일)\s*전", t)
    if not m:
        return None
    n = int(m.group(1))
    unit = m.group(2)
    delta = {"초": timedelta(seconds=n), "분": timedelta(minutes=n),
             "시간": timedelta(hours=n), "일": timedelta(days=n)}[unit]
    return now - delta


def kst_display(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")


def kw_match(cfg: dict, *texts: str) -> bool:
    blob = " ".join(t or "" for t in texts).lower()
    return any(k.lower() in blob for k in cfg.get("keyword_include", []))


def in_window(dt: datetime | None, now: datetime, window_hours: int) -> bool:
    if dt is None:
        return False
    return (now - timedelta(hours=window_hours)) <= dt.astimezone(KST) <= (now + timedelta(hours=2))


def is_soldout(cfg: dict, *texts: str) -> bool:
    blob = " ".join(t or "" for t in texts).lower()
    return any(k.lower() in blob for k in cfg.get("soldout_keywords", []))


# --------------------------------------------------------------------------- #
# 1) 소스별 수집 (목록)
# --------------------------------------------------------------------------- #
def collect_arca(cfg: dict, now: datetime, window_hours: int) -> list[dict]:
    scfg = cfg["sources"]["arca"]
    out: dict[str, dict] = {}
    for p in range(1, int(scfg.get("pages", 1)) + 1):
        url = scfg["list_url"] + ("" if p == 1 else f"?p={p}")
        try:
            html = decode_html(http_get(url, timeout=25))
        except Exception as e:  # noqa: BLE001
            log(f"아카라이브 목록 실패(p={p}): {type(e).__name__} {e}")
            continue
        rows = re.split(r'<div class="vrow hybrid">', html)[1:]
        for r in rows:
            r = r.split('<a class="title preview-image"')[0]
            m_id = re.search(r'href="/b/hotdeal/(\d+)\?p=', r)
            if not m_id:
                continue
            doc_id = m_id.group(1)
            cid = f"arca:{doc_id}"
            if cid in out:
                continue
            store = clean_text(first(r'class="deal-store"[^>]*>(.*?)</span>', r))
            title_html = first(r'<a class="title hybrid-title"[^>]*>(.*?)</a>', r)
            title_html = re.sub(r'(?s)<span class="info">.*?</span>', " ", title_html)
            title = clean_text(title_html)
            price = clean_text(first(r'class="deal-price"[^>]*>(.*?)</span>', r))
            delivery = clean_text(first(r'class="deal-delivery"[^>]*>(.*?)</span>', r))
            dt = parse_iso_dt(first(r'<time datetime="([^"]+)"', r))
            if dt is None:
                continue
            if not kw_match(cfg, store, title):
                continue
            if not in_window(dt, now, window_hours):
                continue
            rate = first(r'<span class="vcol col-rate">(\d+)</span>', r)
            view = first(r'<span class="vcol col-view">(\d+)</span>', r)
            out[cid] = {
                "id": cid,
                "source_group": "arca",
                "source": scfg.get("name", "아카라이브 핫딜"),
                "source_label": scfg.get("name", "아카라이브 핫딜"),
                "community": "",
                "title": title,
                "product_name": "",
                "price_display": price,
                "price_krw": parse_price_krw(price),
                "delivery": "무료배송" if delivery == "무료" else (delivery or ""),
                "discount": find_discount(title),
                "sold_out": False,
                "source_url": f"https://arca.live/b/hotdeal/{doc_id}",
                "product_url": "",
                "posted_at": dt.astimezone(KST).isoformat(timespec="seconds"),
                "posted_display": kst_display(dt),
                "excerpt": "",
                "meta": " · ".join(x for x in [f"추천 {rate}" if rate else "", f"조회 {view}" if view else ""] if x),
                "store": store,
            }
    return list(out.values())


def collect_dogdrip(cfg: dict, now: datetime, window_hours: int) -> list[dict]:
    scfg = cfg["sources"]["dogdrip"]
    try:
        html = decode_html(http_get(scfg["list_url"], timeout=25))
    except Exception as e:  # noqa: BLE001
        log(f"개드립 목록 실패: {type(e).__name__} {e}")
        return []
    out: dict[str, dict] = {}
    blocks = re.findall(r'<li class="ed flex flex-left flex-middle webzine">(.*?)</li>', html, re.S)
    for b in blocks:
        m = re.search(
            r'<a href="https://www\.dogdrip\.net/(\d+)" class="ed title-link" data-document-srl="\d+">(.*?)</a>',
            b, re.S,
        )
        if not m:
            continue
        doc_id, title = m.group(1), clean_text(m.group(2))
        cid = f"dogdrip:{doc_id}"
        if cid in out or not title:
            continue
        if not kw_match(cfg, title):
            continue
        rel = first(r'fa-clock"></i>\s*([^<]+?)\s*</span>', b)
        thumb_ts = first(r'data-list-thumbnail-original="[^"]*[?&]t=(\d+)', b)
        dt = None
        if thumb_ts:
            try:
                dt = datetime.fromtimestamp(int(thumb_ts), KST)
            except Exception:  # noqa: BLE001
                dt = None
        if dt is None:
            dt = parse_relative_kst(rel, now)
        if dt is None or not in_window(dt, now, window_hours):
            continue
        cat = clean_text(first(r'<span class="ed text-xxsmall margin-right-xxsmall text-muted"[^>]*>(.*?)</span>', b))
        out[cid] = {
            "id": cid,
            "source_group": "dogdrip",
            "source": scfg.get("name", "개드립 핫딜"),
            "source_label": scfg.get("name", "개드립 핫딜"),
            "community": "",
            "title": title,
            "product_name": "",
            "price_display": "",
            "price_krw": parse_price_krw(title),
            "delivery": find_delivery(title),
            "discount": find_discount(title),
            "sold_out": False,
            "source_url": f"https://www.dogdrip.net/{doc_id}",
            "product_url": "",
            "posted_at": dt.astimezone(KST).isoformat(timespec="seconds"),
            "posted_display": kst_display(dt),
            "excerpt": "",
            "meta": cat,
            "store": "",
            "posted_approx": not bool(thumb_ts),
        }
    return list(out.values())


def collect_clien(cfg: dict, now: datetime, window_hours: int) -> list[dict]:
    scfg = cfg["sources"]["clien"]
    out: dict[str, dict] = {}
    for q in scfg.get("queries", ["쿠팡"]):
        url = scfg["search_url"] + "?" + urllib.parse.urlencode(
            {"q": q, "sort": "recency", "boardCd": "jirum"}
        )
        try:
            html = decode_html(http_get(url, timeout=25))
        except Exception as e:  # noqa: BLE001
            log(f"클리앙 검색 '{q}' 실패: {type(e).__name__} {e}")
            continue
        blocks = re.split(r'<div class="list_item symph_row jirum', html)[1:]
        for b in blocks:
            cls_tail = b[: b.find('"')] if '"' in b[:80] else ""
            sold_cls = "sold_out" in cls_tail
            m = re.search(
                r'<a href="(/service/board/jirum/(\d+)[^"]*)"[^>]*class="subject_fixed"[^>]*title="([^"]*)"',
                b, re.S,
            )
            if not m:
                continue
            doc_id = m.group(2)
            title = unescape(m.group(3)).strip()
            cid = f"clien:{doc_id}"
            if cid in out:
                continue
            preview = clean_text(first(r'<div class="preview">\s*<span>(.*?)</span>', b))
            # 클리앙 검색 결과의 preview는 댓글 발췌일 수 있어 제목만으로 거른다.
            if not kw_match(cfg, title):
                continue
            ts = first(r'class="timestamp">([^<]+)<', b)
            dt = None
            try:
                dt = datetime.strptime(ts.strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
            except Exception:  # noqa: BLE001
                dt = None
            if dt is None or not in_window(dt, now, window_hours):
                continue
            price_txt = first(r'([\d,]+(?:\.\d+)?\s*(?:원|만))', title)
            out[cid] = {
                "id": cid,
                "source_group": "clien",
                "source": scfg.get("name", "클리앙 알뜰구매"),
                "source_label": scfg.get("name", "클리앙 알뜰구매"),
                "community": "",
                "title": title,
                "product_name": "",
                "price_display": price_txt.strip(),
                "price_krw": parse_price_krw(price_txt),
                "delivery": find_delivery(title),
                "discount": find_discount(title, preview),
                "sold_out": sold_cls,
                "source_url": f"https://www.clien.net/service/board/jirum/{doc_id}",
                "product_url": "",
                "posted_at": dt.isoformat(timespec="seconds"),
                "posted_display": kst_display(dt),
                "excerpt": preview[:300],
                "meta": "",
                "store": "",
            }
    return list(out.values())


def collect_moeum(cfg: dict, now: datetime, window_hours: int) -> list[dict]:
    scfg = cfg["sources"]["hotdealmoeum"]
    try:
        raw = http_get(scfg["rss_url"], timeout=25)
        root = ET.fromstring(raw)
    except Exception as e:  # noqa: BLE001
        log(f"핫딜모음 RSS 실패: {type(e).__name__} {e}")
        return []
    out: dict[str, dict] = {}
    for it in root.findall(".//item"):
        title = unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip()
        desc = unescape((it.findtext("description") or "").strip())
        pub = it.findtext("pubDate") or ""
        if not title or not link:
            continue
        try:
            dt = parsedate_to_datetime(pub)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except Exception:  # noqa: BLE001
            continue
        parts = [p.strip() for p in desc.split("·") if p.strip()]
        seller = ""
        community = ""
        if parts:
            # 예) "3,980원 · 쿠팡 · 어미새" / "16,000원 · 무료배송 · 토스쇼핑 · 뽐뿌"
            community = parts[-1]
            seller = parts[-2] if len(parts) >= 2 else ""
        if not kw_match(cfg, desc, title):
            continue
        if not in_window(dt, now, window_hours):
            continue
        deal_id = link.rstrip("/").split("/")[-1]
        cid = f"moeum:{deal_id}"
        if cid in out:
            continue
        price_txt = ""
        for p in parts:
            if re.search(r"[\d,]+(?:\.\d+)?\s*원", p):
                price_txt = re.search(r"[\d,]+(?:\.\d+)?\s*원", p).group(0)
                break
        delivery = find_delivery(desc)
        out[cid] = {
            "id": cid,
            "source_group": "hotdealmoeum",
            "source": scfg.get("name", "핫딜모음"),
            "source_label": f"핫딜모음·{community}" if community else scfg.get("name", "핫딜모음"),
            "community": community,
            "title": title,
            "product_name": "",
            "price_display": price_txt,
            "price_krw": parse_price_krw(price_txt),
            "delivery": delivery,
            "discount": find_discount(title),
            "sold_out": False,
            "source_url": link,       # 상세에서 원문 커뮤니티 글로 교체
            "deal_url": link,
            "product_url": "",
            "posted_at": dt.astimezone(KST).isoformat(timespec="seconds"),
            "posted_display": kst_display(dt),
            "excerpt": desc,
            "meta": desc,
            "store": seller,
        }
    return list(out.values())


# --------------------------------------------------------------------------- #
# 2) 상세 페이지 — 가격·배송·할인·품절·상품 URL 추출
# --------------------------------------------------------------------------- #
COUPANG_URL_RE = re.compile(r"https://(?:www\.)?coupang\.com/[^\s\"'<>]+")


def _clean_coupang_url(u: str) -> str:
    u = unescape(u or "").strip().strip("'\"")
    return u


def enrich_arca(c: dict) -> dict:
    html = decode_html(http_get(c["source_url"], timeout=25))
    i = html.find('<div class="article-body">')
    body = html[i:] if i >= 0 else html
    opts: dict[str, str] = {}
    tm = re.search(r'<table[^>]*article-options[^>]*>(.*?)</table>', body, re.S)
    if tm:
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tm.group(1), re.S):
            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
            if len(tds) >= 2:
                key = clean_text(tds[0]).replace("ⓘ", "").strip()
                opts[key] = tds[1]
    opt_txt = {k: clean_text(v) for k, v in opts.items()}
    link_html = opts.get("링크", "") or opts.get("구매링크", "")
    product_url = ""
    um = COUPANG_URL_RE.search(unescape(link_html))
    if um:
        product_url = _clean_coupang_url(um.group(0))
    c["product_name"] = opt_txt.get("상품명", "") or c["title"]
    if opt_txt.get("가격"):
        c["price_display"] = opt_txt["가격"]
        c["price_krw"] = parse_price_krw(opt_txt["가격"])
    if opt_txt.get("배송비"):
        dv = opt_txt["배송비"]
        c["delivery"] = "무료배송" if dv == "무료" else (dv if "배송" in dv else f"배송비 {dv}")
    c["discount"] = find_discount(c.get("discount", ""), c["title"], opt_txt.get("할인율", ""), opt_txt.get("할인", ""))
    c["product_url"] = product_url
    content = clean_text(first(r'<div class="fr-view article-content">(.*?)</div>', body))
    c["excerpt"] = content[:500]
    c["sold_out"] = is_soldout(cfg_global, c["title"], content[:200])
    return c


def enrich_dogdrip(c: dict) -> dict:
    html = decode_html(http_get(c["source_url"], timeout=25))
    opts: dict[str, str] = {}
    tm = re.search(r'<table[^>]*class="ed extra-value"[^>]*>(.*?)</table>', html, re.S)
    if tm:
        for th, td in re.findall(r'<th scope="row"[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>', tm.group(1), re.S):
            key = clean_text(th).replace("ⓘ", "").strip()
            opts[key] = td
    opt_txt = {k: clean_text(v) for k, v in opts.items()}
    link_html = opts.get("링크", "")
    um = COUPANG_URL_RE.search(unescape(link_html))
    c["product_url"] = _clean_coupang_url(um.group(0)) if um else ""
    c["product_name"] = opt_txt.get("상품명", "") or c["title"]
    if opt_txt.get("가격"):
        c["price_display"] = opt_txt["가격"].replace(" 원", "원")
        c["price_krw"] = parse_price_krw(opt_txt["가격"])
    if opt_txt.get("배송비"):
        dv = opt_txt["배송비"]
        c["delivery"] = "무료배송" if dv == "무료" else dv
    c["discount"] = find_discount(c.get("discount", ""), c["title"], opt_txt.get("할인율", ""))
    content = clean_text(first(r'<div class="document_\d+_\d+ rhymix_content xe_content">(.*?)<!--AfterDocument', html))
    c["excerpt"] = content[:500]
    if not c.get("posted_at") or c.get("posted_approx"):
        rel = first(r'fa-clock"></i>\s*</span>\s*<span[^>]*>\s*([^<]+?)\s*</span>', html)
        dt = parse_relative_kst(rel, datetime.now(KST))
        if dt is not None:
            c["posted_at"] = dt.isoformat(timespec="seconds")
            c["posted_display"] = kst_display(dt)
    c["sold_out"] = is_soldout(cfg_global, c["title"], content[:200])
    return c


def enrich_clien(c: dict) -> dict:
    html = decode_html(http_get(c["source_url"], timeout=25))
    i = html.find('<article class="post">')
    seg = html[i: html.find("</article>", i)] if i >= 0 else ""
    h1 = clean_text(first(r"<h1[^>]*>(.*?)</h1>", seg))
    if h1:
        if re.match(r"^\s*\[(?:품절|종료|마감)\]", h1):
            c["sold_out"] = True
            h1 = re.sub(r"^\s*\[(?:품절|종료|마감)\]\s*", "", h1).strip()
        c["title"] = h1
    text = clean_text(first(r'<div class="content">(.*)$', seg))
    if len(text) >= 20:
        c["excerpt"] = text[:500]
    elif not c.get("excerpt"):
        c["excerpt"] = ""
    if not c.get("price_display"):
        pm = re.search(r"([\d,]+(?:\.\d+)?\s*(?:원|만))", c["title"] + " " + text)
        if pm:
            c["price_display"] = pm.group(1).strip()
            c["price_krw"] = parse_price_krw(c["price_display"])
    # 상품명: 앞머리 [..] 머리표와 끝의 가격 표시를 뗀다.
    name = re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", c["title"])
    name = re.sub(r"\s*\(?\s*[\d,]+(?:\.\d+)?\s*(?:원|만)[^()]*\)?\s*$", "", name).strip()
    c["product_name"] = name or c["title"]
    c["delivery"] = c.get("delivery") or find_delivery(c["title"], text[:200])
    c["discount"] = find_discount(c.get("discount", ""), c["title"], text[:200])
    c["sold_out"] = bool(c.get("sold_out")) or is_soldout(cfg_global, c["title"], text[:200])
    return c


def enrich_moeum(c: dict) -> dict:
    deal_url = c.get("deal_url") or c["source_url"]
    html = decode_html(http_get(deal_url, timeout=25))
    # 원문 커뮤니티 글 링크
    om = re.search(r'<a[^>]+href="(https?://[^"]+)"[^>]*>\s*[^<]{0,20}원문\s*보기\s*</a>', html)
    if om and _host_of(om.group(1)) != "hotdealmoeum.com":
        c["source_url"] = unescape(om.group(1))
    # JSON-LD Product
    for s in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            j = json.loads(s)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(j, dict) and j.get("@type") == "Product":
            if j.get("name"):
                c["product_name"] = str(j["name"]).strip()
            offers = j.get("offers") or {}
            if isinstance(offers, dict):
                if offers.get("price"):
                    try:
                        c["price_krw"] = int(float(offers["price"]))
                        c["price_display"] = f"{c['price_krw']:,}원"
                    except Exception:  # noqa: BLE001
                        pass
                avail = str(offers.get("availability") or "")
                if any(x in avail for x in ("OutOfStock", "SoldOut", "Discontinued")):
                    c["sold_out"] = True
                seller = (offers.get("seller") or {}).get("name") if isinstance(offers.get("seller"), dict) else ""
                if seller:
                    c["store"] = seller
    txt = clean_text(html)
    mm = re.search(r"추천\s*(\d+)\s*·\s*댓글\s*(\d+)\s*·\s*조회\s*([\d,]+)", txt)
    if mm:
        c["meta"] = f"추천 {mm.group(1)} · 댓글 {mm.group(2)} · 조회 {mm.group(3)}"
    # 원문 커뮤니티 이름: RSS 설명의 마지막 조각(예: '어미새')을 그대로 쓴다.
    # 페이지 문구로 덮지 않는다 — '맘이베베 핫딜방에'처럼 커뮤니티명이 잘려 들어오는 경우가 있음.
    if c.get("community"):
        c["source_label"] = f"핫딜모음·{c['community']}"
    if not c.get("product_name"):
        c["product_name"] = c["title"]
    c["discount"] = find_discount(c.get("discount", ""), c["title"])
    c["sold_out"] = bool(c.get("sold_out")) or is_soldout(cfg_global, c["title"])
    return c


ENRICHERS = {
    "arca": enrich_arca,
    "dogdrip": enrich_dogdrip,
    "clien": enrich_clien,
    "hotdealmoeum": enrich_moeum,
}

cfg_global: dict = {}


# --------------------------------------------------------------------------- #
# 3) 중복 제거 키
# --------------------------------------------------------------------------- #
def norm_name(s: str) -> str:
    s = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", s or "")
    return re.sub(r"[^0-9a-zA-Z가-힣]", "", s).lower()


def coupang_pid(url: str) -> str:
    m = re.search(r"/vp/products/(\d+)", url or "")
    if m:
        return m.group(1)
    m = re.search(r"products/(\d+)", url or "")
    return m.group(1) if m else ""


def deal_keys(c: dict) -> list[str]:
    keys = []
    name = norm_name(c.get("product_name") or c.get("title") or "")
    price = c.get("price_krw") or ""
    if name:
        keys.append(f"{name[:48]}|{price}")
    pid = coupang_pid(c.get("product_url", ""))
    if pid:
        keys.append(f"pid:{pid}")
    return keys


def make_deal_key(c: dict) -> str:
    ks = deal_keys(c)
    return ks[0] if ks else c["id"]


# --------------------------------------------------------------------------- #
# 4) Gemini
# --------------------------------------------------------------------------- #
def _extract_json(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        return t[i:j + 1]
    return t


def call_gemini(api_key: str, models: list[str], system_text: str, user_text: str,
                schema: dict, max_output_tokens: int = 4000, temperature: float = 0.4) -> tuple[dict, str]:
    models = list(models)
    payload = {
        "systemInstruction": {"parts": [{"text": system_text}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
            "responseMimeType": "application/json",
            "responseSchema": schema,
        },
    }
    data_bytes = json.dumps(payload).encode("utf-8")
    last_err = "unknown"
    for attempt in range(3):
        for model in list(models):
            req = urllib.request.Request(
                GEMINI_URL.format(model=model), data=data_bytes,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            )
            try:
                with urllib.request.urlopen(req, timeout=180) as r:
                    data = json.loads(r.read().decode("utf-8", "ignore"))
                cand = (data.get("candidates") or [{}])[0]
                parts = (cand.get("content") or {}).get("parts") or []
                text = "".join(p.get("text", "") for p in parts)
                parsed = json.loads(_extract_json(text))
                return parsed, model
            except urllib.error.HTTPError as e:  # noqa: PERF203
                detail = e.read().decode("utf-8", "ignore")[:160].replace("\n", " ")
                last_err = f"{model}: HTTP {e.code} {detail}"
                log(f"Gemini {model} → HTTP {e.code} (다음 모델/재시도)")
                if e.code in (400, 401, 403, 404):
                    if e.code == 404 and model in models:
                        models.remove(model)
                    if e.code in (401, 403):
                        raise RuntimeError(f"Gemini 인증 실패({e.code}) — GEMINI_API_KEY 시크릿을 확인하세요") from e
                    continue
                time.sleep(2)
            except Exception as e:  # noqa: BLE001
                last_err = f"{model}: {type(e).__name__} {e}"
                log(f"Gemini {model} → {type(e).__name__} {str(e)[:120]}")
                time.sleep(2)
        if not models:
            break
        time.sleep(min(20, 5 * (attempt + 1)))
    raise RuntimeError(f"Gemini 호출 실패 — {last_err}")


def build_user_prompt(candidates: list[dict], date_str: str) -> str:
    lines = [f"오늘 날짜(한국시간): {date_str}", f"후보 {len(candidates)}건:", ""]
    for i, c in enumerate(candidates, 1):
        bucket = c.get("price_bucket", "unknown")
        lines += [
            f"[후보 {i}]",
            f"id: {c['id']}",
            f"source: {c.get('source_label', '')}",
            f"title: {c.get('title', '')}",
            f"product_name: {c.get('product_name', '')}",
            f"price: {c.get('price_display', '') or '(없음)'}",
            f"price_num: {c.get('price_num') or '(없음)'}",
            f"price_bucket: {bucket} ({BUCKET_LABEL_KO.get(bucket, '')})",
            f"delivery: {c.get('delivery', '') or '(없음)'}",
            f"discount: {c.get('discount', '') or '(없음)'}",
            f"community: {c.get('community', '') or c.get('source', '')}",
            f"posted: {c.get('posted_display', '')}",
            f"excerpt: {(c.get('excerpt') or '(없음)')[:500]}",
            "",
        ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 5) 검증 · 조립
# --------------------------------------------------------------------------- #
NUM_TOKEN = re.compile(r"\d+(?:[.,]\d+)*")


def _norm_digits(s: str) -> str:
    return re.sub(r"[,\s]", "", s or "")


def compose_body(c: dict, d: dict) -> str:
    lines = [
        f"🔥 쿠팡 핫딜 · {d['product_name']}",
        "",
        f"💰 {d['price_line']}",
        f"✨ {d['point_line']}",
        "",
        f"🔎 출처(확인용): {c['source_url']}",
        f"🕒 게시: {c['posted_display']} · {c.get('source_label', '')}",
        f"🛒 {PARTNER_SLOT}",
        "",
        FTC_NOTICE,
    ]
    return "\n".join(lines)


def validate_drafts(cfg: dict, by_id: dict[str, dict], drafts: list[dict]) -> tuple[list[dict], list[tuple[str, str]]]:
    max_chars = int(cfg.get("max_body_chars", 900))
    ok: list[dict] = []
    rejected: list[tuple[str, str]] = []
    used: set[str] = set()
    for d in drafts:
        cid = str(d.get("candidate_id") or "").strip()
        c = by_id.get(cid)
        if not c:
            rejected.append((cid, "알 수 없는 후보 id"))
            continue
        if cid in used:
            rejected.append((cid, "중복 id"))
            continue
        name = str(d.get("product_name") or "").strip()
        price_line = str(d.get("price_line") or "").strip()
        point_line = str(d.get("point_line") or "").strip()
        if not (2 <= len(name) <= 80):
            rejected.append((cid, f"상품명 길이 이상({len(name)}자)"))
            continue
        if not price_line or len(price_line) > 60:
            rejected.append((cid, "가격/혜택 줄 없음 또는 너무 김"))
            continue
        if not point_line or len(point_line) > 80:
            rejected.append((cid, "포인트 줄 없음 또는 너무 김"))
            continue
        gen = f"{name} {price_line} {point_line}"
        if re.search(r"https?://|www\.|파트너스|수수료|공정위", gen):
            rejected.append((cid, "본문에 URL·제휴 문구 포함"))
            continue
        facts = " ".join(str(x or "") for x in [
            c.get("title"), c.get("product_name"), c.get("price_display"),
            c.get("delivery"), c.get("discount"), c.get("excerpt"), c.get("community"),
        ])
        facts_norm = _norm_digits(facts)
        bad_nums = [tok for tok in NUM_TOKEN.findall(gen) if tok.replace(",", "") not in facts_norm]
        if bad_nums:
            rejected.append((cid, f"근거 없는 숫자: {bad_nums[:5]}"))
            continue
        price_digits = _norm_digits(re.sub(r"[^\d.,]", "", c.get("price_display") or ""))
        if price_digits and price_digits not in _norm_digits(price_line):
            rejected.append((cid, "price_line에 확인된 가격 없음"))
            continue
        claims = [w for w in cfg.get("claim_words", []) if w in gen and w not in facts]
        if claims:
            rejected.append((cid, f"근거 없는 과장 표현: {claims[:3]}"))
            continue
        # 상품명이 원문과 동떨어지지 않았는지(토큰 1개 이상 겹침)
        name_tokens = re.findall(r"[0-9A-Za-z가-힣]{2,}", name)
        if name_tokens and not any(t in facts for t in name_tokens):
            rejected.append((cid, "상품명이 원문과 겹치지 않음"))
            continue
        body = compose_body(c, {"product_name": name, "price_line": price_line, "point_line": point_line})
        if len(body) > max_chars:
            rejected.append((cid, f"본문 {len(body)}자 > {max_chars}자"))
            continue
        dd = dict(d)
        dd.update(product_name=name, price_line=price_line, point_line=point_line, body=body, _chars=len(body))
        ok.append(dd)
        used.add(cid)
    return ok, rejected


# --------------------------------------------------------------------------- #
# 6) 출력 — 초안 파일 · 이슈 본문 · GitHub Issue
# --------------------------------------------------------------------------- #
def draft_block(i: int, d: dict, c: dict, for_issue: bool = False) -> str:
    L: list[str] = []
    bucket = c.get("price_bucket") or ""
    tag = f"{BUCKET_LABEL_KO.get(bucket, '')}" if bucket else ""
    head = f"## {i}. " + (f"[{tag}] " if tag else "") + f"{d['product_name']} — {c.get('price_display', '')}"
    L.append(head)
    L.append("")
    meta = [
        f"출처: {c.get('source_label', '')}",
        f"게시: {c.get('posted_display', '')}",
        f"가격: {c.get('price_display', '') or '-'}",
        f"가격대: {tag or '-'}",
        f"배송: {c.get('delivery', '') or '-'}",
        f"할인: {c.get('discount', '') or '-'}",
        f"품절/종료: {'예' if c.get('sold_out') else '아니오'}",
    ]
    if c.get("meta"):
        meta.append(c["meta"])
    L.append("- " + " · ".join(meta))
    L.append(f"- 원문 글: <{c['source_url']}>")
    if c.get("product_url"):
        L.append(f"- 쿠팡 상품 페이지(파트너스 링크 만들 때 참고, 직접 접속 안 함): <{c['product_url']}>")
    L.append("")
    L.append("**복붙 본문**")
    L.append("")
    L.append("````text")
    L.append(d["body"])
    L.append("````")
    L.append("")
    if c.get("excerpt"):
        L.append(f"> 원문 발췌: {c['excerpt'][:200]}")
        L.append("")
    if for_issue:
        rec = {
            "id": c["id"],
            "product_name": d["product_name"],
            "price_line": d["price_line"],
            "point_line": d["point_line"],
            "source_url": c["source_url"],
            "posted_display": c.get("posted_display", ""),
            "source_label": c.get("source_label", ""),
            "price_display": c.get("price_display", ""),
            "price_num": c.get("price_num"),
            "price_bucket": bucket,
            "delivery": c.get("delivery", ""),
            "discount": c.get("discount", ""),
            "sold_out": bool(c.get("sold_out")),
            "meta": c.get("meta", ""),
        }
        rec_json = json.dumps(rec, ensure_ascii=False).replace("--", "\\u002d\\u002d")
        L.append(f"<!-- deal-data:{rec_json} -->")
        L.append("")
    return "\n".join(L)


def render_draft_file(date_str: str, hour_str: str, drafts: list[dict], by_id: dict[str, dict],
                      skipped: list[tuple[str, str]], stats: dict) -> str:
    L: list[str] = []
    L.append(f"# 🛒 쿠팡 핫딜 복붙 초안 — {date_str} {hour_str}:00 KST")
    L.append("")
    L.append("> 공개 핫딜 커뮤니티에 올라온 쿠팡 특가만 모아 만든 **수동 게시용** 초안입니다. 자동 발송은 하지 않습니다.")
    L.append("> 자동화가 가격대 믹스로 고른 초안입니다(2만 원 이상 먼저, 1만 원 이하 미끼는 상한 있음). "
             "이 중 최종 게시할 **5건(미끼 1 + 2만 원 이상 4)**을 골라 파트너스 링크를 붙여넣으세요.")
    L.append(f"> 수집 {stats['collected']}건 · 후보 {stats['candidates']}건 검토 · 초안 {len(drafts)}건 · "
             f"모델 `{stats['model']}` · 최근 {stats['window_hours']}시간")
    L.append("")
    for i, d in enumerate(drafts, 1):
        # for_issue=True → 초안 파일에도 <!-- deal-data:{...} --> 구조화 기록을 남긴다.
        # (요일별 특가 보드 build_site.py 가 이 기록으로 id·원문 URL·품절 여부를 읽는다)
        L.append(draft_block(i, d, by_id[d["candidate_id"]], for_issue=True))
    if skipped:
        L.append("---")
        L.append("")
        L.append("### 건너뜀 / 제외")
        L.append("")
        for cid, reason in skipped:
            c = by_id.get(cid, {})
            L.append(f"- {c.get('title') or cid} — {reason}")
        L.append("")
    return "\n".join(L) + "\n"


ISSUE_HEADER = (
    "# 🛒 쿠팡 핫딜 복붙 초안 — {date} (KST)\n\n"
    "> 공개 핫딜 커뮤니티의 쿠팡 특가를 모아 만든 **수동 게시용** 초안입니다. 자동 발송하지 않습니다.\n"
    "> 자동화가 가격대 믹스로 고른 초안입니다(2만 원 이상 먼저, 1만 원 이하 미끼는 상한 있음). "
    "이 중 최종 게시할 **5건(미끼 1 + 2만 원 이상 4)**을 골라 붙여넣으세요.\n"
    "> 복붙 본문의 `[여기에 쿠팡 파트너스 링크 붙여넣기]` 자리에 본인 파트너스 링크를 넣어 오픈채팅방에 붙여넣으세요.\n"
    "> 공정위 문구가 함께 들어 있습니다. 가격·재고는 구매 전에 꼭 다시 확인하세요.\n\n"
)


def render_issue_body(date_str: str, drafts: list[dict], by_id: dict[str, dict]) -> str:
    L = [ISSUE_HEADER.format(date=date_str)]
    L.append(f"**오늘 누적 {len(drafts)}건**\n")
    for i, d in enumerate(drafts, 1):
        L.append(draft_block(i, d, by_id[d["candidate_id"]], for_issue=True))
    L.append("---")
    L.append(f"<!-- coupang-hotdeal-factory:{date_str} -->")
    return "\n".join(L) + "\n"


def parse_issue_blocks(body: str) -> list[dict]:
    out = []
    for raw in re.findall(r"<!-- deal-data:(.*?) -->", body or "", re.S):
        try:
            out.append(json.loads(raw))
        except Exception:  # noqa: BLE001
            continue
    return out


def create_or_update_issue(token: str, repo: str, date_str: str, new_drafts: list[dict],
                           by_id_new: dict[str, dict]) -> str:
    marker = f"<!-- coupang-hotdeal-factory:{date_str} -->"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": UA,
        "Content-Type": "application/json",
    }
    api = f"https://api.github.com/repos/{repo}/issues"
    # 같은 날짜 이슈 찾기 (열려 있거나 닫힌 것 포함)
    existing = None
    try:
        req = urllib.request.Request(api + "?state=all&per_page=50", headers=headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            items = json.loads(r.read())
        for it in items if isinstance(items, list) else []:
            if it.get("pull_request"):
                continue
            if marker in (it.get("body") or ""):
                existing = it
                break
    except Exception as e:  # noqa: BLE001
        log(f"이슈 목록 조회 실패: {type(e).__name__} {e}")

    # 기존 이슈 본문 + 새 초안 병합 (id 기준 중복 방지)
    merged: list[dict] = []
    merged_by_id: dict[str, dict] = {}
    if existing:
        for rec in parse_issue_blocks(existing.get("body") or ""):
            if rec.get("id") and rec["id"] not in merged_by_id:
                merged.append(rec)
                merged_by_id[rec["id"]] = rec
    for d in new_drafts:
        c = by_id_new[d["candidate_id"]]
        rec = {
            "id": c["id"],
            "product_name": d["product_name"],
            "price_line": d["price_line"],
            "point_line": d["point_line"],
            "source_url": c["source_url"],
            "posted_display": c.get("posted_display", ""),
            "source_label": c.get("source_label", ""),
            "price_display": c.get("price_display", ""),
            "price_num": c.get("price_num"),
            "price_bucket": c.get("price_bucket", ""),
            "delivery": c.get("delivery", ""),
            "discount": c.get("discount", ""),
            "sold_out": bool(c.get("sold_out")),
            "meta": c.get("meta", ""),
        }
        if rec["id"] in merged_by_id:
            continue
        merged.append(rec)
        merged_by_id[rec["id"]] = rec

    # 이슈 본문은 draft_block 의 입력 형태로 다시 만든다.
    # 가격대 순서: 2만 원 이상(main) 먼저 → 중간가(mid) → 미끼(bait)
    merged.sort(key=lambda r: BUCKET_ORDER.get(r.get("price_bucket") or "", 3))
    pseudo_by_id = {}
    pseudo_drafts = []
    for rec in merged:
        cid = rec["id"]
        pseudo_by_id[cid] = {
            "id": cid,
            "source_url": rec["source_url"], "posted_display": rec["posted_display"],
            "source_label": rec["source_label"], "price_display": rec["price_display"],
            "price_num": rec.get("price_num"), "price_bucket": rec.get("price_bucket", ""),
            "delivery": rec.get("delivery", ""), "discount": rec.get("discount", ""),
            "sold_out": rec.get("sold_out", False), "meta": rec.get("meta", ""),
        }
        pseudo_drafts.append({
            "candidate_id": cid, "product_name": rec["product_name"],
            "price_line": rec["price_line"], "point_line": rec["point_line"],
            "body": compose_body(pseudo_by_id[cid], rec),
        })
    body = render_issue_body(date_str, pseudo_drafts, pseudo_by_id)
    title = f"[쿠팡 핫딜] {date_str} · {len(merged)}건"

    if existing:
        req = urllib.request.Request(
            f"{api}/{existing['number']}",
            data=json.dumps({"title": title, "body": body}).encode("utf-8"),
            headers=headers, method="PATCH",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read())
        return res.get("html_url", "")
    req = urllib.request.Request(
        api, data=json.dumps({"title": title, "body": body}).encode("utf-8"),
        headers=headers, method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.loads(r.read())
    return res.get("html_url", "")


# --------------------------------------------------------------------------- #
# 7) seen.json
# --------------------------------------------------------------------------- #
def load_seen(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("seen", {})
    except Exception:  # noqa: BLE001
        return {}


def save_seen(path: Path, seen: dict, limit: int) -> None:
    items = sorted(seen.items(), key=lambda kv: str(kv[1].get("ts", "")), reverse=True)[:limit]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"updated_at": datetime.now(KST).isoformat(timespec="seconds"), "seen": dict(items)},
                   ensure_ascii=False, indent=1),
        encoding="utf-8",
    )


def recent_seen_deal_keys(seen: dict, days: int = 7) -> set[str]:
    cutoff = (datetime.now(KST) - timedelta(days=days)).isoformat(timespec="seconds")
    out = set()
    for v in seen.values():
        if not isinstance(v, dict):
            continue
        if str(v.get("ts", "")) >= cutoff and v.get("deal_key"):
            out.add(str(v["deal_key"]))
    return out


def append_summary(md: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(md)
    except Exception as e:  # noqa: BLE001
        log(f"Summary 기록 실패: {e}")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def collect_all(cfg: dict, now: datetime, window_hours: int) -> dict[str, dict]:
    pool: dict[str, dict] = {}
    s = cfg["sources"]
    jobs = []
    if s.get("arca", {}).get("enabled"):
        jobs.append(("arca", collect_arca))
    if s.get("dogdrip", {}).get("enabled"):
        jobs.append(("dogdrip", collect_dogdrip))
    if s.get("hotdealmoeum", {}).get("enabled"):
        jobs.append(("hotdealmoeum", collect_moeum))
    if s.get("clien", {}).get("enabled"):
        jobs.append(("clien", collect_clien))
    for name, fn in jobs:
        try:
            items = fn(cfg, now, window_hours)
        except Exception as e:  # noqa: BLE001
            log(f"수집기 {name} 오류: {type(e).__name__} {e}")
            items = []
        log(f"수집 {name}: {len(items)}건")
        for c in items:
            if c["id"] not in pool:
                pool[c["id"]] = c
    return pool


def main(argv: list[str] | None = None) -> int:
    global cfg_global
    ap = argparse.ArgumentParser(description="쿠팡 핫딜 감시 → 오픈채팅방 복붙 초안 자동 공장")
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--date", default=None, help="초안 날짜 YYYY-MM-DD (기본: 오늘 KST)")
    ap.add_argument("--drafts", type=int, default=None, help="초안 최대 개수 (기본: config.draft_count)")
    ap.add_argument("--candidates", type=int, default=None, help="Gemini에 검토시킬 후보 수")
    ap.add_argument("--window", type=int, default=None, help="수집 범위(시간) 강제 지정")
    ap.add_argument("--dry-run", action="store_true", help="수집·선별까지만 (Gemini 호출·파일 저장 안 함)")
    ap.add_argument("--no-issue", action="store_true", help="GitHub Issue 생성/갱신 건너뛰기")
    ap.add_argument("--no-state", action="store_true", help="state/seen.json 갱신 안 함")
    ap.add_argument("--no-write", action="store_true", help="drafts/ 파일 저장 안 함")
    ap.add_argument("--show", action="store_true", help="초안 본문을 표준출력으로 보여줌 (기본도 출력)")
    args = ap.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    cfg_global = cfg
    now = datetime.now(KST)
    date_str = args.date or now.strftime("%Y-%m-%d")
    hour_str = now.strftime("%H")
    draft_count = args.drafts if args.drafts is not None else int(os.environ.get("DRAFT_LIMIT") or cfg.get("draft_count", 10))
    candidate_limit = args.candidates or int(cfg.get("candidate_limit", 14))
    mix = price_mix_cfg(cfg)
    dry_run = args.dry_run or os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    models = list(cfg.get("models") or ["gemini-3.5-flash-lite"])
    system_text = (ROOT / cfg.get("prompt_file", "prompts/hotdeal_ko.md")).read_text(encoding="utf-8")
    system_text = system_text.replace("{{DATE}}", date_str).replace("{{DRAFT_COUNT}}", str(draft_count))

    seen_path = ROOT / "state" / "seen.json"
    seen = load_seen(seen_path)
    seen_deal_keys = recent_seen_deal_keys(seen)

    windows = [int(args.window) if args.window else int(cfg.get("window_hours", 24))]
    fb = int(cfg.get("fallback_window_hours", windows[0]))
    if args.window is None and fb > windows[0]:
        windows.append(fb)

    attempted: set[str] = set()
    final_drafts: list[dict] = []
    final_skipped: list[tuple[str, str]] = []
    final_by_id: dict[str, dict] = {}
    stats = {"collected": 0, "candidates": 0, "model": "-", "window_hours": windows[0]}

    for window_hours in windows:
        if len(final_drafts) >= draft_count:
            break
        pool = collect_all(cfg, now, window_hours)
        pool = {cid: c for cid, c in pool.items() if cid not in seen and cid not in attempted}
        log(f"수집(최근 {window_hours}h, 안 본 것): {len(pool)}건")
        if not pool:
            continue

        # 상세 페이지는 최신순 상위 enrich_limit 건만 (요청 절약)
        enrich_limit = int(cfg.get("enrich_limit", candidate_limit * 2))
        ordered = sorted(pool.values(), key=lambda c: c.get("posted_at") or "", reverse=True)[:enrich_limit]
        def _enrich(c):
            fn = ENRICHERS.get(c["source_group"])
            if fn is None:
                return c
            try:
                return fn(c)
            except Exception as e:  # noqa: BLE001
                c["_enrich_error"] = f"{type(e).__name__} {e}"
                return c
        with ThreadPoolExecutor(max_workers=4) as ex:
            enriched = list(ex.map(_enrich, ordered))

        # 품절/종료 제외 + 필수값(가격·상품명) 확인 + 교차 출처 중복 제거
        skipped_this: list[tuple[str, str]] = []
        deduped: list[dict] = []
        used_keys: set[str] = set()
        # 같은 상품은 우선순위 높은 출처(아카라이브>개드립>클리앙>핫딜모음)를 남긴다.
        # 처리 순서: 출처 우선순위 → 같은 출처 안에서는 최신순.
        enriched.sort(key=lambda c: (SOURCE_PRIORITY.get(c["source_group"], 9), _neg_ts(c.get("posted_at"))))
        for c in enriched:
            cid = c["id"]
            if c.get("_enrich_error"):
                skipped_this.append((cid, f"상세 실패: {c['_enrich_error']}"))
                attempted.add(cid)
                final_by_id[cid] = c
                continue
            if not c.get("product_name"):
                c["product_name"] = c.get("title", "")
            if not c.get("price_krw"):
                skipped_this.append((cid, "가격 확인 불가"))
                attempted.add(cid)
                final_by_id[cid] = c
                continue
            if c.get("sold_out"):
                skipped_this.append((cid, "품절/종료 표시"))
                attempted.add(cid)
                final_by_id[cid] = c
                continue
            keys = deal_keys(c)
            dk = keys[0] if keys else cid
            if any(k in used_keys for k in keys) or dk in seen_deal_keys:
                attempted.add(cid)
                continue
            used_keys.update(keys)
            c["deal_key"] = dk
            deduped.append(c)

        # 최신순 (동시각은 우선순위)
        deduped.sort(key=lambda c: (_neg_ts(c.get("posted_at")), SOURCE_PRIORITY.get(c["source_group"], 9)))
        # 가격대 믹스용: 파싱 가능한 가격(price_num)과 버킷(main/mid/bait)을 붙인다
        for c in deduped:
            c["price_num"] = extract_price_num(c)
            c["price_bucket"] = price_bucket(c["price_num"], mix)
        have_counts = bucket_counts(final_drafts, final_by_id)
        candidates = pick_mixed_candidates(deduped, candidate_limit, draft_count, mix, have=have_counts)
        if not candidates:
            final_skipped.extend(skipped_this)
            log(f"최근 {window_hours}h: 새 후보 없음 (제외 {len(skipped_this)}건)")
            continue

        attempted.update(c["id"] for c in candidates)
        for c in candidates:
            final_by_id[c["id"]] = c
        log("후보: " + " | ".join(
            f"{c['source_group']}:{(c.get('product_name') or c['title'])[:35]}"
            f"({c.get('price_display')},{c.get('price_bucket')})" for c in candidates))
        log("가격대 선택: " + " · ".join(
            f"{BUCKET_LABEL_KO.get(b, b)} {sum(1 for c in candidates[:draft_count] if c.get('price_bucket') == b)}건"
            for b in ("main", "mid", "bait", "unknown")) + f" (예비 {max(0, len(candidates) - draft_count)}건)")

        if dry_run:
            for c in candidates:
                log(f"  - [{c['id']}] {c.get('product_name')} / {c.get('price_display')} / "
                    f"[{c.get('price_bucket')}·{c.get('price_num')}원] / "
                    f"{c.get('delivery') or '-'} / {c.get('discount') or '-'} / {c.get('posted_display')} / "
                    f"{c['source_url']} / product={c.get('product_url') or '-'}")
                log(f"    excerpt: {(c.get('excerpt') or '')[:200]}")
            stats.update(collected=stats["collected"] + len(pool),
                         candidates=stats["candidates"] + len(candidates), window_hours=window_hours)
            continue

        if not api_key:
            log("GEMINI_API_KEY 환경변수(깃허브 시크릿)가 없습니다.")
            return 2

        user_prompt = build_user_prompt(candidates, date_str)
        result, used_model = call_gemini(api_key, models, system_text, user_prompt, DRAFT_SCHEMA)
        stats.update(model=used_model, collected=stats["collected"] + len(pool),
                     candidates=stats["candidates"] + len(candidates), window_hours=window_hours)
        log(f"Gemini 모델: {used_model} · 초안 {len(result.get('drafts') or [])}건 · 건너뜀 {len(result.get('skipped') or [])}건")

        by_id = {c["id"]: c for c in candidates}
        drafts = list(result.get("drafts") or [])
        drafts.sort(key=lambda d: next((i for i, c in enumerate(candidates) if c["id"] == d.get("candidate_id")), 999))

        ok_all, rejected = validate_drafts(cfg, by_id, drafts)
        # 가격대 믹스: 검증 통과분 중 본 게임(2만 원 이상) 우선 → 중간가 → 미끼(상한) 순으로 골라 정렬
        ok = select_mixed_drafts(ok_all, by_id, draft_count, mix, have=have_counts)
        picked_ids = {d["candidate_id"] for d in ok}
        dropped = [d for d in ok_all if d["candidate_id"] not in picked_ids]
        log("초안 가격대: " + " · ".join(
            f"{BUCKET_LABEL_KO.get(b, b)} {n}건" for b, n in (
                (b, sum(1 for d in ok if (by_id.get(d["candidate_id"]) or {}).get("price_bucket") == b))
                for b in ("main", "mid", "bait", "unknown"))) + f" → 합계 {len(ok)}건")
        skipped = []
        for s in result.get("skipped") or []:
            cid = str(s.get("candidate_id") or "").strip()
            if cid in by_id:
                skipped.append((cid, f"LLM 건너뜀: {s.get('reason') or '-'}"))
        for cid, reason in rejected:
            skipped.append((cid, f"검증 탈락: {reason}"))
        for d in dropped:
            skipped.append((d["candidate_id"], "가격대 믹스 유지로 이번 회차 보류(예비)"))
        skipped.extend(skipped_this)
        final_skipped.extend(skipped)

        # seen 갱신 — LLM이 본 후보 전부 기록 (다음 실행에서 재검토 방지)
        if not args.no_state:
            ts = now.isoformat(timespec="seconds")
            drafted_ids = {d["candidate_id"] for d in ok}
            for c in candidates:
                st = "drafted" if c["id"] in drafted_ids else "skipped"
                seen[c["id"]] = {"ts": ts, "status": st, "title": (c.get("product_name") or c["title"])[:100],
                                 "date": date_str, "deal_key": c.get("deal_key", "")}
            # 제외된 후보(품절·가격 없음)도 기록
            for cid, _ in skipped_this:
                c = final_by_id.get(cid) or {}
                seen[cid] = {"ts": ts, "status": "excluded", "title": (c.get("title") or "")[:100],
                             "date": date_str, "deal_key": c.get("deal_key", "")}
            save_seen(seen_path, seen, int(cfg.get("seen_limit", 500)))

        have = {d["candidate_id"] for d in final_drafts}
        final_drafts.extend(d for d in ok if d["candidate_id"] not in have)
        for c in candidates:
            if c["id"] not in final_by_id:
                final_by_id[c["id"]] = c

    if dry_run:
        if stats["candidates"] == 0:
            log("최근 범위에 새 쿠팡 특가가 없습니다.")
        return 0

    # 최종 초안도 가격대 순서: 2만 원 이상(main) 먼저 → 중간가 → 미끼
    final_drafts.sort(key=lambda d: BUCKET_ORDER.get(
        (final_by_id.get(d["candidate_id"]) or {}).get("price_bucket", "unknown"), 3))

    if not final_drafts:
        log("이번 실행에는 새 초안이 없습니다. (새 특가 없음 또는 전부 제외)")
        return 0

    md = render_draft_file(date_str, hour_str, final_drafts, final_by_id, final_skipped, stats)
    if not args.no_write:
        out_path = ROOT / "drafts" / f"{date_str}-{hour_str}.md"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
        log(f"저장: {out_path.relative_to(ROOT)} ({len(final_drafts)}건)")

    append_summary(md)

    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "") or os.environ.get("GH_TOKEN", "")
    if repo and token and not args.no_issue:
        try:
            url = create_or_update_issue(token, repo, date_str, final_drafts, final_by_id)
            log(f"이슈: {url}")
        except Exception as e:  # noqa: BLE001
            log(f"이슈 생성/갱신 실패: {type(e).__name__} {e}")
            return 3

    print("\n" + "=" * 70)
    for i, d in enumerate(final_drafts, 1):
        c = final_by_id[d["candidate_id"]]
        tag = BUCKET_LABEL_KO.get(c.get("price_bucket", "unknown"), "")
        print(f"\n[초안 {i}] [{tag}] {d['product_name']} — {c.get('price_display', '')}  ({d['_chars']}자)  "
              f"← {c['source_url']} ({c.get('posted_display')})")
        print("-" * 70)
        print(d["body"])
    return 0


def _neg_ts(s: str | None) -> float:
    """posted_at ISO 문자열을 '최신이 먼저'가 되는 정렬 키로."""
    if not s:
        return 0.0
    try:
        return -datetime.fromisoformat(s).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


if __name__ == "__main__":
    sys.exit(main())
