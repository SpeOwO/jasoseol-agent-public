"""데이터 모델.

수집 단계(자소설닷컴 API) 모델과 LLM 구조화 출력 모델을 함께 둔다.
LLM 출력 모델은 structured outputs 스키마로 그대로 쓰이므로
dict / 수치 제약(ge, le) 같은 스키마 비호환 요소를 넣지 않는다.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel

DIVISION_LABELS = {
    0: "전체",
    1: "신입",
    2: "경력",
    3: "인턴",
    4: "계약직",
    5: "신입/경력",
    6: "신입/인턴",
    7: "교육",
}
RECRUIT_TYPE_LABELS = {0: "공채(접수 기간 지정)", 1: "수시"}
BUSINESS_SIZE_LABELS = {
    "big_business": "대기업",
    "middle_market": "중견기업",
    "public": "공기업/공공기관",
    "small_business": "중소기업",
    "foreign": "외국계",
}

# 자소설닷컴 employments[]에 붙는 공고 조건 필드 (대부분 null이지만 있으면 그대로 노출)
CONDITION_FIELDS = [
    "english_score_requirement",
    "grades_fulfillment",
    "certificate_requirement",
    "graduate_condition",
    "work_type",
    "self_introduction_type",
    "written_test",
    "linkage_recruitment",
    "youth_intern",
    "period",
    "period_start",
    "period_end",
]


def division_label(codes: list[int] | int | None) -> str:
    if codes is None:
        return "-"
    if isinstance(codes, int):
        codes = [codes]
    return "/".join(DIVISION_LABELS.get(c, str(c)) for c in codes) or "-"


# ---------------------------------------------------------------------------
# 수집 모델
# ---------------------------------------------------------------------------


class Question(BaseModel):
    """자기소개서 문항. total_count=0 이면 글자 수 제한 없음."""

    id: int
    number: int
    subject: Optional[str] = None
    question: str
    total_count: int = 0
    count_mode: int = 1  # 1=자, 2=byte(한글 2), 3=byte(한글 3)
    include_space: bool = True
    is_character: bool = True

    @property
    def unlimited(self) -> bool:
        return not self.total_count

    @property
    def limit_label(self) -> str:
        if self.unlimited:
            return "제한 없음"
        unit = "자" if self.count_mode == 1 else "byte"
        space = "공백 포함" if self.include_space else "공백 제외"
        return f"{self.total_count}{unit} ({space})"


class Job(BaseModel):
    id: int
    field: str
    division: list[int] = []
    duty_group_ids: list[int] = []
    duty_groups: list[str] = []
    resumes_count: int = 0
    conditions: dict[str, str] = {}
    questions: list[Question] = []

    @property
    def division_label(self) -> str:
        return division_label(self.division)


class Posting(BaseModel):
    ec: int
    url: str
    company: str
    title: str
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    recruit_type: int = 0
    employment_page_url: Optional[str] = None
    company_group_id: Optional[int] = None
    business_size: Optional[str] = None
    jd_image_urls: list[str] = []
    jd_html_text: str = ""
    career_page_text: str = ""
    question_analysis: Optional[dict] = None
    jobs: list[Job] = []
    collected_at: str = ""

    @property
    def recruit_type_label(self) -> str:
        return RECRUIT_TYPE_LABELS.get(self.recruit_type, str(self.recruit_type))

    @property
    def business_size_label(self) -> str:
        return BUSINESS_SIZE_LABELS.get(self.business_size or "", self.business_size or "-")

    def job(self, job_id: int) -> Job:
        for j in self.jobs:
            if j.id == job_id:
                return j
        raise KeyError(f"job id {job_id} 없음")


# ---------------------------------------------------------------------------
# LLM 출력 모델 (structured outputs)
# ---------------------------------------------------------------------------


class JDAnalysis(BaseModel):
    job_id: int
    job_field: str
    summary: str
    responsibilities: list[str]
    requirements: list[str]
    preferred: list[str]
    conditions: list[str]
    fit_score: int
    fit_reasons: list[str]
    gaps: list[str]
    keywords: list[str]


class PostingConditions(BaseModel):
    apply_period: str
    language: list[str]
    education: list[str]
    process: list[str]
    other: list[str]


class AnalysisResult(BaseModel):
    company_summary: str
    conditions: PostingConditions
    candidates: list[JDAnalysis]
    notes: list[str]


class Answer(BaseModel):
    number: int
    body: str


class CoverLetterDraft(BaseModel):
    answers: list[Answer]
    notes: list[str] = []  # 답변에 쓴 ⚠ 확인 필요 사실


class CompanyScore(BaseModel):
    ec: int
    score: int
    reason: str


class CompanyScreen(BaseModel):
    items: list[CompanyScore]


class JobScore(BaseModel):
    job_id: int
    score: int
    reason: str


class JobScreen(BaseModel):
    items: list[JobScore]


# ---------------------------------------------------------------------------
# 단계형 파이프라인 (runs/<name>/)
# ---------------------------------------------------------------------------


class RunConfig(BaseModel):
    name: str
    start: str  # YYYY-MM-DD
    end: str
    mode: str = "open"  # open=기간 중 접수 중인 공고, opened=기간에 시작한 공고
    duty_groups: list[int] = []  # 입력 직군 id (중분류면 하위 소분류로 확장)
    duty_groups_expanded: list[int] = []
    divisions: list[int] = [1, 5, 6]  # 신입, 신입/경력, 신입/인턴
    business_sizes: list[str] = []  # 빈 리스트 = 전체
    exclude_keywords: list[str] = ["박람회", "설명회"]
    score_threshold: int = 60  # 에이전트 점수 기본 선택 기준
    created_at: str = ""


class CandJob(BaseModel):
    id: int
    division: list[int] = []
    duty_group_ids: list[int] = []


class Candidate(BaseModel):
    ec: int
    company: str
    title: str
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    recruit_type: int = 0
    business_size: Optional[str] = None
    business_type: Optional[str] = None
    jobs: list[CandJob] = []


class CompanyRow(BaseModel):
    ec: int
    company: str
    title: str
    end_time: Optional[str] = None
    business_size: Optional[str] = None
    matched_jobs: int = 0
    matched_duty_groups: list[str] = []
    rule_pass: bool = True
    rule_notes: list[str] = []
    agent_score: Optional[int] = None
    agent_reason: str = ""
    selected: bool = False
    human_note: str = ""


class JobRow(BaseModel):
    ec: int
    company: str
    job_id: int
    field: str
    division: list[int] = []
    duty_groups: list[str] = []
    questions: list[Question] = []
    rule_pass: bool = True
    rule_notes: list[str] = []
    agent_score: Optional[int] = None
    agent_reason: str = ""
    selected: bool = False
    human_note: str = ""


# ---------------------------------------------------------------------------
# 최종 산출물
# ---------------------------------------------------------------------------


class WrittenAnswer(BaseModel):
    question: Question
    body: str
    count: int
    target_min: int
    target_max: int
    rounds: int

    @property
    def ok(self) -> bool:
        return self.target_min <= self.count <= self.target_max


class CoverLetter(BaseModel):
    job_id: int
    job_field: str
    answers: list[WrittenAnswer]
    notes: list[str] = []          # 확인 필요 사실 (LLM 보고)
    style_issues: dict[int, list[str]] = {}  # 최종본에 남은 문체 위반 (문항 번호별)
