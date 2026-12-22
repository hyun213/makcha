"""일정 자동 수집기. 실행: python collector/collect.py

게임마다 아래 순서로 수집원을 시도하고, 빈틈이 남아 있을 때만 다음 단계로 넘어간다.
  1단계 한국어 구조화 API → 2단계 외국어 구조화 API → 3단계 공식 공지 API 본문 해석 → 4단계 공식 웹 HTML
모두 실패하면 마지막으로 성공한 일정을 그대로 유지한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import extras as X  # noqa: E402
import sources as S  # noqa: E402
from parse import KST, norm  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data" / "schedule.json"
GAMES = json.loads((Path(__file__).parent / "games.json").read_text("utf-8"))

STAGE = {1: "한국어 구조화 API", 2: "외국어 구조화 API", 3: "공식 공지 API 본문 해석", 4: "공식 웹 HTML 해석"}

NOTE = "공식 이미지 일정표·우편 공지(옮겨 적음)"

# (단계, 수집원 이름, 함수). 해당 단계의 공개 데이터가 없는 게임은 그 단계를 건너뛴다.
PIPELINE = {
    "genshin": [(1, "HoYo 일정 API(한국어)", lambda: S.hoyo_calendar("genshin", "ko-kr")),
                (2, "HoYo 일정 API(영어)", lambda: S.hoyo_calendar("genshin", "en-us")),
                (3, "인게임 공지 API", lambda: S.hoyo_notice("genshin")),
                (4, "공식 홈페이지 뉴스", S.genshin_web),
                (3, NOTE, lambda: S.image_events("genshin"))],
    "zzz": [(1, "HoYo 일정 API(한국어)", lambda: S.hoyo_calendar("zzz", "ko-kr")),
            (2, "HoYo 일정 API(영어)", lambda: S.hoyo_calendar("zzz", "en-us")),
            (3, "인게임 공지 API", lambda: S.hoyo_notice("zzz")),
            (3, NOTE, lambda: S.image_events("zzz"))],
    "wuwa": [(3, NOTE, lambda: S.image_events("wuwa")),
             (3, "공식 홈페이지 공지 API", S.wuwa_site),
             (3, "공식 네이버 라운지 API", S.wuwa_lounge)],
    "nte": [(4, "공식 홈페이지 공지", S.nte_html),
            (3, NOTE, lambda: S.image_events("nte"))],
    "silverpalace": [(3, "공식 홈페이지 공지 API", S.silver_api),
                     (3, NOTE, lambda: S.image_events("silverpalace"))],
    "azurpromilia": [(3, "공식 공지 게시판 API", S.azur_board),
                     (3, "공식 커뮤니티 전체 API", S.azur_all),
                     (3, NOTE, lambda: S.image_events("azurpromilia"))],
    "endfield": [(3, "인게임 공지 API", S.endfield_ingame),
                 (3, "공식 홈페이지 공지 API", S.endfield_web),
                 (4, "공식 홈페이지", S.endfield_html),
                 (3, NOTE, lambda: S.image_events("endfield"))],
    "ananta": [(4, "공식 홈페이지", S.ananta_html)],
}
NEEDS = {"ananta": set(), "azurpromilia": {"event", "pickup"}}      # 그 외 게임은 버전·이벤트·픽업이 모두 있어야 완전
LOCAL = {NOTE}                              # 네트워크를 쓰지 않아 성공 여부 판단에서 제외
CAT = {"version": "버전 기간", "event": "이벤트", "pickup": "픽업"}
ALWAYS_ALL = {"silverpalace", "wuwa"}                                        # 이미지로만 공개되는 일정이 늘 존재


def same(a: S.Event, b: S.Event) -> bool:
    if a.cat == "version" or b.cat == "version":
        return a.cat == b.cat and bool(a.keys & b.keys)
    if a.cat == b.cat == "pickup" and "W-엔진" in a.title and "W-엔진" in b.title and "official" in a.keys | b.keys:
        near = lambda x, y: bool(x and y) and abs(x - y) < timedelta(days=2)  # noqa: E731
        return near(a.end, b.end) and near(a.start, b.start)      # 외부 API는 무기 이름이 공지와 다를 때가 있다
    if a.cat == b.cat == "pickup" and a.sub and a.sub == b.sub and a.end and b.end and abs(a.end - b.end) < timedelta(days=2):
        return True
    if not (a.keys & b.keys) - {"official"}:          # official은 이름이 아니라 출처 표시
        # 표기만 조금 다른 이름("다과회에선…" / "다과회에선… 이벤트")
        na, nb = norm(a.title), norm(b.title)
        alike = min(len(na), len(nb)) >= 5 and (na in nb or nb in na)
        # 한쪽이 「이름」 없이 풀어 쓴 제목일 때: 기간이 똑같고 이름 일부가 겹치면 같은 일정
        if not alike and a.cat == b.cat and a.start and a.start == b.start and a.end == b.end \
                and ("「" in a.title) != ("「" in b.title):
            alike = any(na[i:i + 3] in nb for i in range(len(na) - 2))
        if not alike:
            return False
    if a.start and b.start and not (a.end and b.end) and abs(a.start - b.start) > timedelta(days=10):
        return False
    if a.end and b.end:       # 같은 이름의 다른 회차는 따로 둔다
        return abs(a.end - b.end) < timedelta(days=2) or a.end_est or b.end_est
    return True


def merge(base: list, new: list) -> None:
    """먼저 수집한(우선순위가 높은) 값을 유지하면서 빈 곳만 채운다."""
    for ev in new:
        hit = next((x for x in base if same(x, ev)), None)
        if hit is None:
            base.append(ev)
            continue
        hit.keys |= ev.keys
        if "official" in ev.keys:
            hit.title = ev.title
        if ev.cat != "pickup" and "「" in ev.title and "「" not in hit.title and norm(ev.title) not in norm(hit.title):
            hit.title = ev.title
        if ev.cat == "pickup" and "「" in ev.title and "「" not in hit.title:
            hit.sub = hit.sub or hit.title.replace(" 픽업", "")
            hit.title = ev.title
        hit.start = hit.start or ev.start
        hit.sub = hit.sub or ("" if ev.sub in hit.title else ev.sub)
        if hit.end is None or (hit.end_est and ev.end and not ev.end_est):
            hit.end, hit.end_est, hit.day_only = ev.end, ev.end_est, ev.day_only
        if ev.url and "/news/" in ev.url and ev.url.count("/") > hit.url.count("/"):
            hit.url = ev.url


def gaps(game: str, events: list, undated: list) -> list[str]:
    t = S.now()
    live = [e for e in events if e.end and e.end > t]
    out = [f"{CAT[c]} 없음" for c in sorted(NEEDS.get(game, {"version", "event", "pickup"}) - {e.cat for e in live})]
    if undated:
        out.append(f"기간 미정 {len(undated)}건")
    return out


def run_game(g: dict, prev: dict) -> dict:
    gid, events, undated, issues, tried, extra = g["id"], [], [], [], [], {}
    for stage, label, fn in PIPELINE[gid]:
        missing = gaps(gid, events, undated)
        if events and not missing and gid not in ALWAYS_ALL and label not in LOCAL:
            continue
        rec = {"stage": stage, "label": label, "why": ", ".join(missing) if tried else ""}
        S.MISSED.n = 0
        try:
            b = fn()
            new = [e for e in b.events if not e.end or e.end > S.now() - timedelta(days=2)]
            for e in new:
                e.src = (stage, label)
            dedup: list = []
            merge(dedup, new)
            merge(events, dedup)
            for u in b.undated:
                if not any(u.keys & x.keys for x in undated):
                    undated.append(u)
            undated = [u for u in undated if not any(same(u, e) for e in events)]
            issues += b.issues
            extra |= b.extra
            rec |= {"ok": True, "count": len(new)} | ({"missed": S.MISSED.n} if S.MISSED.n else {})
        except Exception as e:  # noqa: BLE001 - 한 수집원의 실패가 전체를 멈추면 안 된다
            rec |= {"ok": False, "error": str(e)[:200]}
        tried.append(rec)

    after_maintenance(events)
    ok = any(r["ok"] for r in tried if r["label"] not in LOCAL) and (bool(events) or gid == "ananta")
    stamp = S.now().isoformat(timespec="seconds")
    issues += [{"title": u.title, "url": u.url, "reason": "아직 기간이 공개되지 않음"} for u in undated]
    old = (prev.get("status") or {}).get(gid, {})
    status = {"ok": ok, "tried": tried, "gaps": gaps(gid, events, []), "issues": issues,
              "lastSuccess": stamp if ok else old.get("lastSuccess")}
    if extra.get("release") or old.get("release"):
        status["release"] = extra.get("release") or old.get("release")
    fresh = S.now() - timedelta(days=2)
    kept = [e for e in prev.get("events", []) if e["game"] == gid and (not e["end"] or datetime.fromisoformat(e["end"]) > fresh)]
    rows = kept or [to_json(e) for e in events]
    if ok:
        rows = [to_json(e) for e in events]
        # 일부 수집원이 끊겼거나 공지 몇 건을 받지 못했으면 거기서만 나오던 일정은 이전 값을 유지한다
        down = {r["label"] for r in tried if not r["ok"] or r.get("missed")}
        kept = [e for e in kept if e["source"] in down and not any(covers(r, e) for r in rows)]
        rows = [r for r in rows if not same_pickup(r, kept)] + kept
    return {"status": status, "events": [show_name(r) for r in add_rotations(gid, rows)]}


def after_maintenance(events: list) -> None:
    """외부 API는 "업데이트 후" 시작을 점검 중 시각으로 적으므로 점검 종료 시각으로 맞춘다."""
    for v in [e for e in events if e.cat == "version" and e.start]:
        for e in events:
            if e.cat in ("event", "pickup", "pass") and e.start and timedelta(0) < v.start - e.start <= timedelta(hours=6):
                e.start = v.start


CYCLE = "초기화 주기로 계산"


def add_rotations(gid: str, rows: list[dict]) -> list[dict]:
    """공지에 없는 주기 콘텐츠를 채운다. 수집한 값이 있으면 그것을 쓴다."""
    rows = [r for r in rows if r["source"] != CYCLE]
    for e in S.rotations(gid, S.now()):
        if not any(norm(e.title) in norm(r["title"]) and r["end"] and abs(datetime.fromisoformat(r["end"]) - e.end) < timedelta(days=2)
                   for r in rows):
            e.src = (4, CYCLE)
            rows.append(to_json(e))
    return rows


# 외부 API가 아직 이름을 모르는 픽업. 기간이 같은 공개 정보로 확인한 것만 적는다.
UNNAMED = {("zzz", "미공개 에이전트 픽업", "2027-01-21"): "카프카"}


def show_name(r: dict) -> dict:
    """픽업을 화면에 보일 캐릭터(무기) 이름과 종류를 붙인다."""
    if r["cat"] != "pickup":
        return r
    t, quote, sub = r["title"], re.search(r"「([^」]+)」", r["title"]), r.get("sub", "")
    name = kind = ""
    m = re.match(r"(.+?) (캐릭터|무기|에이전트|W-엔진) 픽업$", t)
    if m:
        name, kind = UNNAMED.get((r["game"], t, (r["end"] or "")[:10]), m.group(1)), m.group(2).replace("에이전트", "캐릭터")
    elif re.search(r"블라인드 박스|별을 줍는 밤|여정이 남긴", t):
        return r
    elif re.search(r"무기|신청|독백|아크 픽업|인연 관측", t):
        kind = "아크" if "아크" in t else "영자" if "관측" in t else "독백" if "독백" in t else "무기"
        name = sub or (quote.group(1) if quote else "")
    elif sub:
        name, kind = sub, "캐릭터"
    elif "한정 보드" in t and quote:
        name, kind = quote.group(1), "캐릭터"
    if name and name != "미공개":
        r["name"], r["kind"] = name, kind
    return r


def covers(new: dict, old: dict) -> bool:
    """이전 일정이 이번에 다른 수집원에서 받은 일정과 같은 것인지."""
    if new["id"] == old["id"]:
        return True
    if new["cat"] != old["cat"]:
        return False
    if new["cat"] == "version" or norm(new["title"]) == norm(old["title"]):
        return new["end"] == old["end"] or bool(new.get("endEst") or old.get("endEst"))
    if new["cat"] == "pickup" and new["end"] == old["end"] and "W-엔진" in new["title"] and "W-엔진" in old["title"]:
        return (new["start"] or "")[:10] == (old["start"] or "")[:10]
    return new["cat"] == "pickup" and (new["start"], new["end"]) == (old["start"], old["end"]) and new.get("sub") == old.get("sub")


def same_pickup(new: dict, kept: list[dict]) -> bool:
    """예비 수집원의 픽업이, 유지하기로 한 더 자세한 픽업(캐릭터별)과 같은 것인지."""
    names = [n for n in new.get("sub", "").split(", ") if n]
    if new["cat"] != "pickup" or not names or not new["end"]:
        return False
    end = datetime.fromisoformat(new["end"])
    titles = [e["title"] for e in kept if e["cat"] == "pickup" and e["end"]
              and abs(datetime.fromisoformat(e["end"]) - end) < timedelta(days=2)]
    return all(any(n in t for t in titles) for n in names)


def to_json(e: S.Event) -> dict:
    iso = lambda d: d.astimezone(KST).isoformat(timespec="minutes") if d else None  # noqa: E731
    day = (e.end or e.start).astimezone(KST).strftime("%Y%m%d")
    # 같은 이벤트는 수집할 때마다 같은 id를 가져야 브라우저의 완료 체크가 유지된다
    uid = hashlib.sha1(f"{e.game}|{e.cat}|{norm(e.title)}|{day if not e.end_est else 'est'}".encode()).hexdigest()[:12]
    r = {"id": uid, "game": e.game, "cat": e.cat, "title": e.title, "start": iso(e.start), "end": iso(e.end),
         "url": e.url, "stage": e.src[0], "source": e.src[1]}
    if e.sub:
        r["sub"] = e.sub
    if e.end_est:
        r["endEst"] = True
    if e.day_only:
        r["dayOnly"] = True
    return r


def main() -> int:
    prev = json.loads(OUT.read_text("utf-8")) if OUT.exists() else {}
    with ThreadPoolExecutor(len(GAMES)) as ex:
        res = dict(zip([g["id"] for g in GAMES], ex.map(lambda g: run_game(g, prev), GAMES)))
    try:
        art = {k: {"icon": v["icon"]} for k, v in {**prev.get("art", {}), **S.app_art(GAMES)}.items() if v.get("icon")}
    except Exception as e:  # noqa: BLE001 - 그림이 없어도 일정은 갱신한다
        art = prev.get("art", {})
        print("앱 아이콘을 받지 못함:", str(e)[:120])
    events = sorted((e for r in res.values() for e in r["events"] if e["end"] or e["start"]),
                    key=lambda e: (e["end"] or "9999", e["game"], e["title"]))
    debut = X.mark_reruns(events, prev)
    data = {"generatedAt": S.now().astimezone(KST).isoformat(timespec="seconds"), "stages": STAGE, "games": GAMES, "art": art,
            "status": {k: r["status"] for k, r in res.items()}, "events": events,
            "forecast": X.forecast(events, S.now()), "live": X.collect(GAMES, events, prev), "debut": debut}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, OUT)
    for g in GAMES:
        st = res[g["id"]]["status"]
        path = " → ".join(f"{r['stage']}단계 {r['label']}({r['count'] if r['ok'] else '실패'})" for r in st["tried"])
        print(f"{'OK  ' if st['ok'] else 'FAIL'} {g['name']}: 일정 {len(res[g['id']]['events'])}건 | {path}"
              + (f" | 남은 빈틈: {', '.join(st['gaps'])}" if st["gaps"] else ""))
        lv = data["live"][g["id"]]
        print(f"       다음 방송: {lv.get('next') or lv.get('note')} | 코드 {len(lv.get('codes', []))}개")
        for r in st["tried"]:
            if not r["ok"]:
                print("       ", r["error"])
    # 한 게임도 수집하지 못했을 때만 실패로 처리(일부 실패는 이전 데이터로 유지)
    return 0 if any(r["status"]["ok"] for r in res.values()) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
