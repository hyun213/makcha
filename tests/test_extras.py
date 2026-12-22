"""공방·코드·복각·예측 테스트(네트워크를 쓰지 않음)."""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import extras as X  # noqa: E402
from parse import KST  # noqa: E402


def k(*a):
    return datetime(*a, tzinfo=KST)


PAGE = """<h2>쿠폰 코드</h2><ul>
<li class="code" id="NEWCODE1" data-game="zzz" data-code="NEWCODE1" data-seen="2026-12-11T12:23:43.000Z">
<div class="code-meta">Polychrome ×60, Denny ×6,666, Widget ×2 · 만료일 미표기</div>
<div class="code-src"><span>11일 전 발견</span> · <span>공식 X, 직접 확인</span></div>
<div class="code-warn">일부 플레이어가 이 코드가 작동하지 않는다고 알려 와 확인 중입니다.</div></li>
<li class="code" data-code="JPONLY1" data-seen="2026-12-11T12:23:43.000Z"><span class="badge region">일본 서버 전용</span>
<div class="code-meta">Primogem ×60 · 만료일 미표기</div></li>
<li class="code expired" data-code="LIVEOLD" data-seen="2026-12-11T12:41:30.044Z" data-ends="2026-12-13T16:00:00.000Z">
<div class="code-meta">Astrite ×100 · 만료됨 9일 전</div>
<div class="code-src"><span>11일 전 발견</span> · <span>공식 디스코드</span></div></li>
<li class="code" data-code="BAD&quot;CODE" data-seen=""><div class="code-meta">x</div></li></ul>"""


class BroadcastTest(unittest.TestCase):
    def test_reads_official_notices(self):
        r = X.read_broadcast("원신 | 7.3 버전 특별 방송 예고",
                             "신규 버전 특별 방송이 2026년 12월 4일 21:00(한국 시간)에", k(2026, 12, 2, 13), "u")
        self.assertEqual((r["title"], r["at"]), ("7.3 버전 특별 방송", "2026-12-04T21:00+09:00"))
        r = X.read_broadcast("〈젠레스 존 제로〉 3.4 버전 「긴 나날의 끝자락」 특별 방송 예고 ",
                             "특별 방송이 11월 20일 19:30(KST)에 시작됩니다!", k(2026, 11, 16), "u")
        self.assertEqual((r["title"], r["at"]), ("3.4 버전 특별 방송", "2026-11-20T19:30+09:00"))
        r = X.read_broadcast("<이환> 1.6 버전 프리뷰 특별 방송丨라이브 예고", "2026년 12월 9일 20:30(KST)에 시작됩니다!", k(2026, 12, 3, 18), "u")
        self.assertEqual((r["title"], r["at"]), ("1.6 버전 프리뷰 특별 방송", "2026-12-09T20:30+09:00"))

    def test_year_rollover_and_summaries(self):
        r = X.read_broadcast("3.5 버전 특별 방송 예고", "1월 2일 20:30(KST)에 시작", k(2026, 12, 29), "u")
        self.assertEqual(r["at"], "2027-01-02T20:30+09:00")
        self.assertIsNone(X.read_broadcast("7.3 버전 특별 방송 돌아보기", "12월 4일 21:00", k(2026, 12, 5), "u"))
        self.assertIsNone(X.read_broadcast("특별 방송 예고", "곧 만나요", k(2026, 12, 5), "u"))

    def test_estimate_then_announcement(self):
        cfg = {"lead": 14, "usual": "20:30", "last": {"at": "2026-12-09T20:30:00+09:00"}}
        ends = ["2026-12-23T07:00+09:00", "2027-02-03T07:00+09:00"]
        plan = lambda found, t: X.plan_broadcast(cfg, found, {}, ends, t)  # noqa: E731
        self.assertEqual(plan([], k(2026, 12, 23, 1))["next"], {"day": "2027-01-20", "usual": "20:30", "est": True})
        self.assertNotIn("next", plan([], k(2027, 1, 21)))
        new = {"title": "1.7", "at": "2027-01-19T20:30+09:00", "url": "u"}
        self.assertEqual(plan([new], k(2027, 1, 15))["next"], new)
        self.assertEqual(plan([new], k(2027, 1, 19, 21))["last"], new)


class CodeTest(unittest.TestCase):
    def test_parse_and_match_to_broadcast(self):
        codes = X.parse_codes(PAGE)
        self.assertEqual([c["code"] for c in codes], ["NEWCODE1", "LIVEOLD"])
        self.assertEqual(codes[0]["reward"], "폴리크롬 60, 데니 6,666 외 1종")
        self.assertTrue(codes[0]["doubt"])
        ok, live = X.tidy_codes("zzz", codes, {"at": "2026-12-11T20:00:00+09:00"}, k(2026, 12, 23), {})
        self.assertEqual([(c["code"], c.get("live")) for c in ok], [("NEWCODE1", True)])
        self.assertEqual([(c["code"], c.get("expired")) for c in live], [("NEWCODE1", None), ("LIVEOLD", True)])

    def test_known_end_expires_code(self):
        ok, _ = X.tidy_codes("zzz", X.parse_codes(PAGE), None, k(2026, 12, 23), {"NEWCODE1": "2026-12-22T00:00:00+09:00"})
        self.assertEqual(ok, [])


class PickupTest(unittest.TestCase):
    def ev(self, name, start, game="genshin", title=""):
        return {"game": game, "cat": "pickup", "kind": "캐릭터", "name": name, "title": title or name, "start": start,
                "end": (datetime.fromisoformat(start) + timedelta(days=20)).isoformat()}

    def test_rerun_tags(self):
        a = self.ev("아나스타샤", "2026-12-16T08:00+09:00")
        b = self.ev("종려", "2026-12-16T08:00+09:00")
        c = self.ev("처음보는이름", "2026-12-16T08:00+09:00")
        debut = X.mark_reruns([a, b, c], {})
        self.assertEqual((a["tags"], b["tags"], c.get("tags")), ({"아나스타샤": "신규"}, {"종려": "복각"}, None))
        later = [self.ev(n, "2027-06-16T08:00+09:00") for n in ("아나스타샤", "처음보는이름")]
        X.mark_reruns(later, {"debut": debut})
        self.assertEqual([list(e["tags"].values()) for e in later], [["복각"], ["복각"]])

    def test_forecast_gives_way_to_real_pickup(self):
        t = k(2026, 12, 23)
        has = lambda evs, t: any(r["name"] == "종려" for r in X.forecast(evs, t))  # noqa: E731
        self.assertTrue(has([], t))
        self.assertFalse(has([self.ev("평말, 종려", "2027-01-27T08:00+09:00")], t))
        self.assertFalse(has([], k(2027, 3, 1)))


if __name__ == "__main__":
    unittest.main()
