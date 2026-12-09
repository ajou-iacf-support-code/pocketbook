"""연구비 규정 포켓북 - 소식 자동 수집기

GitHub Actions가 하루 3번 실행합니다. 각 사이트에서 '제목·날짜·링크'만 모아
저장소 맨 위의 news.json 파일로 저장합니다(본문은 가져오지 않습니다).

수집 대상을 바꾸려면 아래 SOURCES 목록만 고치면 됩니다.
"""
import json, re, sys, time, datetime as dt
from pathlib import Path
from urllib.parse import urljoin, quote
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

OUT = Path(__file__).resolve().parent.parent / "news.json"
KST = dt.timezone(dt.timedelta(hours=9))
KEEP = 30           # 출처별로 보관할 최대 글 수
DETAIL_MAX = 12     # 한 번 실행에 날짜를 찾으려고 여는 상세 페이지 최대 수(출처별)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

# 한국연구재단 보도자료 목록 주소를 알게 되면 여기에 넣으세요.
# 비워 두거나 접속이 막히면 뉴스 검색(한국연구재단 기사)으로 대신합니다.
NRF_URL = ""

SOURCES = [
    # group: gen = ① 산학협력 일반 소식, ajou = ② 아주대 산단 소식
    {"key": "ajou", "group": "ajou", "name": "아주대 산단 공지",
     "url": "https://www.ajou.ac.kr/iacf/info/notice.do?mode=list&articleLimit=20&article.offset=0",
     "link": r"articleNo=\d+", "list_date": False, "pin_word": "공지",
     "home": "https://www.ajou.ac.kr/iacf/info/notice.do"},
    {"key": "moe", "group": "gen", "name": "교육부",
     "url": "https://www.moe.go.kr/boardCnts/listRenew.do?boardID=294&m=020402&s=moe",
     "link": None, "list_date": True,
     "view": "https://www.moe.go.kr/boardCnts/viewRenew.do?boardID=294&boardSeq={seq}&lev=0&m=020402&s=moe",
     "home": "https://www.moe.go.kr/boardCnts/listRenew.do?boardID=294&m=020402&s=moe"},
    {"key": "msit", "group": "gen", "name": "과기정통부",
     "url": "https://www.msit.go.kr/bbs/list.do?sCode=user&mPid=208&mId=307",
     "link": r"nttSeqNo=\d+", "list_date": True,
     "home": "https://www.msit.go.kr/bbs/list.do?sCode=user&mPid=208&mId=307"},
    {"key": "nrf", "group": "gen", "name": "한국연구재단",
     "url": NRF_URL, "link": None, "list_date": True,
     "rss": "https://news.google.com/rss/search?q=" + quote('"한국연구재단" when:30d') + "&hl=ko&gl=KR&ceid=KR:ko",
     "home": "https://www.nrf.re.kr"},
]

DATE_RE = re.compile(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")
LABEL_DATE_RE = re.compile(r"(작성일|등록일|게시일|등록일자|작성일자|게시일자)\s*[:：]?\s*(20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2})")
NOISE = re.compile(r"\s*(새\s*글|새글|NEW|첨부파일|첨부|파일\s*있음|자세히\s*보기|N)\s*$", re.I)

S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})


def now_kst():
    return dt.datetime.now(KST)


def norm_date(text):
    m = DATE_RE.search(text or "")
    if not m:
        return ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return dt.date(y, mo, d).isoformat()
    except ValueError:
        return ""


def get(url):
    r = S.get(url, timeout=25)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding
    if "Web firewall" in r.text or "contrary to the Web firewall" in r.text:
        raise RuntimeError("사이트 방화벽이 자동 접속을 차단함")
    return r.text


def clean_title(s):
    s = re.sub(r"\s+", " ", s or "").strip()
    for _ in range(3):
        s = NOISE.sub("", s).strip()
    return s


def row_of(a):
    for name in ("tr", "li"):
        p = a.find_parent(name)
        if p is not None:
            return p
    return a.parent


def parse_list(src, html):
    soup = BeautifulSoup(html, "html.parser")
    items, seen = [], set()
    if src.get("link"):
        anchors = [a for a in soup.find_all("a", href=True) if re.search(src["link"], a["href"])]
    else:
        # 링크 주소가 '#'인 게시판(교육부): 표의 행마다 제목 링크를 찾는다
        anchors = []
        for tr in soup.select("tbody tr"):
            a = max(tr.find_all("a"), key=lambda x: len(x.get("title") or x.get_text(strip=True)), default=None)
            if a is not None:
                anchors.append(a)
    for a in anchors:
        inner = a.select_one(".title, .tit, .subject, strong, p")
        title = clean_title(a.get("title") or (inner.get_text(" ", strip=True) if inner else a.get_text(" ", strip=True)))
        title = re.sub(r"\s*부서\s*담당자\s*연락처.*$", "", title)
        if len(title) < 4:
            continue
        row = row_of(a)
        rtext = row.get_text(" ", strip=True) if row else ""
        href = a.get("href") or ""
        if src.get("view"):
            blob = str(row) if row else str(a)
            m = re.search(r"boardSeq\D{0,6}(\d{4,})", blob) or re.search(r"\(\s*'?(\d{5,})'?", blob)
            url = src["view"].format(seq=m.group(1)) if m else src["home"]
        elif href and not href.startswith(("#", "javascript")):
            url = urljoin(src["url"], href)
            url = re.sub(r"&?article\.offset=\d+|&?articleLimit=\d+", "", url)
        else:
            url = src["home"]
        key = url if url != src["home"] else title
        if key in seen:
            continue
        seen.add(key)
        first = (row.find(["td", "th"]) if row else None)
        pin = bool(src.get("pin_word") and first and src["pin_word"] in first.get_text(strip=True))
        items.append({"t": title, "u": url, "d": norm_date(rtext) if src.get("list_date") else "", "pin": pin})
    return items


def detail_date(url):
    html = get(url)
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    m = LABEL_DATE_RE.search(text)
    return norm_date(m.group(2)) if m else norm_date(text)


def parse_rss(xml):
    root = ET.fromstring(xml)
    out = []
    for it in root.iter("item"):
        t = clean_title(it.findtext("title") or "")
        u = (it.findtext("link") or "").strip()
        pd = it.findtext("pubDate") or ""
        d = ""
        try:
            d = dt.datetime.strptime(pd[:25].strip(), "%a, %d %b %Y %H:%M:%S").replace(tzinfo=dt.timezone.utc).astimezone(KST).date().isoformat()
        except ValueError:
            pass
        src = it.find("source")
        press = (src.text or "").strip() if src is not None else ""
        if press and t.endswith(" - " + press):
            t = t[: -len(" - " + press)]
        if t and u.startswith("https://"):
            out.append({"t": t, "u": u, "d": d, "pin": False, "via": press})
    return out


def collect(src, old_items):
    cache = {i["u"]: i.get("d", "") for i in old_items if i.get("d")}
    note = ""
    items = []
    if src.get("url"):
        try:
            items = parse_list(src, get(src["url"]))
            if not items:
                raise RuntimeError("목록에서 글을 찾지 못함(화면 구조 변경 가능)")
        except Exception as e:  # noqa: BLE001
            if not src.get("rss"):
                raise
            note = f"직접 수집 실패({e}) → 뉴스 검색으로 대체"
            items = []
    if not items and src.get("rss"):
        items = parse_rss(get(src["rss"]))
        note = note or "뉴스 검색(언론 보도)으로 수집"
    opened = 0
    for it in items:
        if not it["d"] and it["u"] in cache:
            it["d"] = cache[it["u"]]
        if not it["d"] and it["u"] != src["home"] and opened < DETAIL_MAX:
            opened += 1
            try:
                it["d"] = detail_date(it["u"])
                time.sleep(0.5)
            except Exception:  # noqa: BLE001
                pass
    return items[:KEEP], note


def main():
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            old = {}
    old_items = old.get("items", [])
    result = {"updated": now_kst().isoformat(timespec="minutes"), "sources": {}, "items": []}
    for src in SOURCES:
        prev = [i for i in old_items if i.get("src") == src["key"]]
        try:
            items, note = collect(src, prev)
            for i in items:
                i.update({"src": src["key"], "g": src["group"]})
            result["items"] += items
            result["sources"][src["key"]] = {"name": src["name"], "group": src["group"], "ok": True,
                                             "count": len(items), "note": note, "home": src["home"]}
            print(f"[OK] {src['name']}: {len(items)}건 {note}")
        except Exception as e:  # noqa: BLE001
            # 실패하면 지난번에 모은 글을 그대로 둔다
            result["items"] += prev
            result["sources"][src["key"]] = {"name": src["name"], "group": src["group"], "ok": False,
                                             "count": len(prev), "note": str(e)[:200], "home": src["home"]}
            print(f"[실패] {src['name']}: {e}", file=sys.stderr)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = sum(1 for s in result["sources"].values() if s["ok"])
    print(f"완료: {ok}/{len(SOURCES)}개 출처 성공, 총 {len(result['items'])}건")
    if ok == 0:
        sys.exit(1)  # 전부 실패하면 GitHub가 관리자에게 알림 메일을 보냄


if __name__ == "__main__":
    main()
