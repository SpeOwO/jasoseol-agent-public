import requests

from jasoseol_agent import jasoseol
from jasoseol_agent.jasoseol import JasoseolClient, body_to_text, decode_html_bytes, html_to_text, json_to_text


def test_decode_html_bytes_uses_meta_charset_and_falls_back():
    assert decode_html_bytes("한글".encode("cp949"), "text/html; charset=euc-kr") == "한글"
    assert decode_html_bytes("한글".encode("utf-8"), "text/html") == "한글"
    body = b'<meta charset="cp949"><p>' + "한글".encode("cp949")
    assert "한글" in decode_html_bytes(body, "")


def test_html_to_text_strips_scripts():
    assert html_to_text("<html><script>x()</script><nav>메뉴</nav><p>본문</p></html>") == "본문"


def test_json_to_text_collects_strings_and_strips_html():
    body = '{"data":[{"id":1,"title":"[신입] 데이터 엔지니어","url":"https://x/1","content":"<p>담당업무</p><ul><li>파이프라인</li></ul>"}]}'
    t = json_to_text(body)
    assert "title: [신입] 데이터 엔지니어" in t and "담당업무" in t and "파이프라인" in t and "https://x/1" not in t
    assert body_to_text("application/json; charset=utf-8", body) == t
    assert body_to_text("text/html", "<p>a</p>") == "a"


def test_fetch_html_falls_back_to_curl(monkeypatch):
    c = JasoseolClient()

    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("reset")

    monkeypatch.setattr(c.s, "get", boom)
    monkeypatch.setattr(jasoseol, "curl_get", lambda url, timeout=30, accept="": (200, "text/html; charset=utf-8", "<p>" + "curl 본문 " * 40 + "</p>"))
    status, ctype, body = c.fetch_html("https://x")
    assert status == 200 and "curl 본문" in body
    assert c.fetch_page_text("https://x").startswith("curl 본문")


def test_fetch_text_any_retries_with_json_accept_for_spa(monkeypatch):
    c = JasoseolClient()
    calls = []

    def fake(url, accept=jasoseol.BROWSER_ACCEPT):
        calls.append(accept)
        if "json" in accept:
            return 200, "application/json", '{"data":[{"title":"채용 공고 A","content":"' + "상세 " * 80 + '"}]}'
        return 200, "text/html", "<html><div id=app></div><p>DB그룹 채용</p></html>"

    monkeypatch.setattr(c, "fetch_html", fake)
    text, html = c.fetch_text_any("https://spa")
    assert len(calls) == 2 and "채용 공고 A" in text and html.startswith("<html>")


def test_fetch_career_site_follows_recruit_links(monkeypatch):
    c = JasoseolClient()
    pages = {
        "https://h/": "<a href='/jobs/1'>채용 공고</a><a href='/about'>회사</a><a href='https://other/jobs'>x</a><p>" + "메인 " * 60 + "</p>",
        "https://h/jobs/1": "<p>" + "직무 상세 " * 60 + "</p>",
    }
    monkeypatch.setattr(c, "fetch_html", lambda u, accept="": (200, "text/html", pages.get(u, "")))
    text = c.fetch_career_site("https://h/", max_pages=5)
    assert "### https://h/" in text and "### https://h/jobs/1" in text and "/about" not in text
