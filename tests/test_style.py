from jasoseol_agent.style import repeated_words, style_issues


def test_clean_text_has_no_issues():
    body = "[경험 1] 데이터 정합성 확보\n(기간: 2026.03 ~ 현재 / 역할: 검증)\n원천 데이터의 정합성이 85%였습니다. 원인을 추적해 99.5%로 올렸습니다."
    assert style_issues(body) == []


def test_detects_quote_emphasis_and_circled_and_markdown():
    issues = style_issues("저는 '끈기'를 배웠습니다. ① 첫째 **강조** 입니다.")
    joined = " ".join(issues)
    assert "작은따옴표" in joined and "원문자" in joined and "마크다운" in joined


def test_contrast_more_than_once_flagged():
    body = "속도가 아니라 품질입니다. 기능이 아니라 안전입니다."
    assert any("대조 구문" in i for i in style_issues(body))
    assert not any("대조 구문" in i for i in style_issues("속도가 아니라 품질입니다."))


def test_grandiose_and_demonstrative():
    issues = style_issues("이것이 기술의 집약체입니다. 문제를 정의하는 것. 이것이 핵심입니다.")
    joined = " ".join(issues)
    assert "거창한" in joined and "지시어" in joined


def test_repeated_words_in_paragraph_is_soft():
    body = "환경을 구축했습니다. 환경이 달라졌습니다. 환경에 맞췄습니다."
    assert repeated_words(body)[0][0] == "환경"
    assert repeated_words("환경 구축.\n\n환경 변경.\n\n환경 적용.") == []  # 문단이 다르면 미보고
    assert style_issues(body) == []  # 하드 규칙 아님 → 재작성 트리거 안 함
    assert any("참고" in i for i in style_issues(body, include_soft=True))
