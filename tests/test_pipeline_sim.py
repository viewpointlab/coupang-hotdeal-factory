#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main() 통합 흐름 시뮬레이션 — 수집·Gemini 호출만 가짜로 바꿔 10건 가격대 믹스가 실제로 도는지 확인.

실행: python3 -m unittest tests/test_pipeline_sim.py -v   (projects/coupang-hotdeal-factory 에서)
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import pathlib
import re
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fetch_hotdeals", ROOT / "fetch_hotdeals.py")
fh = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(fh)


def fake_candidate(i: int, price: int) -> dict:
    title = f"시뮬상품{i} {price:,}원"
    return {
        "id": f"sim:{i}",
        "source_group": "sim",           # ENRICHERS 에 없음 → 상세 요청 없이 통과
        "source_label": "시뮬레이션",
        "community": "시뮬",
        "title": title,
        "product_name": f"시뮬상품{i}",
        "price_display": f"{price:,}원",
        "price_krw": price,
        "delivery": "무료배송",
        "discount": "",
        "excerpt": "",
        "sold_out": False,
        "source_url": f"https://example.com/sim/{i}",
        "posted_at": f"2026-12-31T12:{i % 60:02d}:00+09:00",
        "posted_display": "2026-12-31 12:00 KST",
    }


class TestMainPipeline(unittest.TestCase):
    def _run(self, pool: list[dict]):
        pool_by_id = {c["id"]: c for c in pool}
        captured: dict = {}

        def fake_collect(cfg, now, window_hours):
            return dict(pool_by_id) if window_hours == 24 else {}

        def fake_gemini(api_key, models, system_text, user_text, schema, **kw):
            captured["prompt"] = user_text
            captured["system"] = system_text
            drafts = []
            for cid in re.findall(r"^id: (.+)$", user_text, re.M):
                c = pool_by_id[cid]
                drafts.append({
                    "candidate_id": cid,
                    "product_name": c["product_name"],
                    "price_line": c["price_display"],
                    "point_line": "단품 구성으로 한번 볼 만해요",
                })
            return {"drafts": drafts, "skipped": []}, "sim-model"

        env = {"GEMINI_API_KEY": "test-key", "DRAFT_LIMIT": "", "DRY_RUN": ""}
        out = io.StringIO()
        with mock.patch.object(fh, "collect_all", side_effect=fake_collect), \
                mock.patch.object(fh, "call_gemini", side_effect=fake_gemini), \
                mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(out):
                rc = fh.main(["--no-write", "--no-state", "--no-issue"])
        return rc, out.getvalue(), captured

    def test_ten_drafts_balanced_and_main_first(self):
        # main 8 · mid 4 · bait 8 (최신순 섞어서)
        pool = ([fake_candidate(i, 25000 + i * 2000) for i in range(8)]
                + [fake_candidate(100 + i, 12000 + i * 500) for i in range(4)]
                + [fake_candidate(200 + i, 3000 + i * 300) for i in range(8)])
        pool.sort(key=lambda c: c["posted_at"], reverse=True)
        rc, out, captured = self._run(pool)
        self.assertEqual(rc, 0)
        # Gemini 에 보낸 후보는 14건(10건 + 예비 4건)
        sent_ids = re.findall(r"^id: (.+)$", captured["prompt"], re.M)
        self.assertEqual(len(sent_ids), 14)
        # 프롬프트에 가격대 표기가 들어간다
        self.assertIn("price_bucket: main", captured["prompt"])
        # 최종 출력 초안 10건: 2만 원 이상 6 · 중간가 2 · 미끼 2, main 이 앞에
        lines = [ln for ln in out.splitlines() if ln.startswith("[초안 ")]
        self.assertEqual(len(lines), 10)
        prices = [int(re.search(r"— ([\d,]+)원", ln).group(1).replace(",", "")) for ln in lines]
        self.assertEqual(sum(1 for p in prices if p >= 20000), 6)
        self.assertEqual(sum(1 for p in prices if 10000 < p < 20000), 2)
        self.assertEqual(sum(1 for p in prices if p <= 10000), 2)
        self.assertTrue(all(p >= 20000 for p in prices[:6]))   # 2만 원 이상 먼저

    def test_cheap_only_round_is_capped(self):
        pool = [fake_candidate(i, 2500 + i * 300) for i in range(10)]   # 전부 1만 원 이하
        rc, out, _ = self._run(pool)
        self.assertEqual(rc, 0)
        lines = [ln for ln in out.splitlines() if ln.startswith("[초안 ")]
        self.assertEqual(len(lines), 3)          # 미끼 절대 상한 3건 — 10건을 억지로 채우지 않음

    def test_no_main_candidates_fill_with_mid_then_limited_bait(self):
        pool = ([fake_candidate(10 + i, 11000 + i * 1000) for i in range(6)]    # mid 6
                + [fake_candidate(100 + i, 3000 + i * 500) for i in range(8)])  # bait 8
        rc, out, _ = self._run(pool)
        self.assertEqual(rc, 0)
        lines = [ln for ln in out.splitlines() if ln.startswith("[초안 ")]
        prices = [int(re.search(r"— ([\d,]+)원", ln).group(1).replace(",", "")) for ln in lines]
        self.assertEqual(len(lines), 9)          # mid 6 + bait 3(상한)
        self.assertEqual(sum(1 for p in prices if p <= 10000), 3)


if __name__ == "__main__":
    unittest.main()
