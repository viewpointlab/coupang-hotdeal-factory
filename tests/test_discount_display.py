#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""할인 표시(원가·할인율) 계산 단위 테스트 — 표준 라이브러리 unittest, 네트워크 불필요.

실행: python3 -m unittest tests/test_discount_display.py -v   (projects/coupang-hotdeal-factory 에서)
"""
from __future__ import annotations

import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_site", ROOT / "build_site.py")
bs = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(bs)


class TestPctDiscount(unittest.TestCase):
    def test_verified_deals(self):
        # 2026-12-31 링크 발급 시점에 확인한 원가 → 판매가 (round((원가-판매가)/원가*100))
        cases = [
            (26500, 18960, 28),
            (9920, 4400, 56),
            (7960, 3980, 50),
            (7820, 3980, 49),
            (24000, 3890, 84),
            (6510, 3820, 41),
        ]
        for orig, sale, want in cases:
            self.assertEqual(bs.pct_discount(orig, sale), want, (orig, sale))

    def test_no_fake_discount(self):
        self.assertIsNone(bs.pct_discount(10000, 10000))   # 정가 = 판매가 → 0% (표시 안 함)
        self.assertIsNone(bs.pct_discount(3000, 4400))     # 원가가 판매가보다 작으면 표시 안 함
        self.assertIsNone(bs.pct_discount(None, 4400))     # 원가 없음
        self.assertIsNone(bs.pct_discount(9920, None))     # 판매가 없음

    def test_parse_original_price(self):
        self.assertEqual(bs.parse_price_krw("26,500원"), 26500)
        self.assertEqual(bs.parse_price_krw("24,000원"), 24000)
        self.assertIsNone(bs.parse_price_krw(""))

    def test_normalise_sets_fields(self):
        raw = {
            "id": "moeum:264735",
            "product_name": "청정원 직화짜장 분말 80g 4개",
            "price_display": "4,400원",
            "original_price": "9,920원",
            "posted_display": "2026-12-31 12:24 KST",
            "price_bucket": "bait",
        }
        deal = bs.normalise(raw, {})
        self.assertEqual(deal["price_krw"], 4400)
        self.assertEqual(deal["original_price_krw"], 9920)
        self.assertEqual(deal["original_price_display"], "9,920원")
        self.assertEqual(deal["discount_pct"], 56)

    def test_normalise_without_original_price(self):
        raw = {
            "id": "moeum:264746",
            "product_name": "쿠팡·쿠팡이츠 기프트카드 10,000원",
            "price_display": "10,000원",
            "posted_display": "2026-12-31 10:00 KST",
            "price_bucket": "bait",
        }
        deal = bs.normalise(raw, {})
        self.assertIsNone(deal["original_price_krw"])
        self.assertEqual(deal["original_price_display"], "")
        self.assertIsNone(deal["discount_pct"])

    def test_public_view_has_discount_fields(self):
        for key in ("original_price_krw", "original_price_display", "discount_pct"):
            self.assertIn(key, bs.PUBLIC_DEAL_FIELDS)
        for key in ("source_url", "id", "draft", "source_label"):
            self.assertNotIn(key, bs.PUBLIC_DEAL_FIELDS)


if __name__ == "__main__":
    unittest.main()
