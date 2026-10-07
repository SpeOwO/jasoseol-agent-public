"""LLM 을 가짜로 바꿔 writer 의 검증·재조정 루프를 검증"""

from jasoseol_agent.charcount import count_chars
from jasoseol_agent.models import (
    AnalysisResult,
    Answer,
    CoverLetterDraft,
    JDAnalysis,
    Job,
    Posting,
    PostingConditions,
    Question,
)
from jasoseol_agent.writer import write_cover_letter


class FakeLLM:
    """1회차: 문항1 부족, 문항2 OK / 2회차: 문항1 을 목표 범위로 보정"""

    def __init__(self):
        self.calls = 0

    def parse(self, *, system, content, output_format, max_tokens=16000, effort=None):
        self.calls += 1
        if self.calls == 1:
            return CoverLetterDraft(answers=[Answer(number=1, body="[짧음]\n" + "가" * 50), Answer(number=2, body="[적당]\n" + "나" * 93)])
        # 재작성 요청: 문항 1 만 담아 보냄
        assert "문항 1" in content[0]["text"] and "문항 2 —" not in content[0]["text"]
        return CoverLetterDraft(answers=[Answer(number=1, body="[보정]\n" + "가" * 94)])


def _fixture():
    qs = [
        Question(id=1, number=1, question="지원동기", total_count=100, count_mode=1, include_space=True),
        Question(id=2, number=2, question="성장과정", total_count=100, count_mode=1, include_space=True),
    ]
    job = Job(id=1, field="데이터엔지니어", division=[1], questions=qs)
    posting = Posting(ec=1, url="u", company="회사", title="공채", jobs=[job])
    jd = JDAnalysis(
        job_id=1, job_field="데이터엔지니어", summary="", responsibilities=[], requirements=[], preferred=[],
        conditions=[], fit_score=90, fit_reasons=[], gaps=[], keywords=[],
    )
    analysis = AnalysisResult(
        company_summary="", conditions=PostingConditions(apply_period="", language=[], education=[], process=[], other=[]),
        candidates=[jd], notes=[],
    )
    return posting, job, jd, analysis


def test_writer_revises_only_failing_answers():
    posting, job, jd, analysis = _fixture()
    llm = FakeLLM()
    letter = write_cover_letter(posting, job, jd, analysis, "프로필", llm, references="참고", log=lambda *_: None)
    assert llm.calls == 2
    a1, a2 = letter.answers
    assert a1.ok and a1.count == count_chars(a1.body) == 99
    assert a2.ok and a2.rounds == 1
    assert a1.rounds == 2
    assert (a1.target_min, a1.target_max) == (95, 100)


def test_writer_keeps_better_version_when_revision_regresses():
    posting, job, jd, analysis = _fixture()

    class Worse(FakeLLM):
        def parse(self, **kw):
            self.calls += 1
            if self.calls == 1:
                return CoverLetterDraft(answers=[Answer(number=1, body="가" * 90), Answer(number=2, body="나" * 97)])
            return CoverLetterDraft(answers=[Answer(number=1, body="가" * 10)])  # 더 나빠짐

    letter = write_cover_letter(posting, job, jd, analysis, "프로필", Worse(), max_rounds=1, log=lambda *_: None)
    assert letter.answers[0].count == 90 and not letter.answers[0].ok


def test_writer_flags_style_violations_and_passes_references():
    posting, job, jd, analysis = _fixture()

    class Styled(FakeLLM):
        def parse(self, **kw):
            self.calls += 1
            text = kw["content"][0]["text"]
            if self.calls == 1:
                assert "참고 문서" in text and "REFDOC" in text
                return CoverLetterDraft(
                    answers=[Answer(number=1, body="[x]\n" + "'강조' ① " + "가" * 88), Answer(number=2, body="나" * 97)],
                    notes=["⚠ 원격 PC 솔루션 시작 시점 확인"],
                )
            assert "문체: 작은따옴표" in text and "원문자" in text
            return CoverLetterDraft(answers=[Answer(number=1, body="[x]\n" + "가" * 93)])

    letter = write_cover_letter(posting, job, jd, analysis, "프로필", Styled(), references="REFDOC", log=lambda *_: None)
    assert letter.answers[0].ok and letter.style_issues == {}
    assert letter.notes == ["⚠ 원격 PC 솔루션 시작 시점 확인"]
