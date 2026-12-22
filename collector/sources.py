"""게임별 수집원. 각 함수는 Batch를 돌려주고, 실행 순서와 폴백은 collect.py가 결정한다."""
from __future__ import annotations

import html
import json
import re
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

from parse import (KST, UTC8, Ctx, clean_text, featured, find_maintenance, find_periods,
                   html_to_text, naver_to_text, norm, parse_range, tidy_title)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
LOOKBACK = timedelta(days=75)


@dataclass
class Event:
    game: str
    cat: str                       # event | pickup | endgame | pass | version
    title: str
    sub: str = ""
    start: datetime | None = None
    end: datetime | None = None
    end_est: bool = False          # 공지에 종료 시각이 없어 버전 주기로 계산한 값
    day_only: bool = False         # 날짜만 공개됨
    url: str = ""
    img: str = ""
    img_rank: int = 0              # 2 공식 배너, 1 캐릭터 아이콘, 0 없음
    keys: set = field(default_factory=set)   # 다른 수집원과 짝지을 때 쓰는 이름들


@dataclass
class Batch:
    events: list[Event] = field(default_factory=list)
    undated: list[Event] = field(default_factory=list)      # 이름은 있으나 기간이 빈 항목
    issues: list[dict] = field(default_factory=list)        # 자동으로 읽지 못한 공지
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------- 통신

def fetch(url: str, timeout: int = 20) -> str:
    err: Exception | None = None
    for _ in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001 - 한 번 더 시도한 뒤 호출자에게 전달
            err = e
    raise RuntimeError(f"{url.split('?')[0]}: {err}")


def fetch_json(url: str):
    return json.loads(fetch(url))


MISSED = threading.local()      # 게임마다 한 스레드에서 수집하므로, 이 스레드에서 받지 못한 문서 수를 센다


def fetch_many(urls: dict) -> dict:
    """여러 주소를 동시에 받는다. 실패한 항목은 결과에서 빠진다(전부 실패하면 예외)."""
    out, errors = {}, []

    def one(kv):
        try:
            return kv[0], fetch(kv[1]), None
        except Exception as e:  # noqa: BLE001
            return kv[0], None, e

    with ThreadPoolExecutor(6) as ex:
        for k, body, err in ex.map(one, urls.items()):
            if err is None:
                out[k] = body
            else:
                errors.append(err)
    if urls and not out:
        raise errors[0]
    MISSED.n = getattr(MISSED, "n", 0) + len(errors)
    return out


def first_img(src: str) -> str:
    """공지 본문의 첫 그림 주소."""
    m = re.search(r"<img[^>]+src=[\"'](https://[^\"']+)", html.unescape(src or ""))
    return m.group(1) if m else ""


def small(url: str) -> str:
    """서버가 축소판을 제공하면 그 주소로 바꾼다."""
    if not (url or "").startswith("https://"):
        return ""
    if "pstatic.net" in url:
        return url.split("?")[0] + "?type=w640"
    if "fastcdn.hoyoverse.com" in url or "act-webstatic.hoyoverse.com" in url:
        return url.split("?")[0] + "?x-oss-process=image/resize,w_480"
    return url


APPSTORE = "https://itunes.apple.com/lookup?country=kr&id="


def app_art(games: list[dict]) -> dict:
    """앱스토어의 공식 아이콘과 소개 이미지. 배너가 없는 일정의 배경으로 쓴다."""
    ids = {g["appId"]: g["id"] for g in games if g.get("appId")}
    size = lambda u, n: re.sub(r"/[^/]+$", f"/{n}x{n}bb.jpg", u)  # noqa: E731
    out = {}
    for r in fetch_json(APPSTORE + ",".join(map(str, ids)))["results"]:
        out[ids[r["trackId"]]] = {"icon": size(r["artworkUrl512"], 128),
                                  "shots": [size(u, 640) for u in (r.get("screenshotUrls") or r.get("ipadScreenshotUrls") or [])]}
    return out


def now() -> datetime:
    return datetime.now(timezone.utc)


def ts(v) -> datetime | None:
    return datetime.fromtimestamp(int(v), timezone.utc) if v and int(v) > 0 else None


# ---------------------------------------------------------------- 분류 규칙

ENDGAME = re.compile(r"연월 나선|나선 비경|환상극|지맥 제압전|시유 방어전|강습전|섬멸전|임계 시뮬|"
                     r"역경의 탑|폐허|종말 매트릭스|전쟁의 메아리|경계의 회상|유영의 회상|의 회상|심연|차원의 유적|브레인스토밍|"
                     r"뫼비우스 회랑|궤도 너머(?!의)")
PASS = re.compile(r"기행」|유물 기행|시즌 패스|탐정의 지령|통행증|리두 펀드|프로밀리아 패스")
PICKUP = re.compile(r"기원|튜닝|헤드헌팅|변조|관측|한정 공연|한정 독백|한정 보드|S급 캐릭터|S급 아크|"
                    r"축원|별세계 보물|재구축 신청|무기고 신청|블라인드 박스|별을 줍는 밤")
SKIP = re.compile(r"제재|공모전|창작 대회|당첨|패키지|충전 센터|홈페이지 충전|점검|사전 다운로드|굿즈|콜라보\]|"
                  r"규칙 설명|보상 규칙|FAQ|(?<!「)코스튬|판매|수정 안내|알려진 이슈|확률 상세|신규 버전 가이드|상점|탈것|구매|가입|초심자|"
                  r"스튜디오 편지|환영 선물|특별 감사|감사 인사|수련의 방|Discord|\[이벤트 오픈\]|차\]$|복귀|귀환:|기간 한정 채널")


def classify(title: str, body: str = "") -> str:
    if ENDGAME.search(title):
        return "endgame"
    if PASS.search(title):
        return "pass"
    if PICKUP.search(title):
        return "pickup"
    return "event"


def events_from_text(game: str, title: str, text: str, ctx: Ctx, url: str,
                     heading_re: re.Pattern | None = None, img: str = "") -> list[Event]:
    out = []
    for f in find_periods(text, ctx, title, heading_re):
        name = tidy_title(f.heading)
        if SKIP.search(f.heading) or not name:
            continue
        cat = classify(f.heading)
        ev = Event(game, cat, name, start=f.period.start, end=f.period.end, end_est=f.period.end_est,
                   day_only=f.period.end_day_only, url=url)
        if cat == "pickup":
            ev.sub = featured(f.heading + "\n" + f.body)
            if ev.sub and ev.sub in ev.title:
                ev.sub = ""
        if img and not heading_re:     # 여러 이벤트가 실린 공지의 그림은 특정 이벤트의 것이 아니다
            ev.img, ev.img_rank = small(img), 2
        ev.keys = {norm(name)}
        out.append(ev)
    return out


def main_event(found: list[Event]) -> list[Event]:
    """이벤트 하나를 다루는 공지에 기간이 여럿이면(준비·본 기간 등) 가장 늦게 끝나는 것을 쓴다."""
    return [max(found, key=lambda e: e.end)] if found else []


def version_event(game: str, ver: str, name: str, start, end, est: bool, url: str) -> Event:
    title = f"{ver} 버전" + (f" 「{name}」" if name else "")
    return Event(game, "version", title, start=start, end=end, end_est=est, url=url, keys={"v" + ver})


def build_versions(items: list[tuple], cycle: timedelta, evidence: list[datetime] = ()) -> dict:
    """(버전, 이름, 점검 시작, 점검 종료, url) 목록 → 버전별 기간.

    종료는 다음 버전의 점검 시작을 쓰고, 아직 공지되지 않았으면 점검 시작 + 주기로 예상한다.
    같은 버전 이벤트의 종료가 예상보다 며칠 늦으면 그 시각까지로 늘린다.
    """
    items = sorted({i[0]: i for i in items}.values(), key=lambda x: x[2])
    out = {}
    for n, (ver, name, ms, me, url) in enumerate(items):
        if n + 1 < len(items):
            end, est = items[n + 1][2], False
        else:
            end, est = ms + cycle, True
            later = [e for e in evidence if end < e < end + timedelta(days=7)]
            end = max(later, default=end)
        out[ver] = (me, end, est, name, url)
    return out


def ctx_versions(v: dict) -> dict:
    return {k: x[:3] for k, x in v.items()}


# ------------------------------------------------------------------ 호요버스

HOYO = {
    "genshin": {
        "path": "genshin", "tz": UTC8,
        "ann": "https://sg-hk4e-api.hoyoverse.com/common/hk4e_global/announcement/api/getAnnContent?game=hk4e"
               "&game_biz=hk4e_global&lang=ko-kr&bundle_id=hk4e_global&channel_id=1&level=60&platform=pc"
               "&region=os_asia&uid=800000000",
        "web": "https://sg-public-api-static.hoyoverse.com/content_v2_user/app/a1b1f9d3315447cc/getContentList"
               "?iAppId=32&iChanId=395&iPageSize=20&iPage=1&sLangKey=ko-kr",
        "url": "https://genshin.hoyoverse.com/ko/news",
    },
    "zzz": {
        "path": "zenless", "tz": KST,
        "ann": "https://sg-announcement-static.hoyoverse.com/common/nap_global/announcement/api/getAnnContent?game=nap"
               "&game_biz=nap_global&lang=ko-kr&bundle_id=nap_global&channel_id=1&level=60&platform=pc"
               "&region=prod_gf_jp&uid=1300000000",
        "url": "https://zenless.hoyoverse.com/ko-kr/news",
    },
}


def hoyo_calendar(game: str, lang: str) -> Batch:
    cfg = HOYO[game]
    d = fetch_json(f"https://api.ennead.cc/mihoyo/{cfg['path']}/calendar?lang={lang}")
    b = Batch()
    for e in d.get("events", []):
        ev = Event(game, classify(e["name"]), e["name"], start=ts(e.get("start_time")), end=ts(e.get("end_time")),
                   url=cfg["url"], keys={norm(e["name"]), f"id{e['id']}"})
        if "HardChallenge" in str(e.get("type_name")):
            ev.cat = "endgame"
        (b.events if ev.end else b.undated).append(ev)
    for e in d.get("banners", []):
        chars = e.get("characters") or e.get("agents") or []
        arms = e.get("weapons") or e.get("w_engines") or []
        who = [c.get("name") for c in (chars or arms)]
        five = [c.get("name") for c in (chars or arms) if str(c.get("rarity", "")) in ("5", "S")]
        names = [n for n in (five or who[:1]) if n]
        label = ("캐릭터" if chars else "무기") if game == "genshin" else ("에이전트" if chars else "W-엔진")
        title = f"{', '.join(names)} {label} 픽업" if names else f"미공개 {label} 픽업"
        ev = Event(game, "pickup", title, start=ts(e.get("start_time")), end=ts(e.get("end_time")), url=cfg["url"],
                   keys={"f" + norm(n) for n in names})
        # 같은 원본의 한국어판·영어판을 짝짓는 키(언어와 무관한 값만 사용)
        ev.keys.add(f"b{(chars or arms or [{}])[0].get('id')}:{e.get('start_time')}")
        ev.img = small((chars or arms or [{}])[0].get("icon") or "")
        ev.img_rank = 1 if ev.img else 0
        if ev.end:
            b.events.append(ev)
    for e in d.get("challenges", []):
        ev = Event(game, "endgame", e["name"], start=ts(e.get("start_time")), end=ts(e.get("end_time")),
                   url=cfg["url"], keys={norm(e["name"]), f"c{e.get('type_name')}:{e.get('start_time')}"})
        if ev.end:
            b.events.append(ev)
    return b


def _hoyo_version(game: str, posts: list[tuple[str, str, str]]) -> dict:
    """업데이트 안내 공지에서 버전 시작 시각을 읽는다."""
    tz, items = HOYO[game]["tz"], []
    for title, text, _ in posts:
        m = re.search(r"(\d\.\d)\s*버전", title)
        if not (m and re.search(r"업데이트 (안내|공지)", title)):
            continue
        t = re.search(r"업데이트 (?:시작 )?시간\W*\n?\W*(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})", text)
        if not t:
            continue
        ms = datetime(*map(int, t.groups()), tzinfo=tz)
        name = re.search(r"「([^」]+)」", title)
        items.append((m.group(1), name.group(1) if name else "", ms, ms + timedelta(hours=5), HOYO[game]["url"]))
    vs = build_versions(items, timedelta(days=42))
    for title, text, _ in posts:   # 젠존제처럼 종료 시각을 직접 적어 주는 경우
        m = re.search(r"(\d\.\d) 버전 종료 시각은 (\d{4})/(\d{1,2})/(\d{1,2}) (\d{1,2}):(\d{2})", text)
        if m and m.group(1) in vs:
            v = vs[m.group(1)]
            vs[m.group(1)] = (v[0], datetime(*map(int, m.groups()[1:]), tzinfo=tz), False, *v[3:])
    return vs


def _hoyo_posts(game: str, posts: list[tuple[str, str, str]], wish_tz=None) -> Batch:
    cfg, b = HOYO[game], Batch()
    vs = _hoyo_version(game, posts)
    cur = max(vs.values(), key=lambda v: v[0]) if vs else (None, None, False)
    ctx = Ctx(now(), cfg["tz"], UTC8, cur[0], cur[1], cur[2], ctx_versions(vs))
    for ver, v in vs.items():
        b.events.append(version_event(game, ver, v[3], v[0], v[1], v[2], v[4]))
    for title, text, img in posts:
        if re.search(r"업데이트 (안내|공지)", title):
            continue
        c = replace(ctx, tz=wish_tz) if wish_tz and "기원" in title else ctx
        for ev in main_event(events_from_text(game, title, text, c, cfg["url"], img=img)):
            if ev.cat == "pickup":
                ev.keys |= {"f" + norm(n) for n in ev.sub.split(", ") if n}
            m = re.match(r"(「[^」]+」)\s*(기간 내 .+)", ev.title)
            if m:
                ev.title, ev.sub = m.groups()
            b.events.append(ev)
    return b


def hoyo_notice(game: str) -> Batch:
    d = fetch_json(HOYO[game]["ann"])["data"]
    posts = []
    for a in d.get("list", []) + d.get("pic_list", []):
        title = html_to_text(a.get("title", "")).replace("\n", " ")
        sub = html_to_text(a.get("subtitle", "")).replace("\n", " ")
        use = title if re.search(r"업데이트 (안내|공지)|기원|체스 시즌|기간 내", title) else (sub or title)
        m = re.match(r"「코스튬 선물[^」]*」", title)      # 참여만 하면 코스튬을 주는 이벤트
        if m:
            title = use = m.group()
        if SKIP.search(title):
            continue
        posts.append((use if "버전" not in title else title, html_to_text(a.get("content", "")),
                      a.get("banner") or first_img(a.get("content"))))
    if not posts:
        raise RuntimeError("인게임 공지가 비어 있음")
    b = _hoyo_posts(game, posts)
    for a in d.get("list", []) + d.get("pic_list", []):
        if "기간 한정 채널" in a.get("title", ""):
            b.events += zzz_channel(html_to_text(a["title"]), html_to_text(a.get("content", "")), b.events)
    return b


def zzz_channel(title: str, text: str, events: list[Event]) -> list[Event]:
    """"3.4 버전 기간 한정 채널" 공지의 한정 S급 에이전트·W-엔진."""
    ver = re.search(r"(\d\.\d) 버전", title)
    v = next((e for e in events if e.cat == "version" and ver and e.title.startswith(ver.group(1))), None)
    line = next((ln for ln in text.split("\n") if "변조" in ln and "기간" in ln and "~" in ln), "")
    if not v or not line:
        return []
    p = parse_range(line, Ctx(now(), KST, KST, v.start, v.end, v.end_est, {ver.group(1): (v.start, v.end, v.end_est)}))
    out = []
    for label in ("에이전트", "W-엔진"):
        names = list(dict.fromkeys(re.findall(r"한정 S급 " + label + r"\s*\[([^\]()]+)", text)))
        if p and p.end and names:
            out.append(Event("zzz", "pickup", f"{', '.join(names)} {label} 픽업", start=p.start or v.start, end=p.end,
                             url=HOYO["zzz"]["url"], keys={"f" + norm(n) for n in names} | {"official"}))
    return out


def genshin_web(game: str = "genshin") -> Batch:
    d = fetch_json(HOYO[game]["web"])["data"]["list"]
    def pic(a):
        try:
            return json.loads(a.get("sExt") or "{}")["banner"][0]["url"]
        except (KeyError, IndexError, TypeError, ValueError):
            return first_img(a.get("sContent"))
    return _hoyo_posts(game, [(clean_text(a["sTitle"]), html_to_text(a.get("sContent", "")), pic(a)) for a in d
                              if not SKIP.search(a["sTitle"])], wish_tz=KST)     # 홈페이지의 기원 공지는 한국 시간으로 적힌다


# -------------------------------------------------------------------- 명조

WUWA_CDN = "https://hw-media-cdn-mingchao.kurogame.com/akiwebsite/website2.0/json/G152/kr/"
WUWA_NEWS = "https://wutheringwaves.kurogames.com/kr/main/news"
WUWA_LOUNGE = ("https://comm-api.game.naver.com/nng_main/v1/community/lounge/WutheringWaves/feed?boardId=28"
               "&buffFilteringYN=N&limit=25&offset={}&order=NEW")
WUWA_HEAD = re.compile(r"^(?:\[[^\]]+\]|「[^」]+」).{0,30}(?:이벤트|튜닝|의뢰)|^「?(?:종말 매트릭스|역경의 탑)")


def _wuwa_posts(posts: list[dict]) -> Batch:
    b, vers = Batch(), []
    for p in posts:
        m = re.search(r"(\d\.\d)\s*버전", p["title"])
        if m and "업데이트" in p["title"]:
            mt = find_maintenance(p["text"], Ctx(p["pub"], KST))
            if mt:
                name = re.search(r"「([^」]+)」", p["title"] + p["text"][:600])
                vers.append((m.group(1), name.group(1) if name else "", *mt, p["url"]))
    vs = build_versions(vers, timedelta(days=42))
    for ver, v in vs.items():
        b.events.append(version_event("wuwa", ver, v[3], v[0], v[1], v[2], v[4]))
    for p in posts:
        m = re.search(r"(\d\.\d)\s*버전", p["title"])
        cur = vs.get(m.group(1)) if m else None
        ctx = Ctx(p["pub"], KST, KST, *(cur[:3] if cur else (None, None, False)), ctx_versions(vs))
        multi = bool(re.search(r"내용 안내|차\]", p["title"]))
        b.events += events_from_text("wuwa", p["title"], p["text"], ctx, p["url"], WUWA_HEAD if multi else None, p["img"])
        # "[종말 매트릭스] 제2주기 「…」 종료 시간: …" 형태
        for t in re.finditer(r"\[(종말 매트릭스|역경의 탑|[^\]]*폐허)\]\s*([^\n]{0,40}?)\s*종료 시간\s*[:：]\s*([^\n]+)", p["text"]):
            r = parse_range("버전 업데이트 후 ~ " + t.group(3), ctx)
            if r:
                b.events.append(Event("wuwa", "endgame", f"{t.group(1)} {t.group(2)}".strip(), end=r.end, url=p["url"],
                                      keys={norm(t.group(1) + t.group(2))}))
        # "「종말 매트릭스」 제3 도전 주기 오픈: 4.0 버전 ~ 4.4 버전" 형태(종료 날짜는 아직 알 수 없음)
        for t in re.finditer(r"「(종말 매트릭스)」\s*(제\d+)\s*도전 주기 오픈\s*[:：]\s*(\d\.\d) 버전\s*~\s*(\d\.\d) 버전", p["text"]):
            v = vs.get(t.group(3))
            if v:
                b.events.append(Event("wuwa", "endgame", f"{t.group(1)} {t.group(2)}주기", f"{t.group(4)} 버전까지",
                                      start=v[0], url=p["url"], keys={norm(t.group(1) + t.group(2) + "주기")}))
    return b


def wuwa_site() -> Batch:
    since = now() - LOOKBACK
    menu = []
    for a in fetch_json(WUWA_CDN + "ArticleMenu.json"):
        pub = datetime.fromisoformat(a["startTime"]).replace(tzinfo=KST)
        if pub > since and re.search(r"버전 업데이트|버전 내용|이벤트|튜닝|점검", a["articleTitle"]):
            menu.append((a, pub))
    bodies = fetch_many({a["articleId"]: f"{WUWA_CDN}article/{a['articleId']}.json" for a, _ in menu})
    posts = [{"title": clean_text(a["articleTitle"]), "pub": pub,
              "text": html_to_text(json.loads(bodies[a["articleId"]]).get("articleContent", "")),
              "img": first_img(json.loads(bodies[a["articleId"]]).get("articleContent")),
              "url": f"https://wutheringwaves.kurogames.com/kr/main/news/detail/{a['articleId']}"}
             for a, pub in menu if a["articleId"] in bodies]
    if not posts:
        raise RuntimeError("최근 공지를 찾지 못함")
    return _wuwa_posts(posts)


def naver_img(contents: str) -> str:
    """라운지 글의 첫 그림. 글마다 붙는 "공지사항" 머리 그림은 건너뛴다."""
    urls = re.findall(r'"src"\s*:\s*"(https://[^"]*pstatic\.net/[^"]+)"', contents or "")
    return next((u for u in urls if "공지사항" not in unquote(u)), "")


def naver_named_imgs(contents: str) -> dict:
    """여러 픽업을 모은 글에서 "[이름] … 튜닝" 바로 다음 그림을 그 이름과 짝짓는다."""
    out, last = {}, ""

    def walk(o):
        nonlocal last
        if isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, dict):
            if o.get("@ctype") == "image":
                if last:
                    out[last] = o.get("src") or ""
                last = ""
            elif o.get("@ctype") == "paragraph":
                t = clean_text("".join(n.get("value", "") for n in (o.get("nodes") or [])))
                m = re.fullmatch(r"[\[「]([^\]」]+)[\]」].{0,20}(?:튜닝|이벤트)", t)
                last = norm(m.group(1)) if m else ("" if t else last)
            else:
                for v in o.values():
                    walk(v)

    walk(json.loads(contents))
    return out


def wuwa_lounge() -> Batch:
    since, posts, teaser, notes = now() - LOOKBACK, [], {}, []
    known = {e.get("version") for e in load_image_schedule("wuwa")}
    for body in fetch_many({o: WUWA_LOUNGE.format(o) for o in range(4)}).values():
        for f in json.loads(body)["content"]["feeds"]:
            x = f["feed"]
            pub = datetime.strptime(x["createdDate"], "%Y%m%d%H%M%S").replace(tzinfo=KST)
            title = clean_text(x["title"])
            m = re.search(r"버전 업데이트 소개 \| (\d\.\d) 버전", title)
            if m and pub > now() - timedelta(days=42) and m.group(1) not in known:
                notes.append({"title": title, "url": f"https://game.naver.com/lounge/WutheringWaves/board/detail/{x['feedId']}",
                              "reason": "일정표가 이미지로만 공개됨"})
            if re.search(r"차\]", title):
                teaser |= naver_named_imgs(x["contents"])
            if "예고" in title and "「" in title:       # 개별 공지 전에 올라오는 예고 글에서는 그림만 쓴다
                teaser[norm(title)] = naver_img(x["contents"])
            if pub > since and re.search(r"이벤트|튜닝|버전 업데이트 (점검|내용)", title) and "예고" not in title:
                posts.append({"title": title, "pub": pub, "text": naver_to_text(x["contents"]), "img": naver_img(x["contents"]),
                              "url": f"https://game.naver.com/lounge/WutheringWaves/board/detail/{x['feedId']}"})
    if not posts:
        raise RuntimeError("라운지에서 공지를 찾지 못함")
    b = _wuwa_posts(posts)
    b.issues += notes
    for ev in b.events:
        if not ev.img and teaser.get(norm(ev.title)):
            ev.img, ev.img_rank = small(teaser[norm(ev.title)]), 2
    return b


# ------------------------------------------------------------------ 엔드필드

EF_HEAD = re.compile(r"^(?:\d{1,2}\.\s|○|콘텐츠 업데이트 후,)\s*「")
EF_HUB = "https://game-hub.gryphline.com/bulletin/"
EF_WEB = "https://web-news.gryphline.com/api/bulletin"


def _endfield_posts(posts: list[dict]) -> Batch:
    b, vers, evidence = Batch(), [], []
    for p in posts:
        if re.search(r"버전 업데이트 설명|버전 사전 다운로드 및 업데이트", p["title"]):
            t = re.search(r"Asia 서버\s*[:：]\s*([^\n]+)", p["text"])
            mt = find_maintenance("점검 시간: " + t.group(1), Ctx(p["pub"], UTC8)) if t else None
            name = re.search(r"버전\s*「([^」]+)」|「([^」]+)」\s*버전", p["text"] + p["title"])
            if mt:
                nm = (name.group(1) or name.group(2)) if name else ""
                vers.append((nm or p["title"], nm, *mt, p["url"]))
                pre = Ctx(p["pub"], UTC8)
                evidence += [f.period.end for f in find_periods(p["text"], pre, "", EF_HEAD) if not f.period.end_est]
    vs = build_versions(vers, timedelta(days=42), evidence)
    for v in vs.values():
        ev = version_event("endfield", "", v[3], v[0], v[1], v[2], v[4])
        ev.title, ev.keys = f"「{v[3]}」 버전", {"v" + norm(v[3])}
        b.events.append(ev)
    for p in posts:
        # 이 공지가 속한 버전: 본문에 이름이 나오면 그 버전, 아니면 게시일 기준
        cur = next((v for k, v in vs.items() if k and k in p["text"]), None)
        if cur is None:
            cur = max((v for v in vs.values() if v[0] <= max(p["pub"], v[0])), key=lambda v: v[0], default=None)
        ctx = Ctx(p["pub"], UTC8, UTC8, *(cur[:3] if cur else (None, None, False)))
        multi = "버전 업데이트 설명" in p["title"]
        got = events_from_text("endfield", p["title"], p["text"], ctx, p["url"], EF_HEAD if multi else None)
        b.events += got if multi else main_event(got)
    return b


def endfield_ingame() -> Batch:
    q = "lang=ko-kr&code=endfield_U35PW8"
    lst = fetch_json(f"{EF_HUB}v2/aggregate?{q}&type=0&hideDetail=1")["data"]["list"]
    lst = [a for a in lst if a.get("tab") in ("events", "updates")]
    bodies = fetch_many({a["cid"]: f"{EF_HUB}detail/{a['cid']}?{q}" for a in lst})
    posts = []
    for a in lst:
        if a["cid"] not in bodies:
            continue
        d = json.loads(bodies[a["cid"]])["data"]
        posts.append({"title": clean_text(a["title"].replace("\\n", " ").replace("\n", " ")), "pub": ts(a["startAt"]),
                      "text": html_to_text((d.get("data") or {}).get("html") or ""),
                      "url": "https://endfield.gryphline.com/ko-kr/news"})
    return _endfield_posts(posts)


def endfield_web() -> Batch:
    q = "lang=ko-kr&code=arknights_endfield_official"
    lst = fetch_json(f"{EF_WEB}?{q}&page=1&pageSize=50")["data"]["list"]
    lst = [a for a in lst if a["tab"] == "notices" and ts(a["displayTime"]) > now() - LOOKBACK]
    bodies = fetch_many({a["cid"]: f"{EF_WEB}/{a['cid']}?{q}" for a in lst})
    posts = []
    for a in lst:
        if a["cid"] in bodies:
            d = json.loads(bodies[a["cid"]])["data"]
            raw = d.get("data") or d.get("content") or d.get("html") or ""
            raw = raw if isinstance(raw, str) else (raw.get("html") or "")
            posts.append({"title": clean_text(a["title"]), "pub": ts(a["displayTime"]), "text": html_to_text(raw),
                          "url": f"https://endfield.gryphline.com/ko-kr/news/{a['cid']}"})
    return _endfield_posts(posts)


def endfield_html() -> Batch:
    base = "https://endfield.gryphline.com/ko-kr/news"
    ids = list(dict.fromkeys(re.findall(r'\\?"cid\\?":\\?"(\d+)\\?"', fetch(base))))[:15]
    posts = []
    for cid, body in fetch_many({i: f"{base}/{i}" for i in ids}).items():
        title = re.search(r"<title>([^<]+)", body)
        posts.append({"title": clean_text(title.group(1)) if title else "", "pub": now(),
                      "text": html_to_text(body), "url": f"{base}/{cid}"})
    return _endfield_posts(posts)


# --------------------------------------------------------------------- 이환

NTE = "https://nte.perfectworld.com/kr/article/news/"
NTE_HEAD = re.compile(r"^(?:●|\d{1,2}\.\s)")


# 「궤도 너머」 특별 노선은 업데이트 공지에 실리지 않고 14일마다 바뀐다.
# 기준: 공식 공지 262473 "제1기 「궤도 너머」는 2026년 6월 4일 05:59(KST)에 종료". 시즌 16·17의 공개된 기간과 일치함을 확인했다.
NTE_RAIL_END1 = datetime(2026, 6, 4, 5, 59, tzinfo=KST)
NTE_RAIL_NAMES = {17: "침묵의 고리"}
NTE_RAIL_KNOWN = 17            # 기간이 실제로 공개된 마지막 시즌. 그 뒤는 주기로 계산한 예상값으로 표시한다


def nte_rails(t: datetime) -> list[Event]:
    """지금 시즌과 다음 시즌."""
    cycle = timedelta(days=14)
    n = max(1, -((NTE_RAIL_END1 - t) // cycle) + 1)
    out = []
    for k in (n, n + 1):
        end = NTE_RAIL_END1 + cycle * (k - 1)
        name = NTE_RAIL_NAMES.get(k)
        out.append(Event("nte", "endgame", f"「궤도 너머」 특별 노선 시즌 {k}", f"「{name}」" if name else "",
                         end - cycle + timedelta(minutes=1), end, k > NTE_RAIL_KNOWN, url=NTE + "gamenews/index.html",
                         keys={f"궤도너머{k}"}))
    return out


def nte_html() -> Batch:
    pages = fetch_many({(t, i): f"{NTE}{t}/index{i or ''}.html" for t in ("gamenews", "gameevent", "gamebroad") for i in (0, 1)}
                       | {("gamenews", 2): f"{NTE}gamenews/index2.html"})
    links: dict[str, tuple] = {}
    for body in pages.values():
        for m in re.finditer(r'href="(?:https://nte\.perfectworld\.com)?/kr/article/news/(\w+/(\d{8})/\d+)\.html"(.*?)</a>', body, re.S):
            h2 = re.search(r"<h2[^>]*>(.*?)</h2>", m.group(3), re.S)
            title = html_to_text(h2.group(1) if h2 else m.group(3)).split("\n")[0]
            pub = datetime.strptime(m.group(2), "%Y%m%d").replace(tzinfo=KST)
            if pub > now() - LOOKBACK and (not SKIP.search(title) or "서버 점검 공지" in title):    # 버전 후반 픽업은 점검 공지에 실린다
                links[m.group(1)] = (title, pub)
    bodies = fetch_many({k: f"{NTE}{k}.html" for k in links})
    b, posts, vers = Batch(), [], []
    for k, body in bodies.items():
        i = body.find("articleContent")
        text = html_to_text(body[body.find(">", i) + 1:]) if i > 0 else ""
        title, pub = links[k]
        posts.append((title, pub, text, f"{NTE}{k}.html", first_img(body[i:]) if i > 0 else ""))
        m = re.search(r"(\d\.\d)\s*버전\s*「([^」]+)」\s*업데이트 공지", title)
        mt = find_maintenance(text, Ctx(pub, KST)) if m else None
        if mt:
            vers.append((m.group(1), m.group(2), *mt, f"{NTE}{k}.html"))
    vs = build_versions(vers, timedelta(days=42))
    for ver, v in vs.items():
        b.events.append(version_event("nte", ver, v[3], v[0], v[1], v[2], v[4]))
    for title, pub, text, url, img in posts:
        m = re.search(r"(\d\.\d)\s*버전", title)
        cur = vs.get(m.group(1)) if m else None
        ctx = Ctx(pub, KST, UTC8, *(cur[:3] if cur else (None, None, False)), ctx_versions(vs))
        mt = find_maintenance(text, Ctx(pub, KST)) if "서버 점검 공지" in title else None
        if mt:             # "12월 2일 점검 완료 후" → 점검 종료 시각
            text = re.sub(r"(\d{1,2}월 \d{1,2}일) (?:버전 업데이트|점검 완료|점검|업데이트) 후", mt[1].strftime(r"\1 %H:%M"), text)
        b.events += events_from_text("nte", title, text, ctx, url, NTE_HEAD if re.search("업데이트 공지|서버 점검 공지", title) else None, img)
    for ev in b.events:       # "신규 한정 S급 캐릭터 「니샤」" -> "「니샤」 한정 보드"
        m = re.match(r"(?:신규 )?한정 S급 (캐릭터|아크) 「([^」]+)」\s*(복각)?", ev.title)
        if m:
            ev.title = f"「{m.group(2)}」 {'한정 보드' if m.group(1) == '캐릭터' else '아크 픽업'}{' (복각)' if m.group(3) else ''}"
            ev.sub = ""
        ev.title = re.sub(r"^(\d\.\d 버전 「시즌 패스」) 설명$", r"\1", ev.title)
        ev.title = re.sub(r"^기간 한정 이벤트 (「[^」]+」)$", r"\1", ev.title)
    if not posts:
        raise RuntimeError("공지 목록을 읽지 못함")
    b.events += nte_rails(now())
    return b


# -------------------------------------------------------------- 실버 팰리스

SP = "https://silverpalace.elementagames.com/server/index.php/home/"
SP_PAGE = "https://silverpalace.elementagames.com/ko-kr/newsDetail?id="


def silver_api() -> Batch:
    pages = fetch_many({p: f"{SP}news_list?lang=ko-kr&page={p}&size=20" for p in (1, 2, 3)})
    items = {}
    for body in pages.values():
        for a in (json.loads(body).get("data") or {}).get("list") or []:
            if ts(a["show_time"]) > now() - LOOKBACK:
                items[a["id"]] = a
    if not items:
        raise RuntimeError("공지 목록이 비어 있음")
    want = {i: a for i, a in items.items() if not SKIP.search(a["title"]) or "버전" in a["title"]}
    bodies = fetch_many({i: f"{SP}news_detail?id={i}" for i in want})
    b, posts, vers = Batch(), [], []
    image_ids = {e["notice"] for e in load_image_schedule("silverpalace")}
    for i, body in bodies.items():
        d = json.loads(body).get("data") or {}
        text, pub = html_to_text(d.get("content", "")), ts(want[i]["show_time"])
        posts.append((want[i]["title"], pub, text, SP_PAGE + i, want[i].get("cover") or first_img(d.get("content"))))
        if "일정표" in want[i]["title"] and len(text) < 200 and "<img" in d.get("content", ""):
            b.extra.setdefault("image_notices", set()).add(i)
            if i not in image_ids:
                b.issues.append({"title": want[i]["title"], "url": SP_PAGE + i, "reason": "일정이 이미지로만 공개됨"})
        m = re.search(r"(\d\.\d)\s*버전", want[i]["title"] + text[:300])
        mt = find_maintenance(text, Ctx(pub, KST)) if m else None
        if mt:
            name = re.search(r"「([^」]+)」", want[i]["title"])
            vers.append((m.group(1), name.group(1) if name else "", *mt, SP_PAGE + i))
    # 1.0은 점검이 아닌 정식 출시로 시작(2026-12-14 12:00 KST, 공식 FAQ)
    vers.append(("1.0", "잿더미 신데렐라", datetime(2026, 12, 14, 7, tzinfo=KST), datetime(2026, 12, 14, 12, tzinfo=KST),
                 SP_PAGE + "210"))
    vs = build_versions(vers, timedelta(days=42))
    for ver, v in vs.items():
        b.events.append(version_event("silverpalace", ver, v[3], v[0], v[1], v[2], v[4]))
    for title, pub, text, url, img in posts:
        cur = max((v for v in vs.values() if v[0] <= pub + timedelta(days=10)), key=lambda v: v[0], default=None)
        ctx = Ctx(pub, KST, UTC8, *(cur[:3] if cur else (None, None, False)), ctx_versions(vs))
        b.events += main_event(events_from_text("silverpalace", title, text, ctx, url, img=img))
    return b


def load_image_schedule(game: str) -> list[dict]:
    """공식 이미지 일정표를 사람이 옮겨 적은 보조 자료. 같은 이름의 글 공지가 나오면 그쪽이 우선한다."""
    path = Path(__file__).with_name("image_schedules.json")
    return json.loads(path.read_text("utf-8")).get(game, [])


def image_events(game: str) -> Batch:
    b = Batch()
    for e in load_image_schedule(game):
        ev = Event(game, e["cat"], e["title"], e.get("sub", ""), day_only=game == "silverpalace",
                   url=SP_PAGE + e["notice"] if "notice" in e else WUWA_NEWS,
                   start=datetime.fromisoformat(e["start"]) if e.get("start") else None,
                   end=datetime.fromisoformat(e["end"]) if e.get("end") else None)
        ev.keys = {norm(ev.title), *e.get("keys", [])}
        b.events.append(ev)
    return b


# ------------------------------------------------------------ 주기 콘텐츠

# 공지 없이 정해진 주기로 초기화되는 엔드콘텐츠. (게임, 이름, 기준 회차 시작, 주기 일수 또는 "month")
# 명조: 4.0 버전 이벤트 노트(공식 그림)의 12/7~1/4, 12/21~1/18. 원신·젠존제: HoYo 일정 API의 12월 회차.
ROTATIONS = [
    ("wuwa", "역경의 탑", datetime(2026, 12, 7, 5, tzinfo=KST), 28),
    ("wuwa", "죽음의 노래와 바닷속 폐허", datetime(2026, 12, 21, 5, tzinfo=KST), 28),
    ("genshin", "현실 속 환상극", datetime(2026, 12, 1, 5, tzinfo=KST), "month"),
    ("genshin", "연월 나선", datetime(2026, 12, 16, 5, tzinfo=KST), "month"),
    ("zzz", "시유 방어전", datetime(2026, 12, 11, 5, tzinfo=KST), 14),
    ("zzz", "위험한 강습전", datetime(2026, 12, 18, 5, tzinfo=KST), 14),
]
ROTATION_URL = {"genshin": HOYO["genshin"]["url"], "zzz": HOYO["zzz"]["url"], "wuwa": WUWA_NEWS}


def rotations(game: str, t: datetime) -> list[Event]:
    """주기 콘텐츠의 지금 회차와 다음 회차."""
    out = []
    for g, name, first, cycle in ROTATIONS:
        if g != game:
            continue
        if cycle == "month":
            def nth(i, a=first):
                y, m = divmod(a.year * 12 + a.month - 1 + i, 12)
                return a.replace(year=y, month=m + 1)
            u = t.astimezone(KST)
            n = (u.year - first.year) * 12 + u.month - first.month
            n -= nth(n) > t
        else:
            def nth(i, a=first, c=timedelta(days=cycle)):
                return a + c * i
            n = (t - first) // timedelta(days=cycle)
        for i in (n, n + 1):
            out.append(Event(game, "endgame", name, start=nth(i), end=nth(i + 1) - timedelta(minutes=1), url=ROTATION_URL[game]))
    return out


# --------------------------------------------------------- 아주르 프로밀리아

AZ = "https://azurpromilia.nexon.com/"
AZ_BOARD = {"notice": 6808, "event": 6811}
AZ_OFFICIAL = {"5797", "5798", "5801"}        # 안내·점검·진행 이벤트 말머리(운영진만 사용)


def _azur_threads(threads: list[dict]) -> Batch:
    since = now() - LOOKBACK
    want = {}
    for t in threads:
        title = clean_text(t["title"])
        if str(t.get("headlineId")) not in AZ_OFFICIAL or ts(t["createDate"]) < since:
            continue
        is_event = str(t["headlineId"]) == "5801"
        if is_event or "설문" in title:
            want[t["threadId"]] = (title, ts(t["createDate"]), "event" if is_event else "notice",
                                 t.get("thumbnailImageUrl") or "")
    bodies = fetch_many({i: f"{AZ}api/community/thread/{i}" for i in want})
    b = Batch()
    for i, body in bodies.items():
        title, pub, board, img = want[i]
        d = json.loads(body)
        text, url = html_to_text((d.get("thread") or d).get("content") or ""), f"{AZ}news/{board}/{i}"
        # "12월 17일(목) 업데이트 후" → 그날 점검 종료(통상 정오)
        text = re.sub(r"(일\s*\([월화수목금토일]\))\s*업데이트\s*후", r"\1 12:00", text)
        got = main_event(events_from_text("azurpromilia", title, text, Ctx(pub, KST, KST), url, img=img))
        if got:
            b.events += got
        elif not re.search(r"소진|별도 안내", title) and re.search(r"~", title):
            b.issues.append({"title": tidy_title(title), "url": url, "reason": "본문에서 기간을 찾지 못함"})
    return b


def azur_board() -> Batch:
    urls = {(n, p): f"{AZ}api/community/board/{bid}/threads?paginationType=PAGING&pageSize=20&pageNo={p}&blockSize=5"
            for n, bid in AZ_BOARD.items() for p in (1, 2)}
    threads = [t for body in fetch_many(urls).values() for t in json.loads(body).get("threads", [])]
    if not threads:
        raise RuntimeError("게시판이 비어 있음")
    return _azur_threads(threads)


def azur_all() -> Batch:
    urls = {p: f"{AZ}api/community/threads?paginationType=PAGING&pageSize=30&pageNo={p}&blockSize=20" for p in range(1, 9)}
    threads = [t for body in fetch_many(urls).values() for t in json.loads(body).get("threads", [])]
    threads += fetch_json(f"{AZ}api/home/sticky-news").get("stickyThreads", [])
    return _azur_threads(list({t["threadId"]: t for t in threads}.values()))


# ------------------------------------------------------------------- 무한대

AN = "https://www.anantagame.com/kr/"


def ananta_html() -> Batch:
    b = Batch()
    home = fetch(AN)
    m = re.search(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일\s*(?:글로벌\s*)?정식\s*출시", home)
    if m:
        b.extra["release"] = datetime(*map(int, m.groups()), tzinfo=KST).isoformat()
    links = set(re.findall(r"https://www\.anantagame\.com/kr/news/(?:activity|official|update)/\d{8}/[\d_]+\.html",
                           fetch(AN + "news/index.html")))
    recent = {u: u for u in links
              if datetime.strptime(re.search(r"/(\d{8})/", u).group(1), "%Y%m%d").replace(tzinfo=KST) > now() - LOOKBACK}
    for u, body in fetch_many(recent).items():
        pub = datetime.strptime(re.search(r"/(\d{8})/", u).group(1), "%Y%m%d").replace(tzinfo=KST)
        text = html_to_text(body)
        lines = text.split("\n")
        i = next((n for n, x in enumerate(lines) if re.fullmatch(r"\d{4}-\d\d-\d\d", x)), 1)
        b.events += main_event(events_from_text("ananta", lines[max(0, i - 1)], "\n".join(lines[i:]), Ctx(pub, KST), u))
    return b
