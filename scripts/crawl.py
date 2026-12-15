"""연구비 규정 포켓북 - 소식 자동 수집기

GitHub Actions가 하루 2번(08시·14시) 실행합니다. 각 사이트에서 '제목·날짜·링크(신문기사는 썸네일 주소)'만
모아 저장소 맨 위의 news.json 파일로 저장합니다(본문은 가져오지 않습니다).

소식 메뉴 구성(그룹)
  iris : IRIS 사업공고   - 범부처통합연구지원시스템 사업공고(접수중)
  gov  : 정부 보도자료   - 과기정통부, 교육부, 산업통상부
  rnd  : R&D 뉴스        - 전국 대학·연구 관련 R&D 신문기사

실행 방법
  python scripts/crawl.py              모든 출처
  python scripts/crawl.py --only iris  한 출처만(시험용)
"""
import json, re, sys, time, datetime as dt
from pathlib import Path
from urllib.parse import urljoin, quote, urlparse, parse_qs
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

OUT = Path(__file__).resolve().parent.parent / "news.json"
KST = dt.timezone(dt.timedelta(hours=9))
KEEP = 30           # 출처별로 보관할 최대 글 수
DETAIL_MAX = 12     # 한 번 실행에 날짜를 찾으려고 여는 상세 페이지 최대 수(출처별)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def google_rss(q):
    return "https://news.google.com/rss/search?q=" + quote(q) + "&hl=ko&gl=KR&ceid=KR:ko"


def bing_rss(q):
    return "https://www.bing.com/news/search?q=" + quote(q) + "&format=rss&setlang=ko&cc=KR"


SOURCES = [
    {"key": "iris", "group": "iris", "name": "IRIS 사업공고",
     # 범부처통합연구지원시스템 > 사업공고(접수중). 목록이 화면 HTML에 들어 있어 바로 읽을 수 있음
     "kind": "board", "url": "https://www.iris.go.kr/contents/retrieveBsnsAncmBtinSituListView.do",
     "link": None, "list_date": True, "need_date": True, "deadline": True, "pages": 3, "via_sel": ".inst_title",
     # 목록 링크는 f_bsnsAncmBtinSituListForm_view('025217','ancmIng') 형태 → 공고번호로 상세 주소를 만든다
     "view": "https://www.iris.go.kr/contents/retrieveBsnsAncmView.do?ancmId={seq}&ancmPrg=",
     "home": "https://www.iris.go.kr/contents/retrieveBsnsAncmBtinSituListView.do"},
    {"key": "msit", "group": "gov", "name": "과기정통부",
     "kind": "board", "url": "https://www.msit.go.kr/bbs/list.do?sCode=user&mPid=208&mId=307",
     "link": r"nttSeqNo=\d+", "list_date": True,
     "home": "https://www.msit.go.kr/bbs/list.do?sCode=user&mPid=208&mId=307"},
    {"key": "moe", "group": "gov", "name": "교육부",
     "kind": "board", "url": "https://www.moe.go.kr/boardCnts/listRenew.do?boardID=294&m=020402&s=moe",
     "link": None, "list_date": True,
     "view": "https://www.moe.go.kr/boardCnts/viewRenew.do?boardID=294&boardSeq={seq}&lev=0&m=020402&s=moe",
     "home": "https://www.moe.go.kr/boardCnts/listRenew.do?boardID=294&m=020402&s=moe"},
    {"key": "motir", "group": "gov", "name": "산업통상부",
     # 알림/소식 > 보도자료 > 보도·참고자료 (2025년 산업통상자원부 → 산업통상부, 주소 motir.go.kr)
     "kind": "board", "url": "https://www.motir.go.kr/kor/article/ATCL3f49a5a8c",
     "link": r"/kor/article/ATCL3f49a5a8c/\d+/view", "list_date": True, "clean_query": True,
     "home": "https://www.motir.go.kr/kor/article/ATCL3f49a5a8c"},
    # 2026-12-15 R&D 뉴스 메뉴 삭제로 수집 중단 ("off": True). 다시 쓰려면 이 줄만 지우면 됨
    {"key": "rnd", "group": "rnd", "name": "R&D 뉴스", "off": True,
     # 여러 주제로 넓게 모은 뒤, 제목·요약에 R&D 관련 낱말이 있는 기사만 남긴다(RND_KW, RND_NO)
     "kind": "news", "filter": True, "keep": 40,
     "queries": [("산학협력단 when:7d", "산학협력단"),
                 ("국가연구개발 when:7d", "국가연구개발"),
                 ("R&D 예산 when:7d", "R&D 예산"),
                 ("대학 연구팀 개발 when:7d", "대학 연구팀 개발"),
                 ("연구성과 교수 연구진 when:7d", "교수 연구진 연구성과"),
                 ("기술이전 대학 when:14d", "대학 기술이전"),
                 ("과학기술 연구개발 정책 when:7d", "과학기술 연구개발 정책"),
                 # 아주대 기사: 아주대 홈페이지(아주뉴스)는 해외 서버 접속을 막아 뉴스 검색으로 대신 모음
                 ('"아주대" 교수 when:14d', "아주대 교수"),
                 ('"아주대" 연구팀 when:14d', "아주대 연구팀"),
                 ('"아주대" 연구 when:14d', "아주대학교 연구"),
                 ('"아주대" 산학협력 OR 기술이전 OR 창업 when:30d', "아주대 산학협력")],
     "home": "https://news.google.com/search?q=" + quote("산학협력단") + "&hl=ko&gl=KR&ceid=KR:ko"},
]

# R&D 뉴스 거르기: 아래 낱말이 제목이나 요약에 있어야 포함, RND_NO 낱말이 제목에 있으면 제외
RND_KW = re.compile(r"(연구개발|R\s*[&＆]\s*D|연구비|산학협력|산학연|기술이전|기술사업화|연구성과|연구팀|연구진|연구소|연구원|연구재단|"
                    r"과학기술|기초연구|원천기술|국책과제|국가과제|연구과제|연구중심|실험실|논문|특허|공동연구|융합연구|"
                    r"글로컬|RISE|라이즈|BK21|과기정통부|과기부|교육부|대학원생|박사후|포닥|연구자)", re.I)
AJOU_OK = re.compile(r"(연구팀|연구진|연구소|연구단|연구센터|공동연구|연구|개발|규명|논문|게재|산학|기술이전|사업화|특허|창업|선정|수주|R\s*&\s*D)")
# 사진 설명을 제목으로 잘못 가져온 경우(예: '○○○ 박사(앞쪽)와 ○○○ 교수. 아주대 제공.')와 인물 동정 기사
CAPTION = re.compile(r"(\((앞|뒤|왼|오른)[쪽줄]?\)|\(사진\)|사진\s*=|/\s*사진|제공\.?\s*$|^\[(사랑방|동정|인사|부고|피플|인물|화제의 인물|이사람)\])")
PEOPLE = re.compile(r"(학회장|회장에|회장으로|선임|선출|취임|위촉|임명|수상|시상|의료인상|공로상|표창|감사패|기부|후원금|발전기금)")
RND_NO = re.compile(r"(\[포토\]|\[사진\]|포토뉴스|화보|\[영상\]|입시|수시|정시|입학|모집요강|신입생|경쟁률|합격|논술|면접|등록금|장학생|졸업식|입학식|축제|특징주|주가|증시|코스닥|코스피|목표주가|공모주|상장|분양|아파트|부고|부음|별세|\[인사\]|인사\s*발령|"
                    r"운세|날씨|로또|맛집|여행|연예|드라마|야구|축구|골프|오늘의)")

# 해외 매체 거르기: 베트남 정부 포털처럼 외국 사이트가 한국어로 기계번역해 올린 기사, 국내 기사를 옮겨 올린 해외 모음 사이트
FOREIGN_VIA = re.compile(r"(vietnam|việt|vnexpress|vietnamplus|nhân dân|nhandan|baochinhphu|\bvov\b|vtv|tuoi ?tre|thanh ?nien|"
                         r"dosya ?haber|xinhua|신화망|인민망|people'?s daily|china ?daily|cgtn|sputnik|tass|kcna|rodong|uriminzokkiri)", re.I)
FOREIGN_HOST = re.compile(r"(\.(vn|cn|jp|tw|hk|tr|ru|id|th|my|ph|in|kp|uz|kz|mn|la|kh|mm)$|"
                          r"(^|\.)(vietnam\.vn|vietnamplus\.vn|dosyahaber\.com|people\.com\.cn|xinhuanet\.com|news\.cn|cgtn\.com|chinadaily\.com\.cn)$)", re.I)
VIET_CHARS = re.compile(r"[ăâđêôơưĂÂĐÊÔƠƯạ-ỹ]")


def is_foreign(it):
    """해외 매체 기사면 True. 구글 뉴스 주소는 수집 단계에서 아직 원래 주소가 아니므로 매체 이름도 함께 본다."""
    if FOREIGN_VIA.search(it.get("via") or "") or VIET_CHARS.search(it.get("t", "")):
        return True
    u = urlparse(it.get("u") or "")
    host = (u.hostname or "").lower()
    if not host or host.endswith("news.google.com"):
        return False
    if FOREIGN_HOST.search(host):
        return True
    # 여러 나라 말로 자동 번역해 올리는 해외 사이트: 주소에 /ko/ 나 ko- 가 들어가고 .kr 주소가 아님
    return not host.endswith(".kr") and bool(re.search(r"(^|/)(ko|kr|ko-kr)(/|-)", u.path, re.I))


def rnd_ok(it):
    """제목에 R&D 낱말이 있거나, 기사 요약에 R&D 낱말이 2가지 이상 나오면 R&D 기사로 본다."""
    if RND_NO.search(it["t"]):
        return False
    if is_foreign(it):
        return False   # 해외 매체 기사
    if CAPTION.search(it["t"]):
        return False   # 사진 설명·동정 기사
    if "아주대" in it["t"]:
        # 아주대 기사: 제목에 연구팀·연구·개발·논문·기술이전·선정 같은 연구 관련 말이 있어야 포함
        # ('교수'만 있는 인물·수상·학회 임원 기사는 제외)
        return bool(AJOU_OK.search(it["t"])) and not (PEOPLE.search(it["t"]) and not re.search(r"(연구팀|연구진|개발|논문|규명)", it["t"]))
    if RND_KW.search(it["t"]):
        return True
    return len({m.group(0) for m in RND_KW.finditer(it.get("desc", ""))}) >= 2


DATE_RE = re.compile(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")
LABEL_DATE_RE = re.compile(r"(작성일|등록일|게시일|등록일자|작성일자|게시일자)\s*[:：]?\s*(20\d{2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{1,2})")
NOISE = re.compile(r"\s*(새\s*글|새글|NEW|첨부파일|첨부|파일\s*있음|자세히\s*보기|N)\s*$", re.I)
GENERIC = re.compile(r"^(첨부\s*파일\s*다운로드|파일\s*다운로드|상세\s*보기|자세히\s*보기|바로\s*가기|더\s*보기|보기|새\s*창(\s*열림)?|링크|게시물\s*보기|첨부파일|다운로드)$")
SEQ_RES = [re.compile(r"BsnsAncm\w*_view\(\s*['\"](\d{4,})"), re.compile(r"data-post_?no\s*=\s*['\"]?(\d{4,})"), re.compile(r"boardSeq\D{0,8}(\d{4,})"), re.compile(r"nts_no\D{0,8}(\d{4,})"),
           re.compile(r"(?:goView|fn_?[Vv]iew|view\w*|detail\w*)\s*\(([^)]*)\)"),
           re.compile(r"data-(?:seq|no|id|board-?seq)\s*=\s*['\"]?(\d{4,})")]

S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})


def now_kst():
    return dt.datetime.now(KST)


def norm_date(text):
    m = DATE_RE.search(text or "")
    if not m:
        return ""
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def get(url, timeout=25, tries=2):
    last = None
    for i in range(tries):
        try:
            r = S.get(url, timeout=timeout)
            r.raise_for_status()
            if not r.encoding or r.encoding.lower() == "iso-8859-1":
                r.encoding = r.apparent_encoding
            if "contrary to the Web firewall" in r.text:
                raise RuntimeError("사이트 방화벽이 자동 접속을 차단함")
            return r.text
        except requests.exceptions.ConnectTimeout as e:
            last = RuntimeError("접속 시간 초과(사이트가 해외·클라우드 서버 접속을 막는 것으로 보임)")
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(2)
    raise last


def clean_title(s):
    s = re.sub(r"\s+", " ", s or "").strip()
    for _ in range(3):
        s = NOISE.sub("", s).strip()
    return re.sub(r"\s*부서\s*담당자\s*연락처.*$", "", s)


def row_of(a):
    for name in ("tr", "li"):
        p = a.find_parent(name)
        if p is not None:
            return p
    return a.parent


def find_seq(blob):
    for rx in SEQ_RES:
        for m in rx.finditer(blob):
            nums = re.findall(r"\d{4,}", m.group(1))
            nums = [n for n in nums if n != "294"]
            if nums:
                return max(nums, key=len)
    return None


FILE_EXT = re.compile(r"\.(hwpx?|pdf|docx?|xlsx?|pptx?|zip|jpe?g|png)\s*$", re.I)


def is_file_link(a):
    """첨부파일 링크인지: 글자나 title이 파일 이름으로 끝나거나, 주소가 내려받기용이면 True."""
    text = (a.get("title") or "") + " " + a.get_text(" ", strip=True)
    href = (a.get("href") or "") + " " + (a.get("onclick") or "")
    return bool(FILE_EXT.search(text.strip()) or re.search(r"(file|down|attach|atch)", href, re.I))


def tidy_file_title(t):
    """제목 대신 파일 이름만 얻었을 때: '붙임1. 261209(수) 조간(보도자료) 제목.hwpx' → '제목'."""
    t = FILE_EXT.sub("", t)
    t = re.sub(r"^\s*붙임\s*\d*\s*[.)]?\s*", "", t)
    t = re.sub(r"^\s*\d{6}\s*(\([월화수목금토일]\))?\s*", "", t)
    t = re.sub(r"^\s*(조간|석간|즉시\s*보도|즉시보도)?\s*(\(보도\s*자료\)|\[보도\s*자료\])?\s*", "", t)
    return t.strip()


def parse_board(src, html, debug):
    soup = BeautifulSoup(html, "html.parser")
    # 페이지 어디든 상세 주소가 통째로 있으면 그것부터 쓴다
    if src.get("view"):
        for a in soup.find_all("a", href=True):
            if "boardSeq=" in a["href"]:
                src = {**src, "link": r"boardSeq=\d+"}
                break
    anchors = []
    if src.get("link"):
        anchors = [a for a in soup.find_all("a", href=True) if re.search(src["link"], a["href"])]
    if not anchors:
        anchors = []
        for tr in soup.select("tbody tr") or soup.select("ul li"):
            # 첨부파일 내려받기 링크(파일 이름)는 제목 후보에서 뺀다
            cands = [x for x in tr.find_all("a") if not is_file_link(x)]
            a = max(cands, key=lambda x: len(x.get("title") or x.get_text(strip=True)), default=None)
            if a is not None and len(a.get("title") or a.get_text(strip=True)) > 6:
                anchors.append(a)
    items, seen = [], {}
    for a in anchors:
        title = pick_title(a)
        row = row_of(a)
        if not title and row is not None:
            # 링크 문구가 '상세보기'뿐이면 같은 줄에서 제목처럼 보이는 글자를 찾는다
            cand = row.select_one(".title, .tit, .subject, strong, dt, h3, h4, p")
            title = clean_title(cand.get_text(" ", strip=True)) if cand else ""
        if FILE_EXT.search(title):
            title = tidy_file_title(title)
        if src.get("strip"):
            for _ in range(3):   # [보도] (연구성과) 처럼 여러 개 붙은 머리말을 차례로 뗀다
                title = re.sub(src["strip"], "", title).strip()
        if len(title) < 4 or GENERIC.match(title.replace(" ", "")):
            continue
        if src.get("need_date"):
            rtext = row.get_text(" ", strip=True) if row is not None else ""
            if not DATE_RE.search(rtext):
                continue   # 같은 줄에 날짜가 없으면(메뉴·안내 링크) 글이 아니므로 건너뜀
        else:
            rtext = date_text(a, row, src)
        href = a.get("href") or ""
        if href and not href.startswith(("#", "javascript")):
            url = urljoin(src["url"], href)
            url = re.sub(r"&?article\.offset=\d+|&?articleLimit=\d+", "", url)
            m_art = re.search(r"articleNo=(\d+)", url)
            if m_art and "mode=view" in url:
                url = src["home"] + "?mode=view&articleNo=" + m_art.group(1)
            if src.get("clean_query"):
                url = url.split("?")[0]
            m_nts = re.search(r"nts_no=(\d+)", url)
            if m_nts and src.get("view") and "{seq}" in src["view"] and "nts_no" in src["view"]:
                url = src["view"].format(seq=m_nts.group(1))
        elif src.get("view"):
            seq = find_seq(str(row) if row else str(a))
            url = src["view"].format(seq=seq) if seq else src["home"]
            if not seq and not debug:
                debug.append(re.sub(r"\s+", " ", str(row) if row else str(a))[:600])
        else:
            url = src["home"]
            if not debug:   # 상세 주소를 못 만든 줄의 HTML을 남겨 두면 나중에 맞춰 고칠 수 있다
                debug.append(re.sub(r"\s+", " ", str(row) if row else str(a))[:600])
        key = url if url != src["home"] else title
        if key in seen:
            # 같은 글의 링크가 여러 개면 더 긴(제목다운) 쪽을 남긴다
            if len(title) > len(seen[key]["t"]):
                seen[key]["t"] = title
            continue
        first = row.find(["td", "th"]) if row else None
        pin = bool(src.get("pin_word") and first and src["pin_word"] in first.get_text(strip=True))
        it = {"t": title, "u": url, "d": norm_date(rtext) if src.get("list_date") else "", "pin": pin}
        if src.get("via_sel") and row is not None:   # 예: IRIS의 '소관부처 > 전문기관'
            v = row.select_one(src["via_sel"])
            if v:
                it["via"] = re.sub(r"\s+", " ", v.get_text(" ", strip=True))[:60]
        seen[key] = it
        items.append(it)
    return items


def date_text(a, row, src):
    """제목 링크에서 위로 몇 단계 올라가며, 이 글 하나만 담은 묶음 안에서 날짜를 찾는다."""
    node = row if row is not None else a.parent
    text = node.get_text(" ", strip=True) if node is not None else ""
    for _ in range(4):
        if DATE_RE.search(text) or node is None or node.parent is None:
            break
        up = node.parent
        links = {x["href"] for x in up.find_all("a", href=True) if src.get("link") and re.search(src["link"], x["href"])}
        if len(links) > 1:   # 다른 글까지 포함되면 멈춤
            break
        node, text = up, up.get_text(" ", strip=True)
    return text


def pick_title(a):
    """링크의 title 속성 → 안쪽 제목 요소 → 링크 글자 순으로, '상세보기' 같은 안내 문구는 건너뛴다."""
    cands = [a.get("title") or ""]
    inner = a.select_one(".title, .tit, .subject, strong, p")
    if inner is not None:
        cands.append(inner.get_text(" ", strip=True))
    cands.append(a.get_text(" ", strip=True))
    for c in cands:
        t = clean_title(c)
        if len(t) >= 4 and not GENERIC.match(t.replace(" ", "")):
            return t
    return ""


FILE_YMD_RE = re.compile(r"(?<!\d)(\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)[^\n]{0,120}?\.(?:hwpx?|pdf|docx?|zip)", re.I)


def file_date(text):
    """첨부파일 이름 앞의 '261209' 같은 6자리 날짜(과기정통부 방식)를 읽는다."""
    today = now_kst().date()
    for m in FILE_YMD_RE.finditer(text):
        try:
            d = dt.date(2000 + int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        if abs((today - d).days) <= 400:
            return d.isoformat()
    return ""


def detail_date(url):
    text = BeautifulSoup(get(url), "html.parser").get_text(" ", strip=True)
    today = now_kst().date().isoformat()
    for m in LABEL_DATE_RE.finditer(text):
        d = norm_date(m.group(2))
        if d and d <= today:
            return d
    fd = file_date(text)
    if fd and fd <= today:
        return fd
    # 라벨이 없으면 본문에서 처음 나오는 '오늘 이전' 날짜(마감일 같은 미래 날짜는 건너뜀)
    for m in DATE_RE.finditer(text):
        d = norm_date(m.group(0))
        if d and d <= today:
            return d
    return ""


def rss_date(s):
    try:
        return dt.datetime.strptime((s or "")[:25].strip(), "%a, %d %b %Y %H:%M:%S").replace(
            tzinfo=dt.timezone.utc).astimezone(KST).date().isoformat()
    except ValueError:
        return ""


def parse_google(xml):
    out = []
    for it in ET.fromstring(xml).iter("item"):
        t = clean_title(it.findtext("title") or "")
        u = (it.findtext("link") or "").strip()
        s = it.find("source")
        press = (s.text or "").strip() if s is not None else ""
        if press and t.endswith(" - " + press):
            t = t[: -len(" - " + press)]
        desc = BeautifulSoup(it.findtext("description") or "", "html.parser").get_text(" ", strip=True)
        if t and u.startswith("https://"):
            out.append({"t": t, "u": u, "d": rss_date(it.findtext("pubDate")), "via": press, "img": "", "desc": desc[:300]})
    return out


def parse_bing(xml):
    out = []
    for it in ET.fromstring(xml).iter("item"):
        t = clean_title(it.findtext("title") or "")
        link = (it.findtext("link") or "").strip()
        u = (parse_qs(urlparse(link).query).get("url") or [link])[0]
        img = press = ""
        for ch in it:
            tag = ch.tag.split("}")[-1].lower()
            if tag == "image" and (ch.text or "").strip():
                img = ch.text.strip().replace("http://", "https://", 1)
                img += ("&" if "?" in img else "?") + "w=240&h=160&c=14"
            elif tag == "source" and (ch.text or "").strip():
                press = ch.text.strip()
        if not press and u:
            press = urlparse(u).netloc.replace("www.", "")
        desc = BeautifulSoup(it.findtext("description") or "", "html.parser").get_text(" ", strip=True)
        if t and u.startswith(("https://", "http://")):
            out.append({"t": t, "u": u, "d": rss_date(it.findtext("pubDate")), "via": press, "img": img, "desc": desc[:300]})
    return out


def key_of(t):
    return re.sub(r"[^0-9A-Za-z가-힣]", "", t)[:40]


IMG_MAX = 25        # 한 번 실행에 썸네일을 찾으려고 여는 기사 수(출처별)
BAD_IMG = re.compile(r"(logo|icon|banner|btn|button|blank|spacer|default|noimg|no_image|sprite|share|kakao|facebook|twitter|naver_|ad[_-]|/ads?/)", re.I)


def google_real_url(url):
    """구글 뉴스 중계 주소를 실제 언론사 기사 주소로 바꾼다(실패하면 빈 값)."""
    m = re.search(r"/(?:rss/)?articles/([^?/]+)", url)
    if not m or "news.google.com" not in url:
        return url
    art = m.group(1)
    html = get(f"https://news.google.com/rss/articles/{art}", timeout=10, tries=1)
    soup = BeautifulSoup(html, "html.parser")
    el = soup.select_one("[data-n-a-sg][data-n-a-ts]")
    if el is None:
        return ""
    sg, ts = el["data-n-a-sg"], el["data-n-a-ts"]
    inner = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
             '"X","X",1,[1,1,1],1,1,null,0,0,null,0],"%s",%s,"%s"]' % (art, ts, sg))
    r = S.post("https://news.google.com/_/DotsSplashUi/data/batchexecute",
               data={"f.req": json.dumps([[["Fbv4je", inner]]])},
               headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"}, timeout=10)
    r.raise_for_status()
    for line in r.text.splitlines():
        line = line.strip()
        if not line.startswith("[["):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        for row in data:
            if isinstance(row, list) and len(row) > 2 and row[1] == "Fbv4je" and row[2]:
                got = json.loads(row[2])
                if len(got) > 1 and str(got[1]).startswith("http"):
                    return got[1]
    m2 = re.search(r'garturlres\\?",\\?"(https?://[^"\\]+)', r.text)
    return m2.group(1) if m2 else ""


def page_image(url):
    """기사 페이지에서 대표 이미지(og:image 등)를 찾는다."""
    html = get(url, timeout=10, tries=1)
    soup = BeautifulSoup(html, "html.parser")
    cands = []
    for sel, attr in (('meta[property="og:image"]', "content"), ('meta[property="og:image:url"]', "content"),
                      ('meta[name="twitter:image"]', "content"), ('meta[name="twitter:image:src"]', "content"),
                      ('link[rel="image_src"]', "href"), ('meta[itemprop="image"]', "content")):
        for el in soup.select(sel):
            if el.get(attr):
                cands.append(el[attr])
    if True:
        body = soup.select_one("article, #article, .article, #articleBody, .article_body, #article-view-content-div, .news_body, #newsct_article, .view_con") or soup
        for im in body.find_all("img"):
            src = im.get("data-src") or im.get("data-original") or im.get("src") or ""
            w = im.get("width") or ""
            if src and not src.startswith("data:") and not (w.isdigit() and int(w) < 120):
                cands.append(src)
            if len(cands) >= 3:
                break
    for c in cands:
        c = urljoin(url, c.strip())
        if c.startswith("//"):
            c = "https:" + c
        if c.startswith("http://"):
            c = "https://" + c[7:]
        if c.startswith("https://") and not BAD_IMG.search(c):
            return c
    return ""


def bing_title_image(title):
    """같은 제목으로 빙 뉴스를 검색해 썸네일을 얻는다(최후 수단)."""
    for it in parse_bing(get(bing_rss('"' + title[:60] + '"'), timeout=10, tries=1))[:5]:
        if it["img"] and (key_of(it["t"])[:18] == key_of(title)[:18]):
            return it["img"], it["u"]
    return "", ""


def enrich_images(items, old_items):
    """썸네일이 없는 기사: ① 실제 기사 주소 확인 → ② 기사 대표 이미지 → ③ 빙 제목 검색. 결과는 저장해 다시 찾지 않는다."""
    cache = {}
    for i in old_items:
        cache[i["u"]] = i
        if i.get("orig"):
            cache[i["orig"]] = i
    tried = 0
    for it in items:
        old = cache.get(it["u"])
        if old:
            if old.get("orig"):
                it["orig"], it["u"] = old["orig"], old["u"]
            if not it["img"] and old.get("img"):
                it["img"] = old["img"]
            if old.get("imgtry"):
                it["imgtry"] = True
        if it["img"] or it.get("imgtry") or tried >= IMG_MAX:
            continue
        tried += 1
        it["imgtry"] = True
        real = it["u"]
        try:
            if "news.google.com" in it["u"]:
                real = google_real_url(it["u"])
                if real:
                    it["orig"], it["u"] = it["u"], real
            if real:
                it["img"] = page_image(real)
        except Exception:  # noqa: BLE001
            pass
        if not it["img"]:
            try:
                img, _ = bing_title_image(it["t"])
                it["img"] = img
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.4)


def collect_news(src, old_items=()):
    """구글 뉴스(제목·출처)와 빙 뉴스(썸네일)를 합친다. 같은 기사는 제목으로 묶는다."""
    g, b, notes = [], [], []
    queries = src.get("queries") or [(src["google"], src["bing"])]
    for gq, bq in queries:
        try:
            g += parse_google(get(google_rss(gq)))
        except Exception as e:  # noqa: BLE001
            notes.append(f"구글 뉴스 실패({gq}: {e})")
        try:
            b += parse_bing(get(bing_rss(bq)))
        except Exception as e:  # noqa: BLE001
            notes.append(f"빙 뉴스 실패({bq}: {e})")
        if len(queries) > 1:
            time.sleep(0.5)
    if not g and not b:
        raise RuntimeError(" / ".join(notes[:3]) or "뉴스를 찾지 못함")
    total = len(g) + len(b)
    if src.get("filter"):
        g, b = [i for i in g if rnd_ok(i)], [i for i in b if rnd_ok(i)]
        notes.append(f"R&D 관련 {len(g) + len(b)}/{total}건 통과")
    merged, idx = [], {}
    for it in g + b:
        k = key_of(it["t"])
        if k in idx:
            if not idx[k]["img"] and it["img"]:
                idx[k]["img"] = it["img"]
            continue
        idx[k] = it
        merged.append(it)
    merged.sort(key=lambda x: x["d"], reverse=True)
    merged = merged[:src.get("keep", KEEP)]
    for it in merged:
        it["pin"] = False
        it.pop("desc", None)
    enrich_images(merged, old_items)
    if src.get("filter"):
        before = len(merged)
        merged = [i for i in merged if not is_foreign(i)]
        if before != len(merged):
            notes.append(f"해외 매체 {before - len(merged)}건 제외")
    n = sum(1 for i in merged if i["img"])
    return merged, " / ".join(notes[-4:] + [f"썸네일 {n}/{len(merged)}건"])


PERIOD_RE = re.compile(r"접수\s*기간[^0-9]{0,20}(20\d\d[.\-/]\s?\d{1,2}[.\-/]\s?\d{1,2})[^~～]{0,20}[~～][^0-9]{0,5}(20\d\d[.\-/]\s?\d{1,2}[.\-/]\s?\d{1,2})")


def add_deadlines(items, old_items, limit=25):
    """사업공고 상세 페이지에서 접수기간(시작~마감)을 읽어 start/end로 붙인다. 한 번 읽은 공고는 다시 열지 않음."""
    cache = {i["u"]: (i.get("start", ""), i.get("end", "")) for i in old_items if i.get("end")}
    opened = 0
    for it in items:
        if it["u"] in cache:
            it["start"], it["end"] = cache[it["u"]]
            continue
        if opened >= limit or "View.do" not in it["u"]:
            continue
        opened += 1
        try:
            text = BeautifulSoup(get(it["u"]), "html.parser").get_text(" ", strip=True)
            m = PERIOD_RE.search(text)
            if m:
                it["start"], it["end"] = norm_date(m.group(1)), norm_date(m.group(2))
            time.sleep(0.5)
        except Exception:  # noqa: BLE001
            pass


def collect_board(src, old_items):
    today_s = now_kst().date().isoformat()
    cache = {i["u"]: i.get("d", "") for i in old_items if i.get("d") and not i.get("est") and i["d"] <= today_s}
    debug = []
    items = parse_board(src, get(src["url"]), debug)
    if not items:
        raise RuntimeError("목록에서 글을 찾지 못함(화면 구조 변경 가능)")
    for pg in range(2, src.get("pages", 1) + 1):   # 다음 쪽도 읽기(같은 글이 다시 나오면 멈춤)
        try:
            more = parse_board(src, get(src["url"] + ("&" if "?" in src["url"] else "?") + f"pageIndex={pg}"), [])
        except Exception:  # noqa: BLE001
            break
        known = {i["u"] for i in items}
        new_items = [i for i in more if i["u"] not in known]
        if not new_items:
            break
        items += new_items
        time.sleep(0.5)
    if src.get("deadline"):
        add_deadlines(items, old_items)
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
    first_seen = {i["u"]: i.get("seen", "") for i in old_items}
    today = now_kst().date().isoformat()
    missing = 0
    for it in items:
        it["seen"] = first_seen.get(it["u"]) or today
        if not it["d"]:
            missing += 1
            # 날짜를 끝내 못 찾으면 처음 수집한 날로 표시(하루 2번 수집하므로 대개 게시일과 같음)
            if it["u"] in first_seen and first_seen[it["u"]]:
                it["d"] = first_seen[it["u"]]
                it["est"] = True
    note = ""
    if debug:
        note = "상세 주소를 찾지 못해 목록 페이지로 연결함"
    if missing and not debug:
        try:
            soup = BeautifulSoup(get(src["url"]), "html.parser")
            for t in soup(["script", "style"]):
                t.decompose()
            a0 = next(a for a in soup.find_all("a", href=True) if src.get("link") and re.search(src["link"], a["href"]))
            node = a0
            for _ in range(4):
                node = node.parent or node
            debug.append(re.sub(r"\s+", " ", str(node))[:900])
        except Exception:  # noqa: BLE001
            pass
    return items[:KEEP], note, (debug[0] if debug else "")


def main(argv):
    only = argv[argv.index("--only") + 1].split(",") if "--only" in argv else None
    skip = argv[argv.index("--skip") + 1].split(",") if "--skip" in argv else []
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            old = {}
    old_items, old_src = old.get("items", []), old.get("sources", {})
    result = {"updated": now_kst().isoformat(timespec="minutes"), "sources": {}, "items": []}
    ran = ok = 0
    for src in SOURCES:
        k = src["key"]
        if src.get("off"):
            continue   # 수집 중단한 출처: 지난번 글도 news.json에서 뺀다
        prev = [i for i in old_items if i.get("src") == k]
        if (only and k not in only) or k in skip:
            result["items"] += prev
            if k in old_src:
                result["sources"][k] = old_src[k]
            continue
        ran += 1
        info = {"name": src["name"], "group": src["group"], "home": src["home"], "at": result["updated"]}
        try:
            if src["kind"] == "news":
                items, note = collect_news(src, prev)
                dbg = ""
            else:
                try:
                    items, note, dbg = collect_board(src, prev)
                except Exception as e:  # noqa: BLE001
                    if not src.get("google"):
                        raise
                    items, note = collect_news(src, [i for i in prev if i.get("via")])
                    note, dbg = f"게시판 접속 실패({str(e)[:80]}) → 뉴스 검색으로 대신 표시 / {note}", ""
            for i in items:
                i.update({"src": k, "g": src["group"]})
            result["items"] += items
            info.update(ok=True, count=len(items), note=note)
            if dbg:
                info["debug"] = dbg
            ok += 1
            print(f"[OK] {src['name']}: {len(items)}건 {note}")
        except Exception as e:  # noqa: BLE001
            result["items"] += prev   # 실패하면 지난번 글을 그대로 둔다
            info.update(ok=False, count=len(prev), note=str(e)[:200])
            print(f"[실패] {src['name']}: {e}", file=sys.stderr)
        result["sources"][k] = info
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"완료: {ok}/{ran}개 출처 성공, 총 {len(result['items'])}건")
    if ran and ok == 0:
        sys.exit(1)  # 이번에 돌린 출처가 전부 실패하면 GitHub가 관리자에게 알림 메일을 보냄


if __name__ == "__main__":
    main(sys.argv[1:])
