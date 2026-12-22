"""수집원이 끊겼을 때의 동작 테스트(네트워크를 쓰지 않음)."""
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import collect as C  # noqa: E402
import sources as S  # noqa: E402

G = {"id": "genshin", "name": "원신"}
T = S.now().replace(microsecond=0, second=0)


def ev(cat, name, days=5):
    return S.Event("genshin", cat, name, start=T - timedelta(days=1), end=T + timedelta(days=days), keys={name})


FULL = [ev("version", "7.3 버전", 20), ev("event", "「눈길」"), ev("pickup", "「별빛」 기원", 9)]


def ok(*events, missed=0):
    def f():
        S.MISSED.n += missed
        return S.Batch(events=[S.Event(**vars(e)) for e in events])
    return f


def down():
    raise RuntimeError("연결 실패")


def run(stages, prev=None):
    with mock.patch.dict(C.PIPELINE, {"genshin": stages}), mock.patch.object(S, "ROTATIONS", []):
        return C.run_game(G, prev or {})


def titles(r):
    return sorted(e["title"] for e in r["events"])


class FallbackTest(unittest.TestCase):
    def test_stops_when_complete(self):
        r = run([(1, "가", ok(*FULL)), (2, "나", down)])
        self.assertEqual([t["stage"] for t in r["status"]["tried"]], [1])

    def test_next_stage_fills_gap(self):
        r = run([(1, "가", ok(FULL[1])), (3, "나", ok(*FULL))])
        self.assertEqual(len(r["events"]), 3)
        self.assertEqual({e["title"]: e["stage"] for e in r["events"]}["「눈길」"], 1)     # 앞 단계 값이 우선

    def test_next_stage_after_failure(self):
        r = run([(1, "가", down), (2, "나", down), (3, "다", ok(*FULL))])
        self.assertTrue(r["status"]["ok"])
        self.assertEqual(len(r["events"]), 3)

    def test_total_failure_keeps_previous(self):
        first = run([(1, "가", ok(*FULL))])
        prev = {"events": first["events"], "status": {"genshin": first["status"]}}
        r = run([(1, "가", down), (4, "라", down)], prev)
        self.assertFalse(r["status"]["ok"])
        self.assertEqual(r["events"], first["events"])
        self.assertEqual(r["status"]["lastSuccess"], first["status"]["lastSuccess"])

    def test_partial_failure_keeps_only_that_source(self):
        first = run([(1, "가", ok(FULL[1])), (3, "나", ok(FULL[0], FULL[2]))])
        r = run([(1, "가", ok(FULL[1])), (3, "나", down)], {"events": first["events"]})
        self.assertEqual(titles(r), titles(first))

    def test_backup_pickup_does_not_duplicate_kept_one(self):
        first = run([(1, "가", ok(*FULL[:2], ev("pickup", "아나스타샤 캐릭터 픽업", 9)))])
        backup = ev("pickup", "7.3 버전 이벤트 기원 알림 제1회", 9)
        backup.sub = "아나스타샤"
        other = ev("pickup", "7.3 버전 이벤트 기원 알림 제2회", 9)
        other.sub = "다니카"
        r = run([(1, "가", down), (4, "라", ok(*FULL[:2], backup, other))], {"events": first["events"]})
        self.assertIn("아나스타샤 캐릭터 픽업", titles(r))
        self.assertNotIn(backup.title, titles(r))
        self.assertIn(other.title, titles(r))

    def test_missing_documents_keep_previous(self):
        first = run([(1, "가", ok(*FULL))])
        r = run([(1, "가", ok(*FULL[:2], missed=1))], {"events": first["events"]})
        self.assertEqual(titles(r), titles(first))
        self.assertEqual(r["status"]["tried"][0]["missed"], 1)

    def test_withdrawn_event_disappears(self):
        first = run([(1, "가", ok(*FULL, ev("event", "「취소됨」")))])
        r = run([(1, "가", ok(*FULL))], {"events": first["events"]})
        self.assertNotIn("「취소됨」", titles(r))

    def test_rotation_fills_only_missing_rounds(self):
        t = S.now()
        cur, nxt = S.rotations("zzz", t)[:2]
        self.assertTrue(cur.start <= t < cur.end and nxt.start > t)
        cur.src = (1, "가")
        rows = C.add_rotations("zzz", [C.to_json(cur)])
        self.assertEqual(sum(r["title"] == cur.title for r in rows), 2)
        self.assertEqual(rows[0]["source"], "가")

    def test_official_agent_and_engine_stay_apart(self):
        a = ev("pickup", "태양 에이전트 픽업"), ev("pickup", "숨결 W-엔진 픽업")
        o = ev("pickup", "태양 에이전트 픽업"), ev("pickup", "흑염 W-엔진 픽업")
        for x in o:
            x.keys = x.keys | {"official"}
        base = list(a)
        C.merge(base, list(o))
        self.assertEqual([x.title for x in base], ["태양 에이전트 픽업", "흑염 W-엔진 픽업"])

    def test_start_during_maintenance_moves_to_its_end(self):
        v, p, e = ev("version", "7.3 버전", 20), ev("pickup", "별 픽업"), ev("endgame", "나선")
        p.start = e.start = v.start - timedelta(hours=4)
        C.after_maintenance([v, p, e])
        self.assertEqual((p.start, e.start), (v.start, v.start - timedelta(hours=4)))

    def test_pickup_names(self):
        def f(title, sub="", game="wuwa"):
            r = C.show_name({"cat": "pickup", "game": game, "title": title, "sub": sub, "end": None})
            return r.get("name"), r.get("kind")
        self.assertEqual(f("「핏빛에 빠져든 밤」 캐릭터 이벤트 튜닝", "안나"), ("안나", "캐릭터"))
        self.assertEqual(f("「악몽의 욕망」 무기 이벤트 튜닝"), ("악몽의 욕망", "무기"))
        self.assertEqual(f("「일로이」 한정 보드 (복각)"), ("일로이", "캐릭터"))
        self.assertEqual(f("다니카 캐릭터 픽업"), ("다니카", "캐릭터"))
        self.assertEqual(f("블라인드 박스 「캠핑 여행기」"), (None, None))


if __name__ == "__main__":
    unittest.main()
