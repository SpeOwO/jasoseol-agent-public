"""산출물 파일 작성 (markdown / json)"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .models import AnalysisResult, CoverLetter, Posting
from .prompts import _fmt_dt, dday


def safe_name(s: str, max_len: int = 40) -> str:
    s = re.sub(r"[\\/:*?\"<>|\s]+", "_", s).strip("_")
    return s[:max_len] or "untitled"


def default_out_dir(posting: Posting, base: str | Path = "out") -> Path:
    return Path(base) / f"{posting.ec}_{safe_name(posting.company)}"


def write_posting(out: Path, posting: Posting) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    (out / "posting.json").write_text(posting.model_dump_json(indent=2, exclude_none=False), encoding="utf-8")
    md = [
        f"# {posting.company} — {posting.title}",
        "",
        f"- 자소설닷컴: {posting.url}",
        f"- 지원 페이지: {posting.employment_page_url or '-'}",
        f"- 기업 규모: {posting.business_size_label}",
        f"- 채용 형태: {posting.recruit_type_label}",
        f"- 접수 기간: {_fmt_dt(posting.start_time)} ~ {_fmt_dt(posting.end_time)} ({dday(posting.end_time) or '-'})",
        f"- JD 이미지: {len(posting.jd_image_urls)}장",
        f"- 수집 시각: {posting.collected_at}",
        "",
        "## 직무 목록",
        "",
        "| id | 직무 | 구분 | 직군 | 자소설 지원자 | 문항 수 | 글자 수 |",
        "|---|---|---|---|---|---|---|",
    ]
    for j in posting.jobs:
        limits = ", ".join(q.limit_label for q in j.questions) or "-"
        md.append(
            f"| {j.id} | {j.field} | {j.division_label} | {', '.join(j.duty_groups[:5]) + (' …' if len(j.duty_groups) > 5 else '') or '-'} "
            f"| {j.resumes_count} | {len(j.questions)} | {limits} |"
        )
    md += ["", "## 직무별 자기소개서 문항", ""]
    for j in posting.jobs:
        md.append(f"### [{j.id}] {j.field} ({j.division_label})")
        if j.conditions:
            md.append(f"- 조건 필드: {j.conditions}")
        if not j.questions:
            md.append("- (자소설닷컴 미등록)")
        for q in j.questions:
            md.append(f"- **{q.number}.** {q.question.replace(chr(10), ' ')} — `{q.limit_label}`")
        md.append("")
    if posting.jd_image_urls:
        md += ["## JD 이미지", ""] + [f"- {u}" for u in posting.jd_image_urls] + [""]
    if posting.jd_html_text:
        md += ["## 공고 본문 텍스트", "", posting.jd_html_text, ""]
    if posting.question_analysis:
        qa = posting.question_analysis
        md += ["## 자소설닷컴 문항 경향 분석 (참고)", "", str(qa.get("ai_analysis", "")), ""]
        for t in qa.get("frequent_types", []) or []:
            md.append(f"- {t.get('category')} ({t.get('percentage')}%): {t.get('summary')} 예) {t.get('example_question')}")
        md.append("")
    if posting.career_page_text:
        md += ["## 기업 채용 페이지 텍스트 (발췌)", "", "```", posting.career_page_text[:8000], "```", ""]
    p = out / "posting.md"
    p.write_text("\n".join(md), encoding="utf-8")
    return p


def write_analysis(out: Path, posting: Posting, analysis: AnalysisResult) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    (out / "analysis.json").write_text(analysis.model_dump_json(indent=2), encoding="utf-8")
    c = analysis.conditions
    md = [
        f"# 직무 분석 — {posting.company} {posting.title}",
        "",
        "## 회사/공고 요약",
        analysis.company_summary,
        "",
        "## 공고 조건",
        f"- 지원 기간: {c.apply_period}",
        "- 어학: " + ("; ".join(c.language) or "공고에 명시 없음"),
        "- 학력/졸업: " + ("; ".join(c.education) or "공고에 명시 없음"),
        "- 전형 절차: " + (" → ".join(c.process) or "공고에 명시 없음"),
        "- 기타: " + ("; ".join(c.other) or "-"),
        "",
        "## 추천 직무 (적합도순)",
        "",
    ]
    for i, jd in enumerate(analysis.candidates, 1):
        job = posting.job(jd.job_id)
        md += [
            f"### {i}. {jd.job_field} — 적합도 {jd.fit_score}점 (id {jd.job_id}, {job.division_label})",
            "",
            f"**요약** {jd.summary}",
            "",
            "**담당업무**",
            *[f"- {x}" for x in jd.responsibilities],
            "",
            "**자격요건**",
            *[f"- {x}" for x in jd.requirements],
            "",
            "**우대사항**",
            *[f"- {x}" for x in jd.preferred],
            "",
            "**직무 조건**",
            *[f"- {x}" for x in (jd.conditions or ["-"])],
            "",
            "**적합 근거**",
            *[f"- {x}" for x in jd.fit_reasons],
            "",
            "**보완점**",
            *[f"- {x}" for x in (jd.gaps or ["-"])],
            "",
            f"**자소서 키워드** {', '.join(jd.keywords)}",
            "",
            "**자기소개서 문항**",
            *[f"- {q.number}. {q.question.replace(chr(10), ' ')} — `{q.limit_label}`" for q in job.questions],
            "",
        ]
    if analysis.notes:
        md += ["## 참고", *[f"- {n}" for n in analysis.notes], ""]
    p = out / "analysis.md"
    p.write_text("\n".join(md), encoding="utf-8")
    return p


def write_cover_letter_file(out: Path, posting: Posting, letter: CoverLetter, rank: int | None = None) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    prefix = f"{rank:02d}_" if rank is not None else ""
    p = out / f"cover_letter_{prefix}{safe_name(letter.job_field)}.md"
    md = [
        f"# 자기소개서 — {posting.company} / {letter.job_field}",
        "",
        f"- 공고: {posting.title} ({posting.url})",
        f"- 접수 마감: {_fmt_dt(posting.end_time)} ({dday(posting.end_time) or '-'})",
        "- ⟦ ⟧ 표시는 프로필에 없어 채우지 못한 수치/사례입니다. 제출 전 반드시 보완하세요.",
        "",
    ]
    if letter.notes:
        md += ["## 확인 필요 (답변에 사용된 ⚠ 사실)", *[f"- {n}" for n in letter.notes], ""]
    for a in letter.answers:
        q = a.question
        unit = "자" if q.count_mode == 1 else "byte"
        flag = "✅" if a.ok else "⚠️ 범위 벗어남"
        style = letter.style_issues.get(q.number) or []
        md += [
            f"## {q.number}. {q.question}",
            "",
            f"> 제한 {q.limit_label} · 작성 {a.count}{unit} (목표 {a.target_min}~{a.target_max}) {flag}"
            + (f" · 문체 이슈: {'; '.join(style)}" if style else ""),
            "",
            a.body,
            "",
        ]
    p.write_text("\n".join(md), encoding="utf-8")
    (out / f"cover_letter_{prefix}{safe_name(letter.job_field)}.json").write_text(
        letter.model_dump_json(indent=2), encoding="utf-8"
    )
    return p


def write_summary(out: Path, posting: Posting, analysis: AnalysisResult | None, letters: list[tuple[CoverLetter, Path]]) -> Path:
    md = [
        f"# {posting.company} {posting.title} — 자소서 에이전트 결과",
        "",
        f"- 접수 마감: {_fmt_dt(posting.end_time)} ({dday(posting.end_time) or '-'})",
        f"- 공고 정리: [posting.md](posting.md)",
    ]
    if analysis:
        md.append("- 직무 분석: [analysis.md](analysis.md)")
        md += ["", "## 추천 직무"]
        for i, c in enumerate(analysis.candidates, 1):
            md.append(f"{i}. {c.job_field} — {c.fit_score}점")
    if letters:
        md += ["", "## 자기소개서"]
        for letter, path in letters:
            ok = sum(a.ok for a in letter.answers)
            md.append(f"- [{letter.job_field}]({path.name}) — 문항 {len(letter.answers)}개, 글자 수 충족 {ok}/{len(letter.answers)}")
    p = out / "summary.md"
    p.write_text("\n".join(md) + "\n", encoding="utf-8")
    return p


def load_json_model(path: Path, model):
    return model.model_validate(json.loads(path.read_text(encoding="utf-8")))
