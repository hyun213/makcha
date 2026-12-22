"""일정 그림 수집 테스트(네트워크를 쓰지 않음)."""
import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
import collect as C  # noqa: E402
import sources as S  # noqa: E402

HEAD = "https://nng-phinf.pstatic.net/a/01-%EA%B3%B5%EC%A7%80%EC%82%AC%ED%95%AD.png?type=w1678"
A, B = "https://nng-phinf.pstatic.net/b/KR.jpg", "https://nng-phinf.pstatic.net/c/kr.jpg"


def para(t):
    return {"@ctype": "paragraph", "nodes": [{"value": t}]}


def pic(u):
    return {"@ctype": "image", "src": u}


class ImageTest(unittest.TestCase):
    def test_naver_skips_common_header(self):
        self.assertEqual(S.naver_img(json.dumps({"c": [pic(HEAD), pic(A)]})), A)

    def test_pairs_names_with_next_image(self):
        doc = [pic(HEAD), para("「가」, 「나」 캐릭터 이벤트 튜닝, 「다」 무기 이벤트 튜닝이 오픈됩니다"),
               para("[가] 캐릭터 이벤트 튜닝"), pic(A), para("5성 「홍길동」 확률 UP!"), para("[다] 무기 이벤트 튜닝"), para(""), pic(B)]
        self.assertEqual(S.naver_named_imgs(json.dumps({"c": doc})), {"가": A, "다": B})

    def test_small_rejects_non_https(self):
        self.assertEqual([S.small(u) for u in ("http://x/a.png", "javascript:1", "", None)], [""] * 4)
        self.assertEqual(S.small(A), A + "?type=w640")

    def test_banner_beats_icon(self):
        def ev(img, rank):
            return S.Event("genshin", "pickup", "「별」 기원", end=S.now() + timedelta(days=3), keys={"별"}, img=img, img_rank=rank)
        base = [ev("https://a/icon.png", 1)]
        C.merge(base, [ev("https://a/banner.jpg", 2)])
        C.merge(base, [ev("https://a/other.png", 1)])
        self.assertEqual((len(base), base[0].img), (1, "https://a/banner.jpg"))

    def test_common_image_is_dropped(self):
        rows = [{"img": "x"}, {"img": "x"}, {"img": "x", "imgIcon": True}, {"img": "y"}, {}]
        C.drop_common_images(rows)
        self.assertEqual(rows, [{}, {}, {}, {"img": "y"}, {}])


if __name__ == "__main__":
    unittest.main()
