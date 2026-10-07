"""자소설닷컴 수집 클라이언트.

확인된 공개 엔드포인트 (로그인 불필요, 2026-09 기준):

- GET  /api/v1/employment_companies/{ec}?skip_read_log=true
      공고 메타 + employments[](직무). content 는 HTML이며 대개 JD 이미지 한 장.
- POST /employment/employment_question.json   form: employment_id=<직무 id>
      해당 직무의 자기소개서 문항 + 글자 수 규칙(total_count/count_mode/include_space).
- GET  /api/v1/duty-groups                    직군 id → 이름 (대/중/소 분류)
- GET  /api/v1/company_groups/{cg}/employment_companies/insights/question-analysis
      자소설닷컴 자체 문항 경향 분석 (있으면 참고용)

User-Agent 가 파이썬 기본값이면 403 이 나므로 브라우저 UA 를 붙인다.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import time
from typing import Optional
from urllib.parse import parse_qs, urlparse

import requests
from bs4 import BeautifulSoup

from .models import CONDITION_FIELDS, Job, Posting, Question

BASE = "https://jasoseol.com"


def _patch_ssl_cafile_loading() -> None:
    """일부 Windows 환경(anaconda 등)에서는 OpenSSL 이 CA 번들을 **파일 경로**로 읽는 `SSLContext.load_verify_locations(cafile=…)`
    가 무한 대기한다(certifi cacert.pem 을 파이썬 open() 으로 읽는 건 즉시 끝남). requests/urllib3 는
    매 연결마다 cafile 로 로드하므로 모든 HTTPS 요청이 멈춘다. 파일을 파이썬으로 읽어 cadata 로 넘기도록
    바꿔 우회한다. JASOSEOL_NO_SSL_PATCH=1 이면 건너뜀."""
    import ssl

    if os.environ.get("JASOSEOL_NO_SSL_PATCH") == "1" or getattr(ssl.SSLContext, "_jss_patched", False):
        return
    orig = ssl.SSLContext.load_verify_locations

    def load_verify_locations(self, cafile=None, capath=None, cadata=None):
        if cafile and not capath and not cadata:
            with open(cafile, "rb") as f:
                cadata = f.read().decode("ascii", "ignore")
            return orig(self, cadata=cadata)
        return orig(self, cafile, capath, cadata)

    ssl.SSLContext.load_verify_locations = load_verify_locations  # type: ignore[method-assign]
    ssl.SSLContext._jss_patched = True  # type: ignore[attr-defined]


_patch_ssl_cafile_loading()

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": BASE + "/recruit",
}
# 외부(기업 채용 사이트) 요청용 Accept — 세션 기본값(application/json)을 그대로 보내면 ATS 가 JSON 을 주는 경우가 있음
BROWSER_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"


def parse_ec(url_or_id: str) -> int:
    """`https://jasoseol.com/recruit?ec=105780`, `.../employment/105780`, `105780` → 105780"""
    s = url_or_id.strip()
    if s.isdigit():
        return int(s)
    u = urlparse(s)
    q = parse_qs(u.query)
    if q.get("ec"):
        return int(q["ec"][0])
    m = re.search(r"/(?:employment|recruit|employment_companies)/(\d+)", u.path)
    if m:
        return int(m.group(1))
    raise ValueError(f"자소설닷컴 공고 id(ec)를 찾을 수 없습니다: {url_or_id}")


def extract_content(content_html: str) -> tuple[list[str], str]:
    """공고 content HTML → (이미지 URL 목록, 이미지 외 텍스트)"""
    if not content_html:
        return [], ""
    soup = BeautifulSoup(content_html, "html.parser")
    urls: list[str] = []
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src")
        if src and src not in urls:
            urls.append(src)
    text = soup.get_text("\n", strip=True)
    return urls, text


class JasoseolClient:
    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 20, pause: float = 0.15):
        self.s = session or requests.Session()
        # 일부 환경에서는 시스템 프록시 설정을 requests 가 읽어 오면 TLS 핸드셰이크가 끊긴다(SSLEOFError).
        # 기본은 환경 프록시 무시. 프록시가 꼭 필요하면 JASOSEOL_TRUST_ENV=1.
        if os.environ.get("JASOSEOL_TRUST_ENV") != "1":
            self.s.trust_env = False
        self.s.headers.update(HEADERS)
        self.timeout = timeout
        self.pause = pause

    # -- low level ---------------------------------------------------------
    def _retry(self, fn, tries: int = 4):
        """연결 리셋(10054)·TLS EOF 등 일시 오류는 새 세션으로 지수 백오프 재시도. HTTP 4xx/5xx 는 즉시 raise."""
        last: Exception | None = None
        for i in range(tries):
            try:
                return fn()
            except (requests.exceptions.ConnectionError, requests.exceptions.SSLError, requests.exceptions.Timeout) as e:
                last = e
                headers = dict(self.s.headers)
                self.s.close()
                self.s = requests.Session()
                if os.environ.get("JASOSEOL_TRUST_ENV") != "1":
                    self.s.trust_env = False
                self.s.headers.update(headers)
                time.sleep(1.5 * (2**i))
        assert last is not None
        raise last

    def _get(self, path: str, **params):
        def go():
            r = self.s.get(BASE + path, params=params or None, timeout=self.timeout)
            r.raise_for_status()
            return r.json()

        return self._retry(go)

    def _post_form(self, path: str, data: dict):
        def go():
            r = self.s.post(BASE + path, data=data, timeout=self.timeout)
            r.raise_for_status()
            return r.json()

        return self._retry(go)

    # -- endpoints ---------------------------------------------------------
    def fetch_posting_raw(self, ec: int) -> dict:
        return self._get(f"/api/v1/employment_companies/{ec}", skip_read_log="true")

    def fetch_questions(self, employment_id: int) -> list[Question]:
        data = self._post_form("/employment/employment_question.json", {"employment_id": employment_id})
        out = []
        for q in data.get("employment_question", []) or []:
            out.append(
                Question(
                    id=q["id"],
                    number=q.get("number") or (len(out) + 1),
                    subject=q.get("subject"),
                    question=(q.get("question") or "").replace("\r\n", "\n").strip(),
                    total_count=q.get("total_count") or 0,
                    count_mode=q.get("count_mode") or 1,
                    include_space=bool(q.get("include_space", True)),
                    is_character=bool(q.get("is_character", True)),
                )
            )
        out.sort(key=lambda x: x.number)
        return out

    def fetch_duty_groups(self) -> dict[int, str]:
        return {g["id"]: g["name"] for g in self._get("/api/v1/duty-groups")}

    def fetch_question_analysis(self, company_group_id: int) -> Optional[dict]:
        try:
            return self._get(f"/api/v1/company_groups/{company_group_id}/employment_companies/insights/question-analysis")
        except Exception:
            return None

    def fetch_html(self, url: str, accept: str = BROWSER_ACCEPT) -> tuple[int, str, str]:
        """(status, content_type, body). 외부 사이트용 — 브라우저 Accept 헤더를 쓰고,
        requests 가 TLS/연결 단계에서 실패하면 curl 로 폴백.

        일부 환경에서는 특정 호스트(applyin.co.kr, recruiter.co.kr 등)가 파이썬 TLS 핸드셰이크를 간헐적으로
        리셋하지만 curl 은 정상 응답한다. 세션 기본 Accept(application/json) 를 그대로 보내면 ATS 사이트가
        JSON 을 돌려주는 경우가 있어 외부 요청은 Accept 를 명시한다.
        """
        try:
            r = self.s.get(url, timeout=self.timeout, allow_redirects=True, headers={"Accept": accept})
            return r.status_code, r.headers.get("Content-Type", ""), r.text
        except requests.exceptions.RequestException:
            return curl_get(url, timeout=self.timeout, accept=accept)

    def fetch_text_any(self, url: str) -> tuple[str, str]:
        """외부 페이지 본문 텍스트와 원본 HTML(링크 추출용). HTML 본문이 거의 없으면(JS 앱)
        Accept: application/json 으로 한 번 더 요청해 JSON 이 오면 그 문자열들을 텍스트로 쓴다
        (applyin 등 ATS 는 같은 URL 에서 공고 JSON 을 준다)."""
        status, ctype, body = self.fetch_html(url)
        html_body = body if "html" in ctype else ""
        text = body_to_text(ctype, body) if status == 200 else ""
        if len(text) < 200:
            s2, ct2, b2 = self.fetch_html(url, accept="application/json, text/plain, */*")
            if s2 == 200 and "json" in ct2:
                t2 = body_to_text(ct2, b2)
                if len(t2) > len(text):
                    text = t2
        return text, html_body

    def fetch_page_text(self, url: str, max_chars: int = 20000) -> str:
        """기업 채용 페이지 본문 텍스트 (best effort, JS 렌더링 페이지는 비어 있을 수 있음)."""
        try:
            return self.fetch_text_any(url)[0][:max_chars]
        except Exception:
            return ""

    def download(self, url: str, dest) -> bool:
        try:
            r = self.s.get(url, timeout=60)
            r.raise_for_status()
            dest.write_bytes(r.content)
            return True
        except Exception:
            return False

    def fetch_calendar(self, start: str, end: str) -> list[dict]:
        """캘린더 공고 목록. start/end 는 YYYY-MM-DD.

        시작일 또는 마감일이 범위 안에 있는 공고를 돌려준다(캘린더 표시용). 각 항목에
        employments[] 가 있지만 직무명(field)은 없고 duty_groups[{group_id}], division(문자열) 만 있다.
        긴 범위(3개월, 800+건)도 한 번에 응답한다.
        """
        data = self._post_form("/employment/calendar_list.json", {"start_time": start, "end_time": end})
        return data.get("employment", []) or []

    def fetch_career_site(self, url: str, max_pages: int = 6, max_chars: int = 30000) -> str:
        """기업 채용 페이지 + 같은 호스트의 채용 관련 링크 몇 개를 따라가 텍스트를 모은다 (best effort).

        JS 렌더링 사이트는 본문이 비어 있을 수 있다. 결과는 '### <url>' 헤더로 페이지를 구분한다.
        """
        from urllib.parse import urljoin, urlparse

        keywords = ("채용", "모집", "직무", "공고", "지원", "recruit", "career", "job", "position", "apply", "notice")
        seen: set[str] = set()
        out: list[str] = []
        queue = [url]
        host = urlparse(url).netloc
        while queue and len(seen) < max_pages and sum(len(x) for x in out) < max_chars:
            u = queue.pop(0)
            if u in seen:
                continue
            seen.add(u)
            try:
                text, html_body = self.fetch_text_any(u)
            except Exception:
                continue
            if len(seen) == 1 and html_body:  # 첫 페이지에서만 링크 수집
                soup = BeautifulSoup(html_body, "html.parser")
                for a in soup.find_all("a", href=True):
                    href = urljoin(u, a["href"].split("#")[0])
                    label = (a.get_text(" ", strip=True) or "").lower()
                    if urlparse(href).netloc != host or href in seen or href in queue:
                        continue
                    if any(k in label or k in href.lower() for k in keywords):
                        queue.append(href)
            if len(text) > 200:
                out.append(f"### {u}\n{text}")
        return "\n\n".join(out)[:max_chars]


def html_to_text(html_text: str) -> str:
    soup = BeautifulSoup(html_text, "html.parser")
    for t in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        t.decompose()
    return re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))


def json_to_text(body: str) -> str:
    """JSON 응답의 문자열 값들을 순서대로 모아 텍스트로. HTML 조각이 든 값은 태그를 벗긴다."""
    import json as _json

    try:
        obj = _json.loads(body)
    except ValueError:
        return ""
    out: list[str] = []
    seen: set[str] = set()

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if isinstance(v, str) and len(v) >= 2 and not v.startswith(("http", "/", "#")):
                    s = html_to_text(v) if "<" in v else v
                    s = s.strip()
                    if s and s not in seen:
                        seen.add(s)
                        out.append(f"{k}: {s}" if len(s) < 80 else s)
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(obj)
    return "\n".join(out)


def body_to_text(ctype: str, body: str) -> str:
    if "json" in (ctype or ""):
        return json_to_text(body)
    if "html" in (ctype or "") or body.lstrip().startswith("<"):
        return html_to_text(body)
    return body.strip() if "text/" in (ctype or "") else ""


def curl_get(url: str, timeout: int = 30, accept: str = BROWSER_ACCEPT) -> tuple[int, str, str]:
    """curl 로 GET. (status, content_type, text). curl 이 없거나 실패하면 (0, '', '')."""
    import subprocess

    marker = "\n__JSS_META__ "
    try:
        p = subprocess.run(
            ["curl", "-sL", "-A", HEADERS["User-Agent"], "-H", f"Accept: {accept}", "--max-time", str(timeout),
             "-w", marker + "%{http_code} %{content_type}", url],
            capture_output=True, timeout=timeout + 10,
        )
    except Exception:
        return 0, "", ""
    raw = p.stdout
    idx = raw.rfind(marker.encode())
    if idx < 0:
        return 0, "", ""
    body, meta = raw[:idx], raw[idx + len(marker.encode()):].decode("ascii", "replace").strip()
    parts = meta.split(" ", 1)
    try:
        status = int(parts[0])
    except ValueError:
        status = 0
    ctype = parts[1] if len(parts) > 1 else ""
    return status, ctype, decode_html_bytes(body, ctype)


def decode_html_bytes(body: bytes, ctype: str = "") -> str:
    m = re.search(r"charset=([\w-]+)", ctype or "", re.I) or re.search(rb"charset=[\"']?([\w-]+)", body[:4000], re.I)
    enc = (m.group(1) if isinstance(m.group(1), str) else m.group(1).decode()) if m else "utf-8"
    for e in (enc, "utf-8", "cp949"):
        try:
            text = body.decode(e)
            if text.count("�") < max(3, len(text) // 200):
                return text
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode("utf-8", "replace")


def parse_division(v) -> list[int]:
    """캘린더 API 의 division 은 '1' 같은 문자열, 상세 API 는 [1,2] 리스트 또는 int."""
    if v in (None, "", []):
        return []
    if isinstance(v, int):
        return [v]
    if isinstance(v, str):
        return [int(t) for t in re.findall(r"\d+", v)]
    return [int(t) for t in v]


def build_posting(raw: dict, url: str, duty_groups: dict[int, str]) -> Posting:
    """API 응답 dict → Posting (문항/커리어 페이지 제외)."""
    image_urls, html_text = extract_content(raw.get("content") or "")
    cg = raw.get("company_group") or {}
    jobs: list[Job] = []
    for e in raw.get("employments", []) or []:
        division = e.get("division")
        if isinstance(division, int):
            division = [division]
        conditions = {
            k: str(e[k]) for k in CONDITION_FIELDS if e.get(k) not in (None, "", [], False)
        }
        ids = e.get("duty_group_ids") or []
        jobs.append(
            Job(
                id=e["id"],
                field=e.get("field") or "",
                division=division or [],
                duty_group_ids=ids,
                duty_groups=[duty_groups[i] for i in ids if i in duty_groups],
                resumes_count=e.get("resumes_count") or e.get("resume_count") or 0,
                conditions=conditions,
            )
        )
    return Posting(
        ec=raw["id"],
        url=url,
        company=raw.get("name") or cg.get("name") or "",
        title=raw.get("title") or "",
        start_time=raw.get("start_time"),
        end_time=raw.get("end_time"),
        recruit_type=raw.get("recruit_type") or 0,
        employment_page_url=raw.get("employment_page_url"),
        company_group_id=raw.get("company_group_id") or cg.get("id"),
        business_size=cg.get("business_size"),
        jd_image_urls=image_urls,
        jd_html_text=html_text,
        jobs=jobs,
        collected_at=dt.datetime.now().isoformat(timespec="seconds"),
    )


def collect(
    url_or_id: str,
    client: Optional[JasoseolClient] = None,
    with_questions: bool = True,
    with_career_page: bool = True,
    log=print,
) -> Posting:
    client = client or JasoseolClient()
    ec = parse_ec(url_or_id)
    url = f"{BASE}/recruit?ec={ec}"
    log(f"[collect] 공고 {ec} 메타 수집")
    raw = client.fetch_posting_raw(ec)
    duty_groups = client.fetch_duty_groups()
    posting = build_posting(raw, url, duty_groups)
    log(f"[collect] {posting.company} | {posting.title} | 직무 {len(posting.jobs)}개 | JD 이미지 {len(posting.jd_image_urls)}장")

    if with_questions:
        for i, job in enumerate(posting.jobs, 1):
            job.questions = client.fetch_questions(job.id)
            log(f"[collect] ({i}/{len(posting.jobs)}) {job.field}: 문항 {len(job.questions)}개")
            time.sleep(client.pause)

    if posting.company_group_id:
        posting.question_analysis = client.fetch_question_analysis(posting.company_group_id)

    if with_career_page and posting.employment_page_url:
        posting.career_page_text = client.fetch_page_text(posting.employment_page_url)
        log(f"[collect] 기업 채용 페이지 텍스트 {len(posting.career_page_text)}자")
    return posting
