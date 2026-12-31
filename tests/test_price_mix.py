#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""가격대 믹스 규칙 단위 테스트 (표준 라이브러리 unittest, 네트워크·Gemini 불필요).

실행: python3 -m unittest tests/test_price_mix.py -v   (projects/coupang-hotdeal-factory 에서)
"""
from __future__ import annotations

import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fetch_hotdeals", ROOT / "fetch_hotdeals.py")
fh = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(fh)

MIX = fh.price_mix_cfg({})          # 기본값: main 6 · mid 2 · bait 2 · bait_hard 3
DRAFT_COUNT = 10
CAND_LIMIT = 14


def make_cand(i: int, price: int) -> dict:
    c = {
        "id": f"c{i}",
        "title": f"테스트상품{i} {price:,}원",
        "product_name": f"테스트상품{i}",
        "price_display": f"{price:,}원",
        "price_krw": price,
        "delivery": "무료배송",
        "discount": "",
        "excerpt": "",
        "community": "테스트",
        "source_group": "arca",
        "source_label": "아카라이브 핫딜",
        "source_url": f"https://example.com/hotdeal/{i}",
        "posted_display": "2026-12-31 12:00 KST",
        "posted_at": f"2026-12-31T12:{i % 60:02d}:00+09:00",
    }
    c["price_num"] = fh.extract_price_num(c)
    c["price_bucket"] = fh.price_bucket(c["price_num"], MIX)
    return c


def make_drafts(cands: list[dict]) -> list[dict]:
    return [{
        "candidate_id": c["id"],
        "product_name": c["product_name"],
        "price_line": c["price_display"],
        "point_line": "단품 구성으로 한번 볼 만해요",
    } for c in cands]


def count_buckets(items: list[dict], by_id: dict[str, dict]) -> dict[str, int]:
    return fh.bucket_counts(items, by_id)


class TestBucketHelpers(unittest.TestCase):
    def test_price_bucket_boundaries(self):
        self.assertEqual(fh.price_bucket(10000, MIX), "bait")   # 1만 원 이하 = 미끼
        self.assertEqual(fh.price_bucket(2880, MIX), "bait")
        self.assertEqual(fh.price_bucket(10001, MIX), "mid")
        self.assertEqual(fh.price_bucket(19999, MIX), "mid")
        self.assertEqual(fh.price_bucket(20000, MIX), "main")   # 2만 원 이상 = 본 게임
        self.assertEqual(fh.price_bucket(176000, MIX), "main")
        self.assertEqual(fh.price_bucket(None, MIX), "unknown")

    def test_extract_price_num(self):
        self.assertEqual(fh.extract_price_num({"price_krw": 3890}), 3890)
        self.assertEqual(fh.extract_price_num({"price_display": "176,000원"}), 176000)
        self.assertEqual(fh.extract_price_num({"price_display": "2.5만"}), 25000)
        self.assertEqual(fh.extract_price_num({"price_display": "", "title": "특가 29,900원"}), 29900)
        self.assertIsNone(fh.extract_price_num({"price_display": ""}))

    def test_default_mix_limits_for_10(self):
        self.assertEqual(fh._mix_limits(MIX, 10), (6, 2, 2, 3))
        main_t, mid_t, bait_t, bait_hard = fh._mix_limits(MIX, 5)
        self.assertEqual((main_t + mid_t + bait_t), 5)
        self.assertLessEqual(bait_hard, 2)


class TestPickMixedCandidates(unittest.TestCase):
    def test_full_pool_6_2_2_order(self):
        # main 8 · mid 4 · bait 8, 최신순 섞임
        cands = ([make_cand(i, 25000 + i * 1000) for i in range(8)]
                 + [make_cand(100 + i, 12000 + i * 500) for i in range(4)]
                 + [make_cand(200 + i, 3000 + i * 500) for i in range(8)])
        picked = fh.pick_mixed_candidates(cands, CAND_LIMIT, DRAFT_COUNT, MIX)
        self.assertEqual(len(picked), CAND_LIMIT)
        core = picked[:DRAFT_COUNT]
        buckets = [c["price_bucket"] for c in core]
        self.assertEqual(buckets.count("main"), 6)
        self.assertEqual(buckets.count("mid"), 2)
        self.assertEqual(buckets.count("bait"), 2)
        # 앞 6건은 모두 main (2만 원 이상 우선)
        self.assertTrue(all(c["price_bucket"] == "main" for c in core[:6]))
        self.assertLessEqual(sum(1 for c in picked if c["price_bucket"] == "bait"), 3)

    def test_only_cheap_candidates_capped_at_3(self):
        cands = [make_cand(i, 2880 + i * 100) for i in range(8)]
        picked = fh.pick_mixed_candidates(cands, CAND_LIMIT, DRAFT_COUNT, MIX)
        self.assertEqual(len(picked), 3)          # 미끼 절대 상한 3건
        self.assertTrue(all(c["price_bucket"] == "bait" for c in picked))

    def test_main_shortage_filled_by_mid_then_bait_capped(self):
        cands = ([make_cand(i, 30000) for i in range(2)]
                 + [make_cand(100 + i, 13000) for i in range(2)]
                 + [make_cand(200 + i, 4000) for i in range(6)])
        picked = fh.pick_mixed_candidates(cands, CAND_LIMIT, DRAFT_COUNT, MIX)
        counts = {b: sum(1 for c in picked if c["price_bucket"] == b) for b in ("main", "mid", "bait")}
        self.assertEqual(counts["main"], 2)
        self.assertEqual(counts["mid"], 2)
        self.assertEqual(counts["bait"], 3)      # 2건 목표 → 빈자리 1건만 추가, 3건 상한
        self.assertEqual(len(picked), 7)

    def test_have_counts_reduce_remaining_quotas(self):
        cands = ([make_cand(i, 30000) for i in range(8)]
                 + [make_cand(100 + i, 13000) for i in range(2)]
                 + [make_cand(200 + i, 4000) for i in range(4)])
        have = {"main": 4, "mid": 2, "bait": 2}   # 이미 8건 뽑힘 → 2자리 남음
        picked = fh.pick_mixed_candidates(cands, CAND_LIMIT, DRAFT_COUNT, MIX, have=have)
        self.assertEqual(sum(1 for c in picked[:2] if c["price_bucket"] == "main"), 2)
        self.assertEqual(sum(1 for c in picked if c["price_bucket"] == "bait"), 0)  # 미끼 몫 소진

    def test_disabled_mix_falls_back_to_recency_limit(self):
        cands = [make_cand(i, 3000 + i) for i in range(20)]
        mix = dict(MIX, enabled=False)
        picked = fh.pick_mixed_candidates(cands, CAND_LIMIT, DRAFT_COUNT, mix)
        self.assertEqual([c["id"] for c in picked], [c["id"] for c in cands[:CAND_LIMIT]])


class TestSelectMixedDrafts(unittest.TestCase):
    def _ok(self, cands: list[dict]) -> tuple[list[dict], dict[str, dict]]:
        by_id = {c["id"]: c for c in cands}
        return make_drafts(cands), by_id

    def test_gemini_overpicks_cheap_gets_capped(self):
        cands = [make_cand(i, 3000 + i * 200) for i in range(10)]   # 전부 미끼
        drafts, by_id = self._ok(cands)
        chosen = fh.select_mixed_drafts(drafts, by_id, DRAFT_COUNT, MIX)
        self.assertEqual(len(chosen), 3)
        self.assertTrue(all(by_id[d["candidate_id"]]["price_bucket"] == "bait" for d in chosen))

    def test_balanced_10_sorted_main_first(self):
        # main 4건뿐 → mid 2건으로 부족분 → 미끼는 목표 2 + 빈자리 1 = 상한 3건, 합계 9건
        cands = [make_cand(i, 3500) for i in range(4)] + \
                [make_cand(10 + i, 15000) for i in range(2)] + \
                [make_cand(20 + i, 29900 + i * 1000) for i in range(4)]
        drafts, by_id = self._ok(cands)
        chosen = fh.select_mixed_drafts(drafts, by_id, DRAFT_COUNT, MIX)
        buckets = [by_id[d["candidate_id"]]["price_bucket"] for d in chosen]
        self.assertEqual(buckets, ["main"] * 4 + ["mid"] * 2 + ["bait"] * 3)
        self.assertEqual(len(chosen), 9)

    def test_main_only_uses_spillover_to_fill_10(self):
        cands = [make_cand(i, 25000 + i * 500) for i in range(10)]
        drafts, by_id = self._ok(cands)
        chosen = fh.select_mixed_drafts(drafts, by_id, DRAFT_COUNT, MIX)
        self.assertEqual(len(chosen), 10)
        self.assertTrue(all(by_id[d["candidate_id"]]["price_bucket"] == "main" for d in chosen))

    def test_have_quota_left(self):
        cands = [make_cand(i, 25000 + i * 500) for i in range(8)]
        drafts, by_id = self._ok(cands)
        chosen = fh.select_mixed_drafts(drafts, by_id, DRAFT_COUNT, MIX,
                                        have={"main": 6, "mid": 2, "bait": 1})
        self.assertEqual(len(chosen), 1)          # 10 - 9 = 1자리만 남음 → main 1건
        self.assertEqual(by_id[chosen[0]["candidate_id"]]["price_bucket"], "main")

    def test_disabled_mix_takes_in_order(self):
        cands = [make_cand(i, 3000 + i) for i in range(15)]
        drafts, by_id = self._ok(cands)
        mix = dict(MIX, enabled=False)
        chosen = fh.select_mixed_drafts(drafts, by_id, DRAFT_COUNT, mix)
        self.assertEqual(len(chosen), 10)
        self.assertEqual([d["candidate_id"] for d in chosen], [f"c{i}" for i in range(10)])


class TestValidateAndRender(unittest.TestCase):
    def test_validate_then_select_end_to_end(self):
        """Gemini 가 후보 전부(14건)에 대해 초안을 냈을 때: 검증 통과 → 믹스 선택 → 10건 (6·2·2)."""
        cands = ([make_cand(i, 22000 + i * 3000) for i in range(8)]     # main 8
                 + [make_cand(50 + i, 11000 + i * 1000) for i in range(4)]  # mid 4
                 + [make_cand(100 + i, 2500 + i * 500) for i in range(8)])  # bait 8
        cands.sort(key=lambda c: c["posted_at"], reverse=True)
        picked = fh.pick_mixed_candidates(cands, CAND_LIMIT, DRAFT_COUNT, MIX)
        by_id = {c["id"]: c for c in picked}
        drafts = make_drafts(picked)
        cfg = {"max_body_chars": 900, "claim_words": []}
        ok_all, rejected = fh.validate_drafts(cfg, by_id, drafts)
        self.assertEqual(rejected, [])
        chosen = fh.select_mixed_drafts(ok_all, by_id, DRAFT_COUNT, MIX)
        counts = count_buckets(chosen, by_id)
        self.assertEqual(len(chosen), 10)
        self.assertEqual(counts["main"], 6)
        self.assertEqual(counts["mid"], 2)
        self.assertEqual(counts["bait"], 2)
        # 정렬: main 이 앞, bait 이 뒤
        buckets = [by_id[d["candidate_id"]]["price_bucket"] for d in chosen]
        self.assertEqual(buckets, sorted(buckets, key=lambda b: fh.BUCKET_ORDER[b]))

    def test_render_has_bucket_tags_and_issue_header(self):
        cands = [make_cand(1, 29900), make_cand(2, 3500)]
        by_id = {c["id"]: c for c in cands}
        drafts = make_drafts(cands)
        ok_all, _ = fh.validate_drafts({"max_body_chars": 900, "claim_words": []}, by_id, drafts)
        for d in ok_all:
            c = by_id[d["candidate_id"]]
            d["body"] = fh.compose_body(c, d)
            d["_chars"] = len(d["body"])
        stats = {"collected": 2, "candidates": 2, "model": "test", "window_hours": 24}
        md = fh.render_draft_file("2026-12-31", "13", ok_all, by_id, [], stats)
        self.assertIn("## 1. [본 게임 · 2만 원 이상] 테스트상품1 — 29,900원", md)
        self.assertIn("## 2. [미끼 · 1만 원 이하] 테스트상품2 — 3,500원", md)
        self.assertIn("가격대: 본 게임 · 2만 원 이상", md)
        self.assertIn("\"price_bucket\": \"main\"", md)
        issue = fh.render_issue_body("2026-12-31", ok_all, by_id)
        self.assertIn("최종 게시할 **5건(미끼 1 + 2만 원 이상 4)**", issue)


if __name__ == "__main__":
    unittest.main()
