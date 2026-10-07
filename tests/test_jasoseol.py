import pytest

from jasoseol_agent.jasoseol import build_posting, extract_content, parse_ec
from jasoseol_agent.models import Question, division_label


@pytest.mark.parametrize(
    "src,expected",
    [
        ("https://jasoseol.com/recruit?ec=105780", 105780),
        ("https://jasoseol.com/recruit?foo=1&ec=105780&bar=2", 105780),
        ("https://jasoseol.com/employment/105780", 105780),
        ("105780", 105780),
    ],
)
def test_parse_ec(src, expected):
    assert parse_ec(src) == expected


def test_parse_ec_invalid():
    with pytest.raises(ValueError):
        parse_ec("https://jasoseol.com/recruit")


def test_extract_content_images_and_text():
    html = '<html><body><div><img src="https://x/a.webp?1"><p>지원자격: 4년제</p><img src="https://x/b.png"></div></body></html>'
    urls, text = extract_content(html)
    assert urls == ["https://x/a.webp?1", "https://x/b.png"]
    assert "지원자격: 4년제" in text


def test_division_label():
    assert division_label([1, 2]) == "신입/경력"
    assert division_label(4) == "계약직"
    assert division_label([]) == "-"


RAW = {
    "id": 105780,
    "name": "LG전자",
    "title": "2026 하반기 신입사원 채용",
    "start_time": "2026-08-24T15:00:00.000+09:00",
    "end_time": "2026-09-13T23:00:00.000+09:00",
    "recruit_type": 0,
    "employment_page_url": "https://lge-recruit.com/",
    "company_group_id": 789,
    "company_group": {"id": 789, "name": "LG전자", "business_size": "big_business"},
    "content": '<div><img src="https://cdn/jd.webp"></div>',
    "employments": [
        {
            "id": 426830,
            "field": "HS사업본부_HR",
            "division": [1],
            "duty_group_ids": [115, 999],
            "resumes_count": 255,
            "english_score_requirement": "TOEIC 700",
            "grades_fulfillment": None,
        },
        {"id": 426831, "field": "HS사업본부_로봇", "division": 1, "duty_group_ids": [179]},
    ],
}


def test_build_posting_maps_fields():
    posting = build_posting(RAW, "https://jasoseol.com/recruit?ec=105780", {115: "인사", 179: "데이터엔지니어"})
    assert posting.company == "LG전자"
    assert posting.business_size_label == "대기업"
    assert posting.jd_image_urls == ["https://cdn/jd.webp"]
    assert len(posting.jobs) == 2
    hr = posting.job(426830)
    assert hr.duty_groups == ["인사"]  # 모르는 id 999 는 무시
    assert hr.conditions == {"english_score_requirement": "TOEIC 700"}
    assert hr.division_label == "신입"
    assert posting.job(426831).division == [1]  # int → list


def test_question_limit_label():
    assert Question(id=1, number=1, question="q", total_count=1000, count_mode=1, include_space=True).limit_label == "1000자 (공백 포함)"
    assert Question(id=1, number=1, question="q", total_count=2000, count_mode=2, include_space=False).limit_label == "2000byte (공백 제외)"
    q = Question(id=1, number=1, question="q", total_count=0)
    assert q.unlimited and q.limit_label == "제한 없음"
