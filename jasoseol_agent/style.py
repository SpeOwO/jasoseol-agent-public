"""문체 규칙 자동 검사.

LLM 이 지키지 못한 규칙을 잡아 재작성 피드백으로 넘긴다.
"""

from __future__ import annotations

import re
from collections import Counter

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"
GRANDIOSE = ["집약체", "의 언어로", "깊이 공감", "비로소", "진정한", "본질적으로", "패러다임"]
# 영어를 직번역한 듯한 AI 문체 어휘. 하드 = 재작성, 소프트 = 가능하면 우리말로.
# 기술 용어(산출물, 명세, 컨텍스트, 하네스, 워크플로우, 툴체인, 트러블슈팅, 가드레일, 체크포인트, 비결정성)와
# 일상적 용어(도식화, 재조립, 오케스트레이션, 인사이트, 시너지, 가시화)는 허용.
TRANSLATED_HARD = ["환류", "플라이휠", "내재화", "레버리지", "임팩트", "어젠다"]
TRANSLATED_SOFT = ["파이프라인화"]
CONTRAST_RE = re.compile(r"[가이]\s*아니라|[가이]\s*아닌")
QUOTE_EMPHASIS_RE = re.compile(r"(?<![A-Za-z0-9])'[^'\n]{1,30}'(?![A-Za-z0-9])")
MARKDOWN_RE = re.compile(r"(^|\n)\s*(#{1,6}\s|[-*]\s|\d+\)\s)|\*\*")
DEMONSTRATIVE_RE = re.compile(r"(것|일|점)\.\s*(이것|그것|이는|이것이|그것이)\s")


def style_issues(body: str, include_soft: bool = False) -> list[str]:
    """하드 규칙 위반 목록. include_soft=True 면 단어 반복(참고용)도 포함.

    단어 반복은 주제어(공정, AI, 데이터 …)가 자연히 반복되는 승인된 문서에서도 걸리므로
    재작성을 강제하지 않고 산출물에 참고로만 표시한다.
    """
    issues: list[str] = []
    if QUOTE_EMPHASIS_RE.search(body):
        issues.append("작은따옴표(' ')로 단어를 강조한 부분 제거")
    if any(c in body for c in CIRCLED):
        issues.append("원문자(①②③) 사용 금지 → 서술형 또는 1. 2. 3.")
    if MARKDOWN_RE.search(body):
        issues.append("마크다운 문법(#, **, - 불릿) 제거, 플레인 텍스트로")
    n_contrast = len(CONTRAST_RE.findall(body))
    if n_contrast > 1:
        issues.append(f"'X가 아니라 Y' 대조 구문 {n_contrast}회 → 답변당 최대 1회")
    found = [w for w in GRANDIOSE if w in body]
    if found:
        issues.append("거창한 수식 제거: " + ", ".join(found))
    if DEMONSTRATIVE_RE.search(body):
        issues.append("명사형으로 끊고 지시어로 받는 문장(~하는 것. 이것이 …) 풀어쓰기")
    if "·" in body:
        issues.append(f"가운뎃점(·) {body.count('·')}회 → 쉼표·조사(와/과, 및)로 풀어쓰기 (키보드로 잘 쓰지 않는 기호)")
    tr = [w for w in TRANSLATED_HARD if w in body]
    if tr:
        issues.append("영어 직번역투 어휘 제거(우리말로 풀어쓰기): " + ", ".join(tr))
    if include_soft:
        issues += soft_style_issues(body)
    return issues


def soft_style_issues(body: str) -> list[str]:
    out: list[str] = []
    rep = repeated_words(body)
    if rep:
        out.append("(참고) 한 문단 안 같은 단어 반복: " + ", ".join(f"{w}×{c}" for w, c in rep[:5]))
    tr = [w for w in TRANSLATED_SOFT if w in body]
    if tr:
        out.append("(참고) 기술 외래어, 가능하면 우리말로: " + ", ".join(tr))
    return out


_TOKEN_RE = re.compile(r"[가-힣A-Za-z]{2,}")
_STOP = {"있습니다", "했습니다", "입니다", "합니다", "이를", "위해", "통해", "대한", "그리고", "하지만", "또한", "것을", "것이", "수", "및", "등"}


def repeated_words(body: str, threshold: int = 3) -> list[tuple[str, int]]:
    """문단 단위로 명사성 토큰이 threshold 회 이상 나오면 보고 (조사 붙은 형태는 어간 3자로 근사)."""
    out: Counter = Counter()
    for para in body.split("\n\n"):
        toks = [_stem(t) for t in _TOKEN_RE.findall(para)]
        toks = [t for t in toks if t and t not in _STOP and len(t) >= 2]
        for w, c in Counter(toks).items():
            if c >= threshold:
                out[w] = max(out[w], c)
    return sorted(out.items(), key=lambda x: -x[1])


def _stem(tok: str) -> str:
    if re.fullmatch(r"[A-Za-z]+", tok):
        return tok.lower()
    for suf in ("으로써", "에서는", "으로는", "에서", "으로", "에게", "부터", "까지", "처럼", "보다", "에는", "들을", "들이", "은", "는", "이", "가", "을", "를", "의", "에", "로", "와", "과", "도", "만"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 2:
            return tok[: -len(suf)]
    return tok
