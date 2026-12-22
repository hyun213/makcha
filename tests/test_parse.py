"""날짜 해석기 테스트: python -m unittest discover -s tests"""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
from parse import KST, UTC8, Ctx, clean_text, find_maintenance, find_periods, parse_range  # noqa: E402
from sources import nte_rails, rotations  # noqa: E402


def k(*a):
    return datetime(*a, tzinfo=KST)


class RangeTest(unittest.TestCase):
    def setUp(self):
        self.ctx = Ctx(pub=k(2026, 12, 20), vstart=k(2026, 12, 23, 11), vend=k(2027, 2, 3, 6),
                       versions={"7.3": (k(2026, 12, 23, 11), k(2027, 2, 3, 6), False)})

    def test_full_dates(self):
        p = parse_range("2026년 12월 24일 10:00 ~ 2027년 1월 5일 03:59 (KST)", self.ctx)
        self.assertEqual((p.start, p.end), (k(2026, 12, 24, 10), k(2027, 1, 5, 3, 59)))

    def test_year_rollover(self):
        p = parse_range("12월 28일 11:00 ~ 1월 11일 04:59", self.ctx)
        self.assertEqual((p.start.year, p.end), (2026, k(2027, 1, 11, 4, 59)))

    def test_server_time_is_utc8(self):
        p = parse_range("12월 24일 06:00 ~ 12월 30일 05:59 (서버 시간)", self.ctx)
        self.assertEqual(p.end, k(2026, 12, 30, 6, 59))
        self.assertEqual(p.end.utcoffset(), UTC8.utcoffset(None))

    def test_version_number_is_not_a_date(self):
        p = parse_range("7.3 버전 업데이트 후 ~ 2027년 1월 12일 15:59", self.ctx)
        self.assertEqual((p.start, p.end), (k(2026, 12, 23, 11), k(2027, 1, 12, 15, 59)))

    def test_until_version_end(self):
        self.assertEqual(parse_range("12월 24일 10:00 ~ 7.3 버전 종료", self.ctx).end, k(2027, 2, 3, 6))

    def test_korean_clock_and_day_only(self):
        p = parse_range("12월 24일 오전 11시 ~ 1월 7일", self.ctx)
        self.assertEqual((p.start, p.end, p.end_day_only), (k(2026, 12, 24, 11), k(2027, 1, 7, 23, 59), True))

    def test_not_limited(self):
        for t in ("12월 24일 10:00 ~ 상시", "12월 24일 10:00 ~ 별도 안내 시까지", "12월 24일 업데이트 후 영구 개방"):
            self.assertIsNone(parse_range(t, self.ctx), t)

    def test_reversed_range_is_rejected(self):
        self.assertIsNone(parse_range("2027년 1월 5일 10:00 ~ 2026년 12월 24일 10:00", self.ctx))

    def test_notice_body(self):
        text = clean_text("신규 이벤트\n이벤트 기간\n2026년 12 22일 12:00 ~ 2027년 1월 4일 04:59\n보상 안내")
        f = find_periods(text, self.ctx, "제목")
        self.assertEqual([(x.heading, x.period.start, x.period.end) for x in f],
                         [("제목", k(2026, 12, 22, 12), k(2027, 1, 4, 4, 59))])

    def test_maintenance(self):
        s, e = find_maintenance("점검 시간: 12월 23일 06:00 ~ 11:00", self.ctx)
        self.assertEqual((s, e - s), (k(2026, 12, 23, 6), timedelta(hours=5)))

    def test_nte_rails_follow_published_dates(self):
        get = lambda *a: [(e.title[-2:], e.sub, e.start, e.end, e.end_est) for e in nte_rails(k(*a))]  # noqa: E731
        s16 = ("16", "", k(2026, 12, 17, 6), k(2026, 12, 31, 5, 59), False)
        s17 = ("17", "「침묵의 고리」", k(2026, 12, 31, 6), k(2027, 1, 14, 5, 59), False)
        self.assertEqual(get(2026, 12, 23), [s16, s17])
        self.assertEqual(get(2026, 12, 17, 6)[0], s16)
        self.assertEqual(get(2026, 12, 31, 5, 58)[0], s16)
        self.assertEqual(get(2026, 12, 31, 6)[0], s17)
        self.assertEqual(get(2026, 12, 31, 6)[1], ("18", "「봄의 고리」", k(2027, 1, 14, 6), k(2027, 1, 28, 5, 59), False))
        self.assertEqual([x[4] for x in get(2027, 2, 1)], [False, True])      # 공개된 19시즌 다음은 예상값

    def test_rotations_match_official_calendar(self):
        get = lambda g, n, *a: [(e.start, e.end) for e in rotations(g, k(*a)) if e.title == n]  # noqa: E731
        self.assertEqual(get("wuwa", "역경의 탑", 2026, 12, 23), [(k(2026, 12, 7, 5), k(2027, 1, 4, 4, 59)), (k(2027, 1, 4, 5), k(2027, 2, 1, 4, 59))])
        self.assertEqual(get("wuwa", "죽음의 노래와 바닷속 폐허", 2026, 12, 23)[1], (k(2027, 1, 18, 5), k(2027, 2, 15, 4, 59)))
        self.assertEqual(get("genshin", "연월 나선", 2027, 1, 16, 4)[0], (k(2026, 12, 16, 5), k(2027, 1, 16, 4, 59)))
        self.assertEqual(get("genshin", "연월 나선", 2027, 1, 16, 6)[0][0], k(2027, 1, 16, 5))
        self.assertEqual(get("genshin", "현실 속 환상극", 2027, 1, 1, 4)[0][0], k(2026, 12, 1, 5))


if __name__ == "__main__":
    unittest.main()
