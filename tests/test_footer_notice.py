#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""하단 공정위 고지 푸터 단위 테스트 — 표준 라이브러리 unittest, 네트워크 불필요.

확인:
  · 푸터에 '종료·품절로 보드에서 내려간 특가 N건' 문구·요소(closedCount)가 없다.
  · 필수 공정위 고지 2줄은 그대로 남아 있다.
  · 종료·품절 특가를 보드 노출 목록에서 빼는 로직(status === 'active' 필터)은 유지된다.

실행: python3 -m unittest tests/test_footer_notice.py -v   (projects/coupang-hotdeal-factory 에서)
"""
from __future__ import annotations

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
APP = (ROOT / "web" / "app.js").read_text(encoding="utf-8")


class TestFooterNotice(unittest.TestCase):
    def test_removed_line_is_gone(self):
        self.assertNotIn("내려간 특가", HTML)
        self.assertNotIn("내려간 특가", APP)
        self.assertNotIn("closedCount", HTML)
        self.assertNotIn("closedCount", APP)

    def test_required_ftc_notices_kept(self):
        self.assertIn("이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.", HTML)
        self.assertIn("가격·재고·배송 조건은 구매 전에 꼭 다시 확인하세요.", HTML)

    def test_closed_deals_still_filtered_out(self):
        # 보드가 그리는 목록은 active + 제휴 링크 있는 특가만
        self.assertIn("d && d.status === 'active' && safeUrl(d.partners_url)", APP)


if __name__ == "__main__":
    unittest.main()
