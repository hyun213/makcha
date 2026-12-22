"""공지 본문(한국어)에서 일정 기간을 읽어 내는 해석기. 표준 라이브러리만 사용."""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
UTC8 = timezone(timedelta(hours=8))


# ---------------------------------------------------------------- 텍스트 변환

def html_to_text(src: str) -> str:
    s = html.unescape(src or "")
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", s)
    s = re.sub(r"(?i)<br\b[^>]*>|</(p|div|li|tr|td|h\d|section)>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    return clean_text(s)


def clean_text(s: str) -> str:
    s = re.sub(r"[\u200b-\u200d\ufeff\u2060]", "", s).replace("\xa0", " ").replace("\u3000", " ")
    s = s.replace("｢", "「").replace("｣", "」")
    # 공식 공지의 오타 보정: "2026년 12 22일" -> "2026년 12월 22일"
    s = re.sub(r"(\d{4}\s*년\s*\d{1,2})\s+(\d{1,2}\s*일)", r"\1월 \2", s)
    s = re.sub(r"[ \t\r]+", " ", s)
    return "\n".join(x for x in (ln.strip() for ln in s.split("\n")) if x)


def naver_to_text(contents: str) -> str:
    """네이버 라운지의 스마트에디터 JSON 본문에서 문단 텍스트만 추출."""
    out: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("@ctype") == "paragraph":
                out.append("".join(n.get("value", "") for n in (o.get("nodes") or [])))
            else:
                for v in o.values():
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(json.loads(contents))
    return clean_text("\n".join(out))


# ------------------------------------------------------------------ 날짜 해석

@dataclass
class Ctx:
    """날짜 해석에 필요한 배경 정보."""
    pub: datetime                      # 공지 게시 시각(연도 추정 기준)
    tz: timezone = KST                 # 시간대 표기가 없을 때의 기본값
    server_tz: timezone = UTC8         # "서버 시간" 표기의 시간대
    vstart: datetime | None = None     # 현재 버전 시작(점검 종료)
    vend: datetime | None = None       # 현재 버전 종료(다음 점검 시작)
    vend_est: bool = False             # 버전 종료가 예상값인지
    versions: dict[str, tuple] = field(default_factory=dict)  # "7.3" -> (start, end, est)


@dataclass
class Period:
    start: datetime | None = None
    end: datetime | None = None
    end_est: bool = False
    start_day_only: bool = False
    end_day_only: bool = False


_DATE = (r"(?:(?P<y>\d{4}|\d{2})\s*[년/.\-]\s*)?(?P<m>\d{1,2})\s*[월/.\-]\s*(?P<d>\d{1,2})"
         r"(?!\d)\s*일?(?:\s*\([월화수목금토일]\))?")
_TIME = (r"(?P<ap>오전|오후|낮|밤|새벽)?\s*(?P<H>\d{1,2})"
         r"(?::(?P<M>\d{2})(?::\d{2})?|\s*시(?:\s*(?P<M2>\d{1,2})\s*분)?)")
RE_DT = re.compile(_DATE + r"(?:\s*" + _TIME + r")?")
RE_TIME_ONLY = re.compile(r"^\D{0,3}" + _TIME)
RE_SPLIT = re.compile(r"\s*[~∼〜～–—]\s*")
RE_PERMANENT = re.compile(r"영구|상시")
RE_OPEN_END = re.compile(r"별도 안내|소진|x 버전|이후 종료")
RE_AFTER = re.compile(r"(업데이트|서버 오픈|점검|오픈)\s*(완료|종료)?\s*(이후|후)")
RE_BEFORE = re.compile(r"버전[^~]*?(종료|전)|점검\s*(시작\s*)?전|업데이트\s*전")
RE_WHOLE = re.compile(r"버전\s*(업데이트\s*)?기간")
RE_VER = re.compile(r"(\d{1,2}\.\d)\s*버전")


def _tz_of(text: str, ctx: Ctx) -> timezone:
    if re.search(r"KST|UTC\s*\+\s*9|한국\s*시간|한국 표준시", text):
        return KST
    if re.search(r"UTC\s*\+\s*8", text):
        return UTC8
    if "서버 시간" in text:
        return ctx.server_tz
    return ctx.tz


def _hm(m: re.Match) -> tuple[int, int] | None:
    if m.group("H") is None:
        return None
    h, mi, ap = int(m.group("H")), int(m.group("M") or m.group("M2") or 0), m.group("ap")
    if ap in ("오후", "낮", "밤") and h < 12 and not (ap == "낮" and h == 11):
        h += 12
    if ap in ("오전", "새벽") and h == 12:
        h = 0
    return h, mi


def _infer_year(month: int, day: int, near: datetime) -> int:
    """연도가 없으면 기준 시각에 가장 가까운 연도를 고른다(연말연시 처리)."""
    best = None
    for y in (near.year - 1, near.year, near.year + 1):
        try:
            delta = (datetime(y, month, day) - near.replace(tzinfo=None)).days
        except ValueError:
            continue
        # 공지는 대개 앞으로의 일정을 다루므로 과거 쪽에 약간의 벌점을 준다
        score = delta if delta >= 0 else -delta * 1.5
        if best is None or score < best[0]:
            best = (score, y)
    return best[1] if best else near.year


def _find_dt(text: str) -> re.Match | None:
    """날짜 검색. "7.3 버전" 같은 버전 번호를 7월 3일로 읽지 않도록 먼저 가린다."""
    return RE_DT.search(RE_VER.sub("버전", text))


def _to_dt(m: re.Match, tz, near: datetime) -> tuple[datetime, bool] | None:
    mo, d = int(m.group("m")), int(m.group("d"))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    y = m.group("y")
    year = (int(y) + 2000 if y and len(y) == 2 else int(y)) if y else _infer_year(mo, d, near)
    hm = _hm(m)
    try:
        base = datetime(year, mo, d, tzinfo=tz)
    except ValueError:
        return None
    if hm is None:
        return base, True
    if hm[0] > 24 or hm[1] > 59:
        return None
    return base + timedelta(hours=hm[0], minutes=hm[1]), False


def _version(text: str, ctx: Ctx):
    m = RE_VER.search(text)
    if m:
        v = ctx.versions.get(m.group(1))
        return v if v else (None, None, False)
    return ctx.vstart, ctx.vend, ctx.vend_est


def parse_range(text: str, ctx: Ctx) -> Period | None:
    """'A ~ B' 한 줄을 해석한다. 기간 한정이 아니거나 해석할 수 없으면 None."""
    tz = _tz_of(text, ctx)
    parts = RE_SPLIT.split(text, maxsplit=1)
    if len(parts) == 1:
        if RE_WHOLE.search(text) and not RE_PERMANENT.search(text):
            s, e, est = _version(text, ctx)
            return Period(s, e, est) if e else None
        return None
    left, right = parts
    # "KST"가 한쪽에만 붙어 있으면 양쪽에 적용되고, 각각 붙어 있으면 각각 적용
    ltz = _tz_of(left, ctx) if re.search(r"KST|UTC|서버 시간", left) else tz
    p = Period()

    lm = _find_dt(left)
    got = _to_dt(lm, ltz, ctx.pub) if lm else None
    if got:
        p.start, p.start_day_only = got
        if p.start_day_only and RE_AFTER.search(left):
            vs = ctx.vstart
            for v in ctx.versions.values():
                if v[0] and v[0].astimezone(ltz).date() == p.start.date():
                    vs = v[0]
            if vs and vs.astimezone(ltz).date() == p.start.date():
                p.start, p.start_day_only = vs, False
    elif RE_AFTER.search(left):
        p.start = _version(left, ctx)[0]

    if RE_PERMANENT.search(right) or RE_OPEN_END.search(right):
        return None
    rm = _find_dt(right)
    got = _to_dt(rm, tz, p.start or ctx.pub) if rm else None
    if got:
        p.end, p.end_day_only = got
        if p.end_day_only:
            p.end += timedelta(hours=23, minutes=59)
    elif RE_BEFORE.search(right):
        _, p.end, p.end_est = _version(right, ctx)
    else:
        tm = RE_TIME_ONLY.search(right)
        if tm and p.start and not p.start_day_only:
            h, mi = _hm(tm)
            p.end = p.start.replace(hour=0, minute=0) + timedelta(hours=h, minutes=mi)
    if p.end is None or (p.start and p.end <= p.start):
        return None
    return p


# ------------------------------------------------------------------ 본문 구조

RE_LABEL = re.compile(
    r"^[^\w\[(「]*[\[(]?\s*(?:이벤트|오픈|개방|기원|축원|콘텐츠 개방|시즌 플레이|보상 획득|"
    r"설문\s*조사(?: 작성)?|시즌|시즌 업데이트|진행)\s*(?:기간|시간|일정|업데이트)(?!은|는|에|이|을|동안| 동안)"
    r"\s*[\])〓✦:： ]*(?P<rest>.*)$")
RE_SKIP_REGION = re.compile(r"Americas|Europe|북미|유럽")


@dataclass
class Found:
    heading: str
    period: Period
    body: str


def find_periods(text: str, ctx: Ctx, title: str, heading_re: re.Pattern | None = None) -> list[Found]:
    """본문에서 '이벤트 기간' 류의 항목을 모두 찾는다.

    heading_re가 있으면 한 공지에 여러 이벤트가 실린 것으로 보고, 기간 바로 위의 제목 줄을 이름으로 쓴다.
    """
    lines = text.split("\n")
    out: list[Found] = []
    heads = [i for i, ln in enumerate(lines)
             if heading_re and heading_re.search(ln) and not RE_LABEL.match(ln) and len(ln) < 110]
    for i, ln in enumerate(lines):
        m = RE_LABEL.match(ln)
        if not m:
            continue
        values: list[str] = []
        rest = m.group("rest").strip()
        if rest:
            values.append(rest)
        else:
            nxt = lines[i + 1:i + 9]
            if len(nxt) >= 2 and not RE_SPLIT.search(nxt[0]) and RE_AFTER.search(nxt[0]) \
                    and len(nxt[0]) < 30 and RE_DT.match(nxt[1]):
                values.append(nxt[0] + " ~ " + nxt[1])       # 시작/종료가 두 줄로 나뉜 표
            else:
                for v in nxt:
                    if RE_SKIP_REGION.search(v) or RE_LABEL.match(v):
                        break
                    if RE_SPLIT.search(v) and (RE_DT.search(v) or RE_BEFORE.search(v)):
                        values.append(v)
                    elif values:
                        break
                    elif RE_WHOLE.search(v) and len(v) < 60:
                        values.append(v)
                        break
                    elif not re.search(r"서버|Asia", v) and v is not nxt[0]:
                        break
        head_i = max((h for h in heads if h < i), default=None)
        heading = lines[head_i] if head_i is not None else title
        stop = min((h for h in heads if h > i), default=min(len(lines), i + 14))
        body = "\n".join(lines[head_i if head_i is not None else 0:stop])
        for v in values:
            p = parse_range(v, ctx)
            if p:
                out.append(Found(heading, p, body))
    return out


RE_MAINT = re.compile(r"점검\s*(?:기간|시간|일시)\s*[\])〓✦:： ]*(?P<rest>.*)$")


def find_maintenance(text: str, ctx: Ctx) -> tuple[datetime, datetime] | None:
    """업데이트 점검의 시작·종료 예정 시각."""
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        m = RE_MAINT.search(ln)
        if not m:
            continue
        cands = [m.group("rest")] if RE_SPLIT.search(m.group("rest")) else lines[i + 1:i + 4]
        for c in cands:
            p = parse_range(c, ctx)
            if p and p.start and not p.start_day_only and p.end - p.start < timedelta(hours=24):
                return p.start, p.end
    return None


# ------------------------------------------------------------------ 이름·분류

def tidy_title(s: str) -> str:
    s = s.replace("\\n", " ").replace("\n", " ")
    s = re.sub(r"^\s*(?:[●○■◆◇·•▼✦※]|\d{1,2}\.(?!\d))\s*", "", s)
    s = re.sub(r"^\[(?:인게임|웹|웹이벤트)\]\s*", "", s)
    s = re.sub(r"\s*\((?:\d{2,4}/)?\d{1,2}/\d{1,2}[^)]*\)\s*$", "", s)
    s = re.sub(r"^\[([^\]]+)\]", r"「\1」", s)
    s = re.sub(r"\s*(?:이벤트\s*)?(?:설명|안내|오프닝|개방|오픈!?)\s*$", "", s).strip()
    s = re.sub(r"^(「[^」]+」)\s*이벤트\s*[:：].*$", r"\1", s)
    s = re.sub(r"^(「[^」]+」)\s*——.*웹.*$", r"\1 웹 이벤트", s)
    s = re.sub(r"^콘텐츠 업데이트 후,\s*(「[^」]+」).*$", r"\1", s)
    s = re.sub(r"^심연 업데이트\s*[–-]\s*(.+)$", r"「\1」", s)
    s = re.sub(r"^신규\s+(.*?)\s*출시$", r"\1", s)
    s = re.sub(r"^(?:기간 한정 )?이벤트\s+(「[^」]+」)$", r"\1", s)
    return re.sub(r"\s+", " ", s).strip(" :-|")


RE_FEATURED = re.compile(
    r"(?:한정|이번|UP)?\s*(?:[56]성|★\s*5|S급)\s*(?:캐릭터|오퍼레이터|무기|동기|에이전트|W-엔진|아크|영자)\s*"
    r"((?:[「\[][^」\]]{1,40}[」\]][,\s]*(?:및\s*)?)+)")


def featured(body: str) -> str:
    """픽업 본문에서 확률이 오르는 최고 등급 이름을 뽑는다."""
    m = RE_FEATURED.search(body)
    if not m:
        return ""
    names = []
    for n in re.findall(r"[「\[]([^」\]]+)[」\]]", m.group(1)):
        n = re.sub(r"\(.*?\)", "", n).strip()
        n = re.sub(r"^.*\S·(?=\S)", "", n)      # "부활한 얼음 왕관·아나스타샤" -> "아나스타샤" ("양양 · 현령"은 유지)
        if n and n not in names:
            names.append(n)
    return ", ".join(names[:3])


def norm(s: str) -> str:
    """이름 비교용 정규화. 괄호 안의 고유 이름이 있으면 그것만 사용."""
    m = re.search(r"「([^」]+)」", s)
    s = m.group(1) if m else re.sub(r"(기간 한정|이벤트|안내|출석)", "", s)
    return re.sub(r"[\W_]+", "", s).lower()
