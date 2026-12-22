"""일정 밖의 정보: 공식 방송(공방), 리딤코드, 앞으로의 픽업 예측, 복각 여부."""
from __future__ import annotations

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import sources as S
from parse import KST, clean_text, html_to_text, naver_to_text

HERE = Path(__file__).parent


def load(name: str) -> dict:
    return json.loads((HERE / name).read_text("utf-8"))


def iso(d: datetime) -> str:
    return d.astimezone(KST).isoformat(timespec="minutes")


# -------------------------------------------------------------------- 공방

LIVE = re.compile(r"(특별|공식|프리뷰).{0,8}방송")
WHEN = re.compile(r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일\s*(?:\([^)]\)\s*)?(?:(오전|오후)\s*)?(\d{1,2})(?::(\d{2})|시(?:\s*(\d{1,2})분)?)")
HOYOLAB = "https://bbs-api-os.hoyolab.com/community/post/wapi/"
KO = {"x-rpc-language": "ko-kr"}
LOUNGE = "https://comm-api.game.naver.com/nng_main/v1/community/lounge/{}/feed?boardId={}&limit=30&offset={}&order=NEW"


def read_broadcast(title: str, text: str, pub: datetime, url: str) -> dict | None:
    """방송 예고 글에서 시작 시각(한국 시각)을 읽는다."""
    if not LIVE.search(title) or re.search(r"다시 ?보기|돌아보기|정리|일람|당첨|리딤", title):
        return None
    m = WHEN.search(text)
    if not m:
        return None
    y, mo, d, ap, h, mi, mi2 = m.groups()
    h = int(h) % 12 + (12 if ap == "오후" else 0) if ap else int(h)
    pub = pub.astimezone(KST)
    try:
        at = datetime(int(y or pub.year), int(mo), int(d), tzinfo=KST) + timedelta(hours=h, minutes=int(mi or mi2 or 0))
        if not y and at < pub - timedelta(days=60):
            at = at.replace(year=at.year + 1)
    except ValueError:
        return None
    if not pub - timedelta(days=1) < at < pub + timedelta(days=45):
        return None
    name = re.sub(r"^.*?[|>〉』]\s*", "", clean_text(title))
    name = re.sub(r"\s*(?:「[^」]*」|[丨|]?\s*(?:라이브\s*)?예고.*$)", "", name).strip()
    return {"title": name, "at": iso(at), "url": url}


def hoyolab(gid: int) -> list[dict]:
    lst = json.loads(S.fetch(f"{HOYOLAB}getNewsList?gids={gid}&type=3&page_size=50", headers=KO))["data"]["list"]
    out = []
    for p in (x["post"] for x in lst):
        if LIVE.search(p["subject"]):
            d = json.loads(S.fetch(f"{HOYOLAB}getPostFull?post_id={p['post_id']}&scene=1", headers=KO))["data"]["post"]["post"]
            text = "".join(o["insert"] for o in json.loads(d.get("structured_content") or "[]") if isinstance(o.get("insert"), str))
            out.append(read_broadcast(d["subject"], text, S.ts(d["created_at"]), f"https://www.hoyolab.com/article/{p['post_id']}"))
    return out


def lounge(name: str, board: int) -> list[dict]:
    out = []
    for body in S.fetch_many({o: LOUNGE.format(name, board, o) for o in (0, 1)}).values():
        for f in json.loads(body)["content"]["feeds"]:
            x = f["feed"]
            if LIVE.search(x["title"]):
                try:
                    text = naver_to_text(x["contents"])
                except ValueError:
                    text = html_to_text(x["contents"])
                out.append(read_broadcast(x["title"], text, datetime.strptime(x["createdDate"], "%Y%m%d%H%M%S").replace(tzinfo=KST),
                                          f"https://game.naver.com/lounge/{name}/board/detail/{x['feedId']}"))
    return out


def silver_news() -> list[dict]:
    out = []
    for a in S.fetch_json(f"{S.SP}news_list?lang=ko-kr&page=1&size=30")["data"]["list"]:
        if LIVE.search(a["title"]):
            d = S.fetch_json(f"{S.SP}news_detail?id={a['id']}")["data"]
            out.append(read_broadcast(a["title"], html_to_text(d.get("content", "")), S.ts(a["show_time"]), S.SP_PAGE + str(a["id"])))
    return out


BROADCAST_SRC = {"genshin": lambda: hoyolab(2), "zzz": lambda: hoyolab(8), "wuwa": lambda: lounge("WutheringWaves", 1),
                 "nte": lambda: lounge("NTE", 1), "endfield": lambda: lounge("Arknights_Endfield", 3), "silverpalace": silver_news}


def plan_broadcast(cfg: dict, found: list[dict], old: dict, ends: list[str], t: datetime) -> dict:
    """지난 방송과 다음 방송. 예고가 없으면 버전 종료일에서 평소 간격만큼 앞선 날로 예상한다."""
    at = lambda b: datetime.fromisoformat(b["at"])  # noqa: E731
    known = {b["at"]: b for b in [cfg.get("last"), old.get("last"), old.get("next"), *found] if b and b.get("at")}
    past = [b for b in known.values() if at(b) <= t]
    ahead = [b for b in known.values() if at(b) > t]
    out = {}
    if past:
        out["last"] = max(past, key=at)
    if ahead:
        out["next"] = min(ahead, key=at)
    elif cfg.get("lead") and ends:
        days = [(datetime.fromisoformat(e).astimezone(KST) - timedelta(days=cfg["lead"])).date() for e in sorted(ends)]
        seen = at(out["last"]).date() + timedelta(days=5) if past else None      # 이미 방송이 끝난 버전은 건너뛴다
        day = next((d for d in days if not seen or d > seen), None)
        if day and day >= t.astimezone(KST).date():
            out["next"] = {"day": day.isoformat(), "usual": cfg["usual"], "est": True}
        else:      # 예상일이 지났는데 예고가 없으면 날짜를 내세우지 않는다
            out["note"] = "예상한 날이 지났고 아직 공식 예고를 찾지 못함" if day else "다음 방송 날짜는 미공개"
    elif cfg.get("note"):
        out["note"] = cfg["note"]
    else:
        out["note"] = "다음 방송 날짜는 미공개"
    return out


# ---------------------------------------------------------------- 리딤코드

GACHAFEED = "https://gachafeed.moe/ko/{}/codes/"
HOYO_CODES = "https://hoyo-codes.seria.moe/codes?game={}"
REDEEM = {"genshin": "https://genshin.hoyoverse.com/ko/gift?code=", "zzz": "https://zenless.hoyoverse.com/redemption?code=",
          "silverpalace": "https://silverpalace.elementagames.com/special/gift/"}
REWARD = {
    "Primogem": "원석", "Mora": "모라", "Hero's Wit": "영웅의 경험", "Adventurer's Experience": "모험가의 경험",
    "Mystic Enhancement Ore": "정제용 마법 광물", "Polychrome": "폴리크롬", "Denny": "데니",
    "Astrite": "별의 소리", "Shell Credit": "클램", "Annulith": "환석", "Ounces": "온스", "Senior Investigator Log": "선임 조사원 기록",
    "W-Engine Energy Module": "W-엔진 에너지 모듈",
}


def reward_ko(s: str) -> str:
    """아는 재화만 한국어로 적고 나머지는 "외 n종"으로 줄인다. 아는 것이 없으면 비워 둔다."""
    known, other = [], 0
    for part in re.split(r",\s+", s):
        m = re.match(r"(.+?)\s*×\s*([\d,]+)$", part.strip())
        ko = REWARD.get(m.group(1)) if m else None
        if ko:
            known.append(f"{ko} {int(m.group(2).replace(',', '')):,}")
        elif part.strip():
            other += 1
    if not known:
        return ""
    return ", ".join(known) + (f" 외 {other}종" if other else "")


def parse_codes(page: str) -> list[dict]:
    out = []
    for m in re.finditer(r'<li class="(code[^"]*)"([^>]*)>(.*?)</li>', page, re.S):
        attr = dict(re.findall(r'data-(\w+)="([^"]*)"', m.group(2)))
        cell = lambda c: html_to_text((re.search(rf'class="{c}">(.*?)</div>', m.group(3), re.S) or ["", ""])[1]).strip()  # noqa: E731
        badge = [html.unescape(re.sub("<[^>]+>", "", b)) for b in re.findall(r'class="badge region[^"]*">(.*?)</span>', m.group(3), re.S)]
        if not attr.get("code") or not re.fullmatch(r"[A-Za-z0-9]{4,30}", attr["code"]) or any("전용" in b and "한국" not in b for b in badge):
            continue
        meta = re.sub(r"\s+", " ", cell("code-meta")).split(" · ")
        rewards = meta[0] if len(meta) > 1 or "만료" not in meta[0] else ""
        c = {"code": attr["code"], "reward": reward_ko(rewards), "seen": attr.get("seen", ""), "ends": attr.get("ends", ""),
             "from": cell("code-src").split(" · ")[-1], "expired": "expired" in m.group(1).split()}
        if "작동하지 않는다" in cell("code-warn"):
            c["doubt"] = True
        same = next((b for b in badge if "보상이 같아요" in b), "")
        if same:
            c["note"] = f"{same.split('와 보상이')[0].split('과 보상이')[0]} 코드와 둘 중 하나만 받을 수 있음"
        out.append(c)
    return out


def get_codes(gid: str) -> list[dict]:
    page = S.fetch(GACHAFEED.format(gid))
    codes = parse_codes(page)
    if not codes and "쿠폰 코드" not in page:
        raise RuntimeError("코드 목록을 읽지 못함")
    second = {"genshin": "genshin", "zzz": "nap"}.get(gid)
    if second:
        try:       # 다른 수집처에서도 쓸 수 있다고 확인된 코드는 "안 될 수 있음" 표시를 뗀다
            good = {c["code"].upper() for c in S.fetch_json(HOYO_CODES.format(second))["codes"] if c.get("status") == "OK"}
            for c in codes:
                if c["code"].upper() in good:
                    c.pop("doubt", None)
        except Exception:  # noqa: BLE001 - 확인용 수집처가 없어도 목록은 그대로 쓴다
            pass
    return codes


def tidy_codes(gid: str, codes: list[dict], last: dict | None, t: datetime, ends: dict) -> tuple[list[dict], list[dict]]:
    """(지금 쓸 수 있는 코드, 지난 방송에서 공개된 코드)."""
    when = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None  # noqa: E731
    air = when(last["at"]) if last else None
    now_ok, from_live = [], []
    for c in codes:
        end, seen = when(ends.get(c["code"]) or c["ends"]), when(c["seen"])
        row = {k: c[k] for k in ("code", "reward", "note", "doubt") if c.get(k)}
        if c["code"] in CODE_NOTES:
            row["note"] = CODE_NOTES[c["code"]]
        if end:
            row["end"] = iso(end)
        if gid in REDEEM:
            row["url"] = REDEEM[gid] + (c["code"] if REDEEM[gid].endswith("=") else "")
        over = c["expired"] or bool(end and end <= t)
        live = c["code"] in (last or {}).get("codes", []) or bool(
            air and seen and timedelta(minutes=-5) <= seen - air <= timedelta(minutes=135) and re.search(r"공식|HoYoLAB", c["from"]))
        if live:
            from_live.append({**row, "expired": over} if over else row)
        if not over:
            now_ok.append({**row, "live": True} if live else row)
    return now_ok, from_live


CODE_NOTES = {"RETURN2ZZZ": "ZZZ34SUNBRINGER 코드와 둘 중 하나만 받을 수 있음",
              "ZZZ34SUNBRINGER": "RETURN2ZZZ 코드와 둘 중 하나만 받을 수 있음"}
CODE_ENDS = {"TSARITSASCALLTOARMS": "2027-01-16T00:59:00+09:00"}      # 원신 공식 카페 공지


def collect(games: list[dict], events: list[dict], prev: dict) -> dict:
    """게임별 방송과 코드. 받지 못한 부분은 이전 값을 유지한다."""
    cfg, t = load("broadcasts.json"), S.now()
    ids = [g["id"] for g in games]

    def attempt(fn):
        try:
            return fn(), True
        except Exception as e:  # noqa: BLE001 - 방송·코드를 못 받아도 일정은 갱신한다
            print("공방·코드 수집 실패:", str(e)[:150])
            return [], False

    with ThreadPoolExecutor(8) as ex:
        lives = {g: ex.submit(attempt, f) for g, f in BROADCAST_SRC.items() if g in ids}
        codes = {g: ex.submit(attempt, lambda g=g: get_codes(g)) for g in ids if g != "ananta"}
        lives, codes = ({k: f.result() for k, f in d.items()} for d in (lives, codes))
    out = {}
    for g in ids:
        old = (prev.get("live") or {}).get(g, {})
        ends = [e["end"] for e in events if e["game"] == g and e["cat"] == "version" and e["end"]
                and datetime.fromisoformat(e["end"]) > t]
        r = plan_broadcast(cfg.get(g, {}), [b for b in lives.get(g, ([], 0))[0] if b], old, ends, t)
        found, ok = codes.get(g, ([], True))
        if ok:
            r["codes"], from_live = tidy_codes(g, found, r.get("last"), t, CODE_ENDS)
        else:
            r["codes"] = [c for c in old.get("codes", []) if not c.get("end") or datetime.fromisoformat(c["end"]) > t]
            r["codesOld"] = True
            from_live = []
        if r.get("last"):
            same_show = (old.get("last") or {}).get("at") == r["last"]["at"]
            r["last"] = {k: v for k, v in r["last"].items() if k != "codes"} | {
                "codes": from_live or (old["last"].get("codes", []) if same_show else [])}
        if g != "ananta":
            r["codeSrc"] = GACHAFEED.format(g)
        out[g] = r
    return out


# -------------------------------------------------------------- 픽업: 복각·예측

def mark_reruns(events: list[dict], prev: dict) -> dict:
    """픽업마다 신규/복각을 이름별로 표시한다(tags). 어느 쪽인지 모르면 표시하지 않는다.

    released.json은 이미 픽업이 있었던 캐릭터와 지금이 첫 픽업인 캐릭터 목록이다. 여기 없는 이름도 처음 본 시작일을
    기억해 두었다가(debut) 다음 픽업부터 복각으로 표시한다.
    """
    book, debut = load("released.json"), dict(prev.get("debut") or {})
    coming = {(g, r["name"]) for g, rows in load("forecast.json").items() for r in rows if not r.get("rerun")}
    day = lambda s: datetime.fromisoformat(s[:10])  # noqa: E731
    for e in sorted(events, key=lambda e: e["start"] or ""):
        if e["cat"] != "pickup" or not e.get("name"):
            continue
        tags, told, g = {}, "(복각)" in e["title"], e["game"]
        for n in e["name"].split(", ") if e["kind"] == "캐릭터" else [e["name"]]:
            again = told or (e["kind"] == "캐릭터" and n in book["released"].get(g, []))
            if e["kind"] == "캐릭터" and e["start"] and not again:
                first = debut.setdefault(f"{g}|{n}", e["start"][:10])
                again = day(e["start"]) - day(first) > timedelta(days=10)
                if not again and (n in book["new"].get(g, []) or (g, n) in coming):
                    tags[n] = "신규"
            if again:
                tags[n] = "복각"
        if tags:
            e["tags"] = tags
    return debut


def forecast(events: list[dict], t: datetime) -> list[dict]:
    """실제 픽업이 공개됐거나 예상 기간이 지난 예측은 뺀다."""
    real = {(e["game"], n) for e in events if e["cat"] == "pickup" and e.get("name") and (not e["end"] or datetime.fromisoformat(e["end"]) > t)
            for n in e["name"].split(", ")}
    out = []
    for g, rows in load("forecast.json").items():
        for r in rows:
            if (g, r["name"]) in real or (r.get("end") and datetime.fromisoformat(r["end"]).replace(tzinfo=KST) < t):
                continue
            out.append({"game": g, **r})
    return out
