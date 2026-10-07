"""CLI

  python -m jasoseol_agent run     <URL|ec> --profile profile.md [--top 3] [--jobs 426830,426831] [--out out]
  python -m jasoseol_agent collect <URL|ec> [--out out] [--download-images]
  python -m jasoseol_agent analyze <URL|ec|posting.json> --profile profile.md [--top 3]
  python -m jasoseol_agent write   <URL|ec|posting.json> --profile profile.md [--jobs ids] [--analysis analysis.json]
  python -m jasoseol_agent count   <file> [--mode 1|2|3] [--no-space]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import anthropic

from . import jasoseol, pipeline
from .charcount import count_chars
from .llm import LLM, LLMError, describe_api_error
from .models import AnalysisResult, CoverLetter, JDAnalysis, Posting
from .references import load_references, reference_names
from .report import (
    default_out_dir,
    load_json_model,
    write_analysis,
    write_cover_letter_file,
    write_posting,
    write_summary,
)


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _load_posting(src: str, out_base: str, with_career_page: bool = True) -> tuple[Posting, Path]:
    p = Path(src)
    if p.suffix == ".json" and p.exists():
        posting = load_json_model(p, Posting)
        return posting, p.parent
    if p.is_dir() and (p / "posting.json").exists():
        return load_json_model(p / "posting.json", Posting), p
    posting = jasoseol.collect(src, with_career_page=with_career_page, log=log)
    out = default_out_dir(posting, out_base)
    write_posting(out, posting)
    return posting, out


def _load_profile(path: str) -> str:
    p = Path(path)
    if not p.exists():
        sys.exit(f"프로필 파일이 없습니다: {p}  (profile.example.md 를 복사해 작성하세요)")
    text = p.read_text(encoding="utf-8").strip()
    if len(text) < 200:
        log("[warn] 프로필이 매우 짧습니다. 경력/프로젝트/성과를 채울수록 자소서 품질이 올라갑니다.")
    return text


def _load_refs(a) -> str:
    if getattr(a, "no_references", False):
        return ""
    paths = [p for p in (a.references or "").split(",") if p.strip()] or None
    text = load_references(paths)
    names = reference_names(paths)
    if names:
        log(f"[refs] 참고 문서 {len(names)}개: {', '.join(names)}")
    return text


def _download_images(posting: Posting, out: Path) -> None:
    client = jasoseol.JasoseolClient()
    img_dir = out / "jd_images"
    img_dir.mkdir(parents=True, exist_ok=True)
    for i, url in enumerate(posting.jd_image_urls, 1):
        ext = url.split("?")[0].rsplit(".", 1)[-1].lower()
        ext = ext if ext in ("webp", "png", "jpg", "jpeg", "gif") else "img"
        dest = img_dir / f"jd_{i:02d}.{ext}"
        ok = client.download(url, dest)
        log(f"[collect] JD 이미지 {i}/{len(posting.jd_image_urls)} → {dest} {'OK' if ok else 'FAIL'}")


def cmd_collect(a) -> int:
    posting, out = _load_posting(a.source, a.out, with_career_page=not a.no_career_page)
    write_posting(out, posting)
    if a.download_images:
        _download_images(posting, out)
    print(out / "posting.md")
    return 0


def _make_llm(a) -> LLM:
    return LLM(model=a.model, effort=a.effort, use_fallbacks=not a.no_fallback)


def cmd_analyze(a) -> int:
    from .analyze import analyze

    posting, out = _load_posting(a.source, a.out)
    profile = _load_profile(a.profile)
    result = analyze(posting, profile, _make_llm(a), top_n=a.top, log=log)
    p = write_analysis(out, posting, result)
    write_summary(out, posting, result, [])
    print(p)
    return 0


def _select_jobs(posting: Posting, analysis: AnalysisResult | None, jobs_arg: str | None, top: int) -> list[JDAnalysis]:
    if jobs_arg:
        ids = [int(x) for x in jobs_arg.split(",") if x.strip()]
        picked = []
        for i in ids:
            job = posting.job(i)
            jd = next((c for c in (analysis.candidates if analysis else []) if c.job_id == i), None)
            if jd is None:
                jd = JDAnalysis(
                    job_id=job.id, job_field=job.field, summary="(분석 없음 — 직무명과 직군만 참고)",
                    responsibilities=job.duty_groups, requirements=[], preferred=[], conditions=[],
                    fit_score=0, fit_reasons=[], gaps=[], keywords=job.duty_groups,
                )
            picked.append(jd)
        return picked
    if analysis is None:
        raise SystemExit("--jobs 또는 분석 결과(analysis.json)가 필요합니다.")
    return analysis.candidates[:top]


def cmd_write(a) -> int:
    from .writer import write_cover_letter

    posting, out = _load_posting(a.source, a.out)
    profile = _load_profile(a.profile)
    analysis = None
    ap = Path(a.analysis) if a.analysis else out / "analysis.json"
    if ap.exists():
        analysis = load_json_model(ap, AnalysisResult)
    if analysis is None:
        analysis = AnalysisResult(
            company_summary=f"{posting.company} {posting.title}",
            conditions={"apply_period": "", "language": [], "education": [], "process": [], "other": []},
            candidates=[], notes=[],
        )
    llm = _make_llm(a)
    refs = _load_refs(a)
    letters = []
    for rank, jd in enumerate(_select_jobs(posting, analysis, a.jobs, a.top), 1):
        job = posting.job(jd.job_id)
        letter = write_cover_letter(
            posting, job, jd, analysis, profile, llm, references=refs,
            fill_ratio=a.fill, unlimited_default=a.unlimited_chars, max_rounds=a.rounds,
            check_style=not a.no_style_check, log=log,
        )
        path = write_cover_letter_file(out, posting, letter, rank)
        letters.append((letter, path))
        log(f"[write] → {path}")
    write_summary(out, posting, analysis if analysis.candidates else None, letters)
    _print_cost(llm)
    print(out / "summary.md")
    return 0


def cmd_run(a) -> int:
    from .analyze import analyze
    from .writer import write_cover_letter

    posting, out = _load_posting(a.source, a.out, with_career_page=not a.no_career_page)
    write_posting(out, posting)
    profile = _load_profile(a.profile)
    llm = _make_llm(a)
    analysis = analyze(posting, profile, llm, top_n=max(a.top, 1), log=log)
    write_analysis(out, posting, analysis)
    refs = _load_refs(a)
    letters = []
    for rank, jd in enumerate(_select_jobs(posting, analysis, a.jobs, a.top), 1):
        job = posting.job(jd.job_id)
        if not job.questions:
            log(f"[write] {job.field}: 문항 없음 — 건너뜀")
            continue
        letter = write_cover_letter(
            posting, job, jd, analysis, profile, llm, references=refs,
            fill_ratio=a.fill, unlimited_default=a.unlimited_chars, max_rounds=a.rounds,
            check_style=not a.no_style_check, log=log,
        )
        path = write_cover_letter_file(out, posting, letter, rank)
        letters.append((letter, path))
    write_summary(out, posting, analysis, letters)
    _print_cost(llm)
    print(out / "summary.md")
    return 0


def cmd_count(a) -> int:
    text = Path(a.file).read_text(encoding="utf-8") if a.file != "-" else sys.stdin.read()
    print(count_chars(text.replace("\r\n", "\n").strip(), a.mode, not a.no_space))
    return 0


def _print_cost(llm: LLM) -> None:
    log(f"[llm] 누적 토큰 입력 {llm.total_in:,} / 출력 {llm.total_out:,}")


# ---------------------------------------------------------------------------
# 단계형 파이프라인 (runs/<name>/)
# ---------------------------------------------------------------------------


def _has_api_key() -> bool:
    import os

    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _optional_llm(a):
    """채점·분석용 LLM. --no-llm 이거나 키가 없으면 None (규칙만 적용, Claude Code 스킬이 판단 담당)."""
    if getattr(a, "no_llm", False):
        return None
    if not _has_api_key():
        log("[llm] ANTHROPIC_API_KEY 없음 → 에이전트 채점/분석 생략 (규칙 필터만). Claude Code 스킬이 이어서 판단합니다.")
        return None
    return _make_llm(a)


def _rd(a) -> Path:
    return pipeline.run_dir(a.run, Path(a.runs_dir))


def cmd_init(a) -> int:
    ids = [int(x) for x in a.duty_groups.split(",") if x.strip()]
    cfg = pipeline.init_run(
        a.run, a.start, a.end, ids, jasoseol.JasoseolClient(), mode=a.mode,
        divisions=[int(x) for x in a.divisions.split(",") if x.strip()] if a.divisions else None,
        business_sizes=[x for x in a.business_sizes.split(",") if x.strip()] if a.business_sizes else None,
        exclude_keywords=[x for x in a.exclude.split(",") if x.strip()] if a.exclude is not None else None,
    )
    rd = _rd(a)
    names = pipeline.duty_group_names(rd)
    log(f"[init] {rd}  직군 {len(cfg.duty_groups_expanded)}개: {', '.join(names.get(i, str(i)) for i in cfg.duty_groups_expanded[:12])}{' …' if len(cfg.duty_groups_expanded) > 12 else ''}")
    print(rd / "00_config.json")
    return 0


def cmd_crawl(a) -> int:
    pipeline.stage_crawl(_rd(a), jasoseol.JasoseolClient(), log=log)
    print(_rd(a) / "10_candidates.md")
    return 0


def cmd_companies(a) -> int:
    llm = _optional_llm(a)
    pipeline.stage_companies(_rd(a), _load_profile(a.profile), llm=llm, log=log)
    if llm:
        _print_cost(llm)
    print(_rd(a) / "20_companies.md")
    return 0


def cmd_jobs(a) -> int:
    llm = _optional_llm(a)
    pipeline.stage_jobs(_rd(a), _load_profile(a.profile), jasoseol.JasoseolClient(), llm=llm, log=log)
    if llm:
        _print_cost(llm)
    print(_rd(a) / "30_jobs.md")
    return 0


def cmd_details(a) -> int:
    llm = _optional_llm(a)
    pipeline.stage_details(_rd(a), _load_profile(a.profile), jasoseol.JasoseolClient(), llm=llm, career_pages=a.career_pages, log=log)
    if llm:
        _print_cost(llm)
    print(_rd(a) / "40_details" / "README.md")
    return 0


def cmd_letters(a) -> int:
    if not _has_api_key():
        sys.exit("[error] 5단계 자소서 작성은 LLM 이 필요합니다. ANTHROPIC_API_KEY 를 설정하거나 Claude Code 스킬(수동 경로)로 작성하세요.")
    llm = _make_llm(a)
    pipeline.stage_letters(
        _rd(a), _load_profile(a.profile), llm, references=_load_refs(a),
        fill_ratio=a.fill, unlimited_default=a.unlimited_chars, max_rounds=a.rounds, check_style=not a.no_style_check, log=log,
    )
    _print_cost(llm)
    print(_rd(a) / "50_letters" / "README.md")
    return 0


def cmd_select(a) -> int:
    ids = [int(x) for x in a.ids.split(",") if x.strip()]
    n = pipeline.set_selection(_rd(a), a.stage, ids, selected=(a.cmd == "select"), reason=a.reason or "")
    log(f"[{a.cmd}] {a.stage} {n}건 반영")
    print(_rd(a) / ("20_companies.md" if a.stage == "companies" else "30_jobs.md"))
    return 0


def cmd_status(a) -> int:
    print(pipeline.status(_rd(a)))
    return 0


def cmd_duty_groups(a) -> int:
    groups = jasoseol.JasoseolClient()._get("/api/v1/duty-groups")
    names = {g["id"]: g["name"] for g in groups}
    q = (a.query or "").lower()
    for g in groups:
        if q and q not in g["name"].lower():
            continue
        parent = names.get(g.get("group_id"), "")
        print(f"{g['id']:>4}  {g['category']:<6} {g['name']}" + (f"  ← {parent}" if parent else ""))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jasoseol_agent", description="자소설닷컴 공고 → 직무 분석 → 자기소개서 작성 에이전트")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, llm=True, profile=True):
        sp.add_argument("source", help="자소설닷컴 공고 URL / ec 번호 / 기존 posting.json")
        sp.add_argument("--out", default="out", help="산출물 루트 (기본 out/)")
        if profile:
            sp.add_argument("--profile", default="profile.md", help="지원자 프로필 markdown")
        if llm:
            sp.add_argument("--model", default="claude-opus-5")
            sp.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
            sp.add_argument("--no-fallback", action="store_true", help="서버측 refusal fallback 비활성")

    sp = sub.add_parser("collect", help="공고/직무/문항/조건 수집만")
    common(sp, llm=False, profile=False)
    sp.add_argument("--download-images", action="store_true", help="JD 이미지를 out/jd_images/ 에 저장")
    sp.add_argument("--no-career-page", action="store_true")
    sp.set_defaults(fn=cmd_collect)

    sp = sub.add_parser("analyze", help="직무 적합도 분석 (LLM)")
    common(sp)
    sp.add_argument("--top", type=int, default=3)
    sp.set_defaults(fn=cmd_analyze)

    def write_opts(sp):
        sp.add_argument("--top", type=int, default=3, help="분석 상위 N개 직무 작성")
        sp.add_argument("--jobs", help="직무 id 콤마 구분 (지정 시 --top 무시)")
        sp.add_argument("--fill", type=float, default=0.95, help="글자 수 하한 비율 (기본 0.95)")
        sp.add_argument("--unlimited-chars", type=int, default=1000, help="제한 없음 문항 목표 글자 수")
        sp.add_argument("--rounds", type=int, default=3, help="분량·문체 재작성 최대 횟수")
        sp.add_argument("--references", help="참고 문서(이전 자소서·경험기술서) 파일/디렉터리, 콤마 구분. 기본 references/")
        sp.add_argument("--no-references", action="store_true", help="참고 문서 미사용")
        sp.add_argument("--no-style-check", action="store_true", help="문체 규칙 자동 검사 비활성")

    sp = sub.add_parser("write", help="자기소개서 작성 (LLM)")
    common(sp)
    sp.add_argument("--analysis", help="analysis.json 경로 (기본 out/<ec>/analysis.json)")
    write_opts(sp)
    sp.set_defaults(fn=cmd_write)

    sp = sub.add_parser("run", help="수집 → 분석 → 작성 전체")
    common(sp)
    sp.add_argument("--no-career-page", action="store_true")
    write_opts(sp)
    sp.set_defaults(fn=cmd_run)

    # ---- 단계형 파이프라인 ----
    def run_opts(sp, llm=True, profile=True):
        sp.add_argument("run", help="실행 이름 (runs/<run>/)")
        sp.add_argument("--runs-dir", default="runs")
        if profile:
            sp.add_argument("--profile", default="profile.md")
        if llm:
            sp.add_argument("--model", default="claude-opus-5")
            sp.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
            sp.add_argument("--no-fallback", action="store_true")
            sp.add_argument("--no-llm", action="store_true", help="에이전트 채점/분석 생략 (규칙만)")

    sp = sub.add_parser("init", help="[0] 실행 생성: 기간·관심 직군·채용구분 설정")
    run_opts(sp, llm=False, profile=False)
    sp.add_argument("--start", required=True, help="YYYY-MM-DD")
    sp.add_argument("--end", required=True, help="YYYY-MM-DD")
    sp.add_argument("--duty-groups", required=True, help="직군 id 콤마 구분 (중분류면 하위 포함). `duty-groups` 명령으로 조회")
    sp.add_argument("--mode", default="open", choices=["open", "opened"], help="open=기간 중 접수 중, opened=기간에 시작")
    sp.add_argument("--divisions", default="1,5,6", help="채용구분 코드 (1 신입,2 경력,3 인턴,4 계약직,5 신입/경력,6 신입/인턴,7 교육)")
    sp.add_argument("--business-sizes", help="big_business,middle_market,public … (기본 전체)")
    sp.add_argument("--exclude", help="공고명 제외 키워드 콤마 구분 (기본 박람회,설명회)")
    sp.set_defaults(fn=cmd_init)

    sp = sub.add_parser("crawl", help="[1] 후보 크롤링 (캘린더 API)")
    run_opts(sp, llm=False, profile=False)
    sp.set_defaults(fn=cmd_crawl)

    sp = sub.add_parser("companies", help="[2] 기업 필터링 → 20_companies.md 검토")
    run_opts(sp)
    sp.set_defaults(fn=cmd_companies)

    sp = sub.add_parser("jobs", help="[3] 직무 필터링 (선택 기업의 직무·문항) → 30_jobs.md 검토")
    run_opts(sp)
    sp.set_defaults(fn=cmd_jobs)

    sp = sub.add_parser("details", help="[4] 상세 수집 (JD 이미지·기업 홈페이지) + JD 분석 → brief.md 지침 작성")
    run_opts(sp)
    sp.add_argument("--career-pages", type=int, default=6, help="기업 채용 사이트 하위 페이지 최대 수")
    sp.set_defaults(fn=cmd_details)

    sp = sub.add_parser("letters", help="[5] 자기소개서 작성 (선택 직무 전부)")
    run_opts(sp)
    write_opts(sp)
    sp.set_defaults(fn=cmd_letters)

    for name in ("select", "deselect"):
        sp = sub.add_parser(name, help=f"검토 항목 {'선택' if name == 'select' else '해제'} (md 직접 편집 대신)")
        run_opts(sp, llm=False, profile=False)
        sp.add_argument("stage", choices=["companies", "jobs"])
        sp.add_argument("ids", help="ec 또는 job_id 콤마 구분")
        sp.add_argument("--reason", help="메모에 덧붙일 이유")
        sp.set_defaults(fn=cmd_select)

    sp = sub.add_parser("status", help="실행 진행 상태")
    run_opts(sp, llm=False, profile=False)
    sp.set_defaults(fn=cmd_status)

    sp = sub.add_parser("duty-groups", help="직군 id 조회 (검색어 선택)")
    sp.add_argument("query", nargs="?")
    sp.set_defaults(fn=cmd_duty_groups)

    sp = sub.add_parser("count", help="자소설닷컴 규칙으로 글자 수 계산")
    sp.add_argument("file", help="텍스트 파일 경로 또는 - (stdin)")
    sp.add_argument("--mode", type=int, default=1, choices=[1, 2, 3], help="1=자 2=byte(한글2) 3=byte(한글3)")
    sp.add_argument("--no-space", action="store_true", help="공백 제외 규칙")
    sp.set_defaults(fn=cmd_count)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except (anthropic.APIError, anthropic.APIConnectionError) as e:
        sys.exit(f"[error] {describe_api_error(e)}")
    except LLMError as e:
        sys.exit(f"[error] {e}")
