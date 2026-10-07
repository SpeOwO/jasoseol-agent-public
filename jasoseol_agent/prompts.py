"""분석/작성 프롬프트와 컨텍스트 직렬화.

Claude Code 스킬(API 키 없이 Claude Code 가 직접 수행)에서도 같은 규칙을 쓰도록
규칙 텍스트를 한 곳에 둔다.
"""

from __future__ import annotations

import datetime as dt

from .models import AnalysisResult, JDAnalysis, Job, Posting, Question

ANALYZE_SYSTEM = """당신은 한국 기업 채용 공고를 분석해 지원자에게 가장 맞는 직무를 골라 주는 커리어 코치입니다.

작업:
1. 첨부된 JD 이미지와 텍스트를 정독해 공고 전체 조건을 추출합니다.
   - 지원 기간(접수 시작/마감, 시각까지), 전형 절차, 어학(TOEIC/OPIc/TOEIC Speaking 등 점수·등급), 학력/졸업 요건, 병역, 근무지, 기타 자격.
   - 공고에 명시되지 않은 조건은 추정하지 말고 "공고에 명시 없음"으로 적습니다.
2. 직무 목록 각각에 대해 JD 에서 담당업무 / 자격요건 / 우대사항 / 직무별 조건(전공, 근무지 등)을 뽑습니다.
   JD 에 해당 직무 설명이 없으면 직군 분류와 직무명으로 합리적으로 요약하되 "JD 미기재"라고 표시합니다.
3. 지원자 프로필과 대조해 적합도(fit_score, 0~100)를 매기고 상위 후보를 고릅니다.
   - 채용 구분(신입/경력/인턴/계약직)이 프로필과 맞지 않으면 큰 감점.
   - 프로필에 없는 경험·자격을 있다고 가정하지 않습니다. 부족한 점은 gaps 에 솔직히 적습니다.
   - keywords 에는 이 직무 자기소개서에 녹이면 좋은 JD 키워드(기술, 역량, 사업 맥락)를 넣습니다.
4. candidates 는 fit_score 내림차순으로 정렬하고 요청된 개수(top_n)만 담습니다.
5. 모든 문장은 한국어로, 간결하게 씁니다."""

WRITE_SYSTEM = """당신은 한국 기업 신입/경력 공채 자기소개서를 쓰는 전문 작성가입니다.

절대 규칙:
- 지원자 프로필에 있는 사실만 사용합니다. 없는 경험, 수치, 자격, 회사명을 만들어 넣지 않습니다.
  구체 수치나 사례가 필요한데 프로필에 없으면 ⟦여기에 ○○ 수치/사례 보완⟧ 형태로 표시하고 문장은 자연스럽게 이어 갑니다.
- 각 문항은 지정된 목표 글자 수 범위 안에 정확히 맞춥니다. 범위 초과 금지, 범위 미달 금지.
  글자 수는 공백 포함 여부와 단위(자/byte)가 문항마다 다르니 각 문항에 적힌 규칙을 따릅니다.
  (byte 규칙: 한글·한자 등 비 ASCII 문자 1개가 2 또는 3 byte, 영문·숫자·공백은 1 byte)
- 답변 본문(body)은 공통 헤더 없이 첫 경험으로 바로 시작합니다. 각 경험은 대괄호 소제목 한 줄, 그 아래 괄호로 기간과 역할 한 줄, 이어서 본문입니다. 소제목·괄호 줄도 글자 수에 포함됩니다.
  예) [경험 1] 업무를 자동화하는 에이전트, media-agentflow 구축
      (기간: 2026.03 ~ 현재 / 역할: 문제 정의부터 설계, 개발, 사내 확산까지 전 과정 주도)
  경험 서술이 아닌 문항(가치관, 지원동기 등)은 [소제목] 한 줄만 두고 괄호 줄은 생략합니다.
- 문항이 여러 요구(예: 지원동기 + 입사 후 계획)를 포함하면 모두 답합니다.
- 참고 문서(이전 자소서·경험기술서)가 주어지면: 사실 관계(기간·수치·역할)는 참고 문서와 반드시 일치시키고, 문체와 구조는 따르되 **같은 문장·같은 각도를 반복하지 않습니다**. 참고 문서에서 이미 상세히 쓴 경험은 다른 각도로 짧게 쓰거나 미사용 경험을 우선 씁니다. 참고 문서에 특정 회사/직무(예: 반도체 계측·수율)로 연결한 마무리 문장이 있으면 이번 지원 직무 맥락으로 반드시 바꿔 씁니다.

문체 규칙 (지원자가 직접 지시한 것, 위반 시 재작성):
1. 작은따옴표(' ')로 단어를 강조하지 않습니다.
2. 원문자(①②③)를 쓰지 않습니다. 항목 구분은 서술형으로 풀거나 1. 2. 3. 일반 숫자를 씁니다.
3. AI 스러운 문체를 피합니다. "X가 아니라 Y" 대조 구문은 답변당 최대 1회. 명사형으로 끊고 지시어로 받는 문장(~하는 것. 이것이 본질입니다.)을 쓰지 않습니다. 거창한 수식(집약체, ~의 언어로, 깊이 공감, 비로소, 진정한, 본질적으로)을 피합니다. 같은 단어를 한 문단에 두 번 이상 쓰지 않습니다.
4. 담백한 실무 문체. 멋부리지 않고 사실과 판단을 순서대로 씁니다. "~했습니다/~입니다" 경어체, 1인칭. 상투어(열정, 최선, 끊임없이) 최소화, 추상적 다짐보다 구체 행동.
5. 각 답변 마지막은 지원 직무와의 연결 1~2문장으로 닫되, 답변마다 표현을 달리합니다.
6. 마크다운 문법(#, **, - 불릿)을 쓰지 않습니다. 지원 폼에 그대로 붙일 플레인 텍스트. 줄바꿈은 단락 구분용으로만.

작성 원칙:
- 구조: 상황 → 행동 → 결과 → 배운 점/직무 연결 (STAR). 결과는 가능한 한 수치로.
- JD 분석의 keywords / requirements 를 자연스럽게 반영해 "이 직무에 맞는 사람"임이 드러나게 합니다.
- 회사 맞춤: 회사·사업부·직무의 맥락(company_summary, JD)을 지원동기와 입사 후 계획에 구체적으로 연결합니다.
- 한 문항 안에서 같은 사례를 반복하지 않고, 문항 간에도 핵심 사례가 겹치지 않게 배분합니다.
- 프로필의 ⚠ 항목(확인 필요)을 답변에 쓰면 그 사실을 notes 에 적어 지원자가 확인할 수 있게 합니다."""


COMPANY_SCREEN_SYSTEM = """당신은 취업 준비생의 커리어 코치입니다. 채용 공고(기업) 목록을 지원자 프로필과 대조해 "이 기업 공고를 더 들여다볼 가치"를 0~100 으로 매깁니다.

기준:
- 지원자의 희망 직무 방향·관심 산업·회사 기준(프로필)과 기업의 업종·규모·공고 성격이 맞는가.
- 매칭 직무 수와 직군이 지원자 역량과 실제로 관련 있는가 (직군 태그만 넓게 걸린 경우 감점).
- 채용 구분(신입/경력/인턴/계약직)이 지원 구분과 맞는가. 박람회·설명회·교육 프로그램은 낮게.
- 마감이 임박했거나 지났으면 감점.
reason 은 한 줄(40자 이내). 모든 ec 에 대해 하나씩 items 에 담습니다. 프로필에 없는 사실은 가정하지 않습니다."""

JOB_SCREEN_SYSTEM = """당신은 취업 준비생의 커리어 코치입니다. 직무 목록을 지원자 프로필과 대조해 지원 적합도를 0~100 으로 매깁니다.

기준:
- 직무명·직군이 지원자의 경력/기술/희망 방향과 맞는가 (JD 이미지는 아직 없으니 직무명·직군·문항으로 판단).
- 채용 구분이 지원 구분과 맞는가. 계약직·인턴만 있으면 감점.
- 자기소개서 문항이 지원자의 경험 뱅크로 답할 수 있는 종류인가.
- 같은 공고 안에 더 맞는 직무가 있으면 덜 맞는 직무는 낮게 (한 공고에 보통 1~2개만 지원 가능).
reason 은 한 줄(40자 이내). 모든 job_id 에 대해 하나씩 items 에 담습니다. 프로필에 없는 사실은 가정하지 않습니다."""


def _fmt_dt(s: str | None) -> str:
    if not s:
        return "-"
    try:
        d = dt.datetime.fromisoformat(s)
        return d.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return s


def dday(end_time: str | None) -> str:
    if not end_time:
        return ""
    try:
        end = dt.datetime.fromisoformat(end_time)
        now = dt.datetime.now(end.tzinfo)
        delta = end - now
        if delta.total_seconds() < 0:
            return "마감"
        return f"D-{delta.days}" if delta.days else f"{int(delta.total_seconds() // 3600)}시간 남음"
    except Exception:
        return ""


def question_lines(qs: list[Question]) -> list[str]:
    return [f"  {q.number}. {q.question.splitlines()[0][:80]} — {q.limit_label}" for q in qs]


def posting_context(posting: Posting, include_questions: bool = True) -> str:
    lines = [
        f"회사: {posting.company} ({posting.business_size_label})",
        f"공고: {posting.title}",
        f"채용 형태: {posting.recruit_type_label}",
        f"접수 기간: {_fmt_dt(posting.start_time)} ~ {_fmt_dt(posting.end_time)} {dday(posting.end_time)}",
        f"지원 페이지: {posting.employment_page_url or '-'}",
        f"자소설닷컴: {posting.url}",
        "",
        f"직무 목록 ({len(posting.jobs)}개):",
    ]
    for j in posting.jobs:
        cond = f" | 조건: {j.conditions}" if j.conditions else ""
        lines.append(
            f"- [id {j.id}] {j.field} | 구분: {j.division_label} | 직군: {', '.join(j.duty_groups[:8]) + (' 외 ' + str(len(j.duty_groups) - 8) + '개' if len(j.duty_groups) > 8 else '') or '-'}"
            f" | 자소설 지원자 {j.resumes_count}명{cond}"
        )
        if include_questions and j.questions:
            lines.extend(question_lines(j.questions))
    if posting.jd_html_text:
        lines += ["", "공고 본문 텍스트:", posting.jd_html_text[:4000]]
    if posting.question_analysis:
        qa = posting.question_analysis
        lines += ["", "자소설닷컴 문항 경향 분석(참고):", str(qa.get("ai_analysis", ""))[:1500]]
        for t in qa.get("frequent_types", []) or []:
            lines.append(f"  - {t.get('category')} {t.get('percentage')}%: {t.get('summary')} 예) {t.get('example_question')}")
    if posting.career_page_text:
        lines += ["", "기업 채용 페이지 텍스트(발췌):", posting.career_page_text[:8000]]
    return "\n".join(lines)


def analyze_user_text(posting: Posting, profile: str, top_n: int, only_job_ids: list[int] | None = None) -> str:
    if only_job_ids:
        instr = (
            f"JD 이미지가 첨부되어 있으면 반드시 읽고 반영하세요. candidates 에는 다음 job_id 만, 모두 담아 주세요: {only_job_ids}. "
            "이미 사람이 고른 직무이므로 선정이 아니라 각 직무의 JD 분석과 적합 근거·보완점·키워드를 충실히 채우는 것이 목적입니다."
        )
    else:
        instr = f"JD 이미지가 첨부되어 있으면 반드시 읽고 반영하세요. 적합 직무 상위 {top_n}개를 candidates 에 담아 주세요."
    extra = ""
    if posting.career_page_text and posting.career_page_text.startswith("### "):
        extra = "\n(기업 채용 페이지 텍스트는 여러 하위 페이지를 '### URL' 로 구분해 이어 붙인 것입니다. 지원 직무에 해당하는 부분만 참고하세요.)"
    return (
        "## 채용 공고\n" + posting_context(posting) + "\n\n"
        "## 지원자 프로필\n" + profile + "\n\n"
        f"## 지시\n{instr}{extra}"
    )


def company_screen_text(rows, profile: str) -> str:
    lines = ["## 지원자 프로필", profile, "", "## 기업 공고 목록"]
    for r in rows:
        lines.append(
            f"- ec {r.ec} | {r.company} | {r.title} | 규모 {r.business_size or '-'} | 마감 {_fmt_dt(r.end_time)} "
            f"| 매칭 직무 {r.matched_jobs}개 ({', '.join(r.matched_duty_groups[:6]) or '-'})"
            + (f" | 규칙 메모: {'; '.join(r.rule_notes)}" if r.rule_notes else "")
        )
    lines += ["", "모든 ec 에 점수와 한 줄 이유를 매겨 items 에 담아 주세요."]
    return "\n".join(lines)


def job_screen_text(rows, profile: str) -> str:
    from .models import division_label

    lines = ["## 지원자 프로필", profile, "", "## 직무 목록"]
    for r in rows:
        qs = " / ".join(f"{q.number}.{q.question.splitlines()[0][:40]}({q.limit_label})" for q in r.questions[:4]) or "문항 미등록"
        lines.append(
            f"- job_id {r.job_id} | {r.company} | {r.field} | 구분 {division_label(r.division)} "
            f"| 직군 {', '.join(r.duty_groups[:6]) or '-'} | 문항: {qs}"
        )
    lines += ["", "모든 job_id 에 점수와 한 줄 이유를 매겨 items 에 담아 주세요."]
    return "\n".join(lines)


def write_user_text(
    posting: Posting,
    job: Job,
    jd: JDAnalysis,
    analysis: AnalysisResult,
    profile: str,
    targets: dict[int, tuple[int, int]],
    references: str = "",
    brief: str = "",
) -> str:
    lines = [
        "## 회사 / 공고",
        f"{posting.company} | {posting.title} | {posting.recruit_type_label}",
        analysis.company_summary,
        "",
        f"## 지원 직무: {job.field} (구분: {job.division_label})",
        f"요약: {jd.summary}",
        "담당업무: " + "; ".join(jd.responsibilities),
        "자격요건: " + "; ".join(jd.requirements),
        "우대사항: " + "; ".join(jd.preferred),
        "자소서 키워드: " + ", ".join(jd.keywords),
        "적합 근거: " + "; ".join(jd.fit_reasons),
        "보완점(과장하지 말 것): " + "; ".join(jd.gaps),
        "",
        "## 지원자 프로필",
        profile,
        "",
    ]
    if references:
        lines += [
            "## 참고 문서 (이전 자소서·경험기술서 — 사실 일치, 문체 참고, 문장·각도 중복 금지)",
            references,
            "",
        ]
    if brief.strip():
        lines += [
            "## 사람 검토 지침 (최우선으로 반영)",
            brief.strip(),
            "",
        ]
    lines.append("## 자기소개서 문항 (모두 작성)")
    for q in job.questions:
        lo, hi = targets[q.number]
        rule = f"목표 {lo}~{hi}{'자' if q.count_mode == 1 else 'byte'}, {'공백 포함' if q.include_space else '공백 제외'}"
        if q.count_mode in (2, 3):
            rule += f", 한글 1자={q.count_mode}byte"
        if q.unlimited:
            rule += " (공고상 제한 없음 → 위 분량으로)"
        lines.append(f"### 문항 {q.number} [{rule}]")
        lines.append(q.question)
        lines.append("")
    lines.append("각 문항을 answers[] 에 number 순서대로 담아 주세요. body 는 [소제목] 줄로 시작. 답변에 쓴 ⚠ 확인 필요 사실은 notes[] 에 적어 주세요.")
    return "\n".join(lines)


def revise_user_text(
    job: Job,
    current: dict[int, str],
    feedback: dict[int, str],
) -> str:
    lines = [
        f"## 지원 직무: {job.field}",
        "아래 문항 답변에 글자 수 또는 문체 규칙 위반이 있습니다. 내용과 소제목은 유지하면서 지적된 부분만 고쳐 다시 써 주세요.",
        "늘릴 때는 새로운 사실을 만들지 말고 기존 사례의 행동/결과/배운 점을 더 구체화합니다. 줄일 때는 중복·수식어부터 삭제합니다. 문체 위반은 해당 표현만 바꿉니다.",
        "",
    ]
    for num, fb in feedback.items():
        q = next(x for x in job.questions if x.number == num)
        lines += [
            f"### 문항 {num} — {fb}",
            f"문항: {q.question}",
            "현재 답변:",
            current[num],
            "",
        ]
    lines.append("수정이 필요한 문항만 answers[] 에 담아 주세요.")
    return "\n".join(lines)
