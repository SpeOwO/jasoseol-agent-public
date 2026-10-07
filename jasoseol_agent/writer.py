"""자기소개서 작성: 문항별 초안 → 글자 수·문체 검증 → 위반 문항만 재작성 루프"""

from __future__ import annotations

from .charcount import count_chars, normalize, target_range
from .llm import LLM, text_block
from .models import AnalysisResult, CoverLetter, CoverLetterDraft, JDAnalysis, Job, Posting, WrittenAnswer
from .prompts import WRITE_SYSTEM, revise_user_text, write_user_text
from .style import soft_style_issues, style_issues


def measure(job: Job, number: int, body: str) -> int:
    q = next(x for x in job.questions if x.number == number)
    return count_chars(body, q.count_mode, q.include_space)


def write_cover_letter(
    posting: Posting,
    job: Job,
    jd: JDAnalysis,
    analysis: AnalysisResult,
    profile: str,
    llm: LLM,
    references: str = "",
    brief: str = "",
    fill_ratio: float = 0.95,
    unlimited_default: int = 1000,
    max_rounds: int = 3,
    check_style: bool = True,
    log=print,
) -> CoverLetter:
    if not job.questions:
        raise ValueError(f"{job.field}: 자기소개서 문항이 없습니다 (자소설닷컴에 미등록).")

    targets = {q.number: target_range(q.total_count, fill_ratio, unlimited_default) for q in job.questions}
    unit = {q.number: ("자" if q.count_mode == 1 else "byte") for q in job.questions}

    log(f"[write] {job.field}: 문항 {len(job.questions)}개 초안 작성" + (" (참고 문서 포함)" if references else ""))
    draft = llm.parse(
        system=WRITE_SYSTEM,
        content=[text_block(write_user_text(posting, job, jd, analysis, profile, targets, references, brief))],
        output_format=CoverLetterDraft,
        effort="high",
    )
    current: dict[int, str] = {a.number: normalize(a.body) for a in draft.answers}
    rounds: dict[int, int] = {n: 1 for n in current}
    notes: list[str] = list(draft.notes or [])

    for q in job.questions:
        if q.number not in current:
            current[q.number] = ""
            rounds[q.number] = 0

    for r in range(max_rounds):
        feedback: dict[int, str] = {}
        for q in job.questions:
            problems: list[str] = []
            lo, hi = targets[q.number]
            n = measure(job, q.number, current[q.number])
            if not (lo <= n <= hi):
                diff = (n - hi) if n > hi else (lo - n)
                verb = f"{diff}{unit[q.number]} 이상 줄여서" if n > hi else f"{diff}{unit[q.number]} 이상 늘려서"
                problems.append(
                    f"글자 수: 현재 {n}{unit[q.number]} → 목표 {lo}~{hi}{unit[q.number]} "
                    f"({'공백 포함' if q.include_space else '공백 제외'}). {verb} 범위 안에 맞출 것."
                )
            issues = style_issues(current[q.number]) if check_style else []
            problems += [f"문체: {i}" for i in issues]
            status = "OK" if not problems else f"{'글자수 ' if problems and problems[0].startswith('글자 수') else ''}{'문체 ' if issues else ''}위반"
            log(f"[write]   문항 {q.number}: {n}{unit[q.number]} / 목표 {lo}~{hi}, 문체 이슈 {len(issues)}건 → {status}")
            if problems:
                feedback[q.number] = " / ".join(problems)
        if not feedback:
            break
        log(f"[write] {job.field}: {len(feedback)}개 문항 재작성 (round {r + 2}/{max_rounds + 1})")
        fixed = llm.parse(
            system=WRITE_SYSTEM,
            content=[text_block(revise_user_text(job, current, feedback))],
            output_format=CoverLetterDraft,
            effort="medium",
        )
        notes += [n for n in (fixed.notes or []) if n not in notes]
        for a in fixed.answers:
            if a.number in feedback:
                new_body = normalize(a.body)
                lo, hi = targets[a.number]
                old_score = _score(job, a.number, current[a.number], lo, hi, check_style)
                new_score = _score(job, a.number, new_body, lo, hi, check_style)
                # 더 나빠졌으면 이전 버전 유지
                if new_score <= old_score:
                    current[a.number] = new_body
                rounds[a.number] = rounds.get(a.number, 0) + 1

    answers = []
    remaining_style: dict[int, list[str]] = {}
    for q in job.questions:
        lo, hi = targets[q.number]
        body = current[q.number]
        answers.append(
            WrittenAnswer(
                question=q, body=body, count=measure(job, q.number, body),
                target_min=lo, target_max=hi, rounds=rounds.get(q.number, 0),
            )
        )
        if check_style:
            iss = style_issues(body) + soft_style_issues(body)
            if iss:
                remaining_style[q.number] = iss
    bad = [a.question.number for a in answers if not a.ok]
    if bad:
        log(f"[write] {job.field}: 문항 {bad} 은 {max_rounds}회 조정 후에도 글자 수 범위를 벗어남 — 산출물에 표시함")
    if remaining_style:
        log(f"[write] {job.field}: 문체 이슈 잔존 {remaining_style}")
    return CoverLetter(job_id=job.id, job_field=job.field, answers=answers, notes=notes, style_issues=remaining_style)


def _dist(n: int, lo: int, hi: int) -> int:
    if n < lo:
        return lo - n
    if n > hi:
        return n - hi
    return 0


def _score(job: Job, number: int, body: str, lo: int, hi: int, check_style: bool) -> int:
    """낮을수록 좋음: 글자 수 이탈량 + 문체 이슈당 큰 페널티"""
    s = _dist(measure(job, number, body), lo, hi)
    if check_style:
        s += 50 * len(style_issues(body))
    return s
