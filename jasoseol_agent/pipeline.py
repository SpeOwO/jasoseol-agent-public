"""단계형 파이프라인 — 각 단계는 에이전트가 1차 처리하고 사람이 검토 파일을 고친 뒤 다음 단계로 넘어간다.

runs/<name>/
  00_config.json            기간·직군·채용구분 등 설정
  10_candidates.json/.md    [1단계] 기간 내 공고 전체 (캘린더 API)
  20_companies.json/.md     [2단계] 기업 필터링 — 규칙 + 에이전트 점수, 사람이 체크박스/메모 수정
  30_jobs.json/.md          [3단계] 직무 필터링 — 선택 기업의 직무·문항, 규칙 + 에이전트 점수, 사람이 수정
  40_details/<ec>_<회사>/   [4단계] 상세 수집 — posting.md, jd_images/, career_site.md, analysis.md, brief.md(사람 지침)
  50_letters/<ec>_<회사>/   [5단계] 자기소개서 (직무별 파일)
  cache/<ec>.json           상세 API 원본 캐시

검토 파일(.md)의 체크박스 `- [x] <id> | ...` 와 `메모: ...` 가 사람 입력이다. 다음 단계가 시작할 때
md 의 체크 상태와 메모를 json 에 반영한 뒤 진행한다.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Callable, Optional

from . import jasoseol
from .models import (
    AnalysisResult,
    Candidate,
    CandJob,
    CompanyRow,
    JDAnalysis,
    Job,
    JobRow,
    Posting,
    PostingConditions,
    RunConfig,
    division_label,
)
from .prompts import _fmt_dt, dday
from .report import safe_name, write_analysis, write_cover_letter_file, write_posting

RUNS_DIR = Path("runs")
Log = Callable[[str], None]


# ---------------------------------------------------------------------------
# 워크스페이스
# ---------------------------------------------------------------------------


def run_dir(name: str, base: Path = RUNS_DIR) -> Path:
    return base / safe_name(name, 60)


def load_config(rd: Path) -> RunConfig:
    p = rd / "00_config.json"
    if not p.exists():
        raise SystemExit(f"실행 설정이 없습니다: {p}  (먼저 `init` 을 실행하세요)")
    return RunConfig.model_validate_json(p.read_text(encoding="utf-8"))


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(obj, list):
        path.write_text(json.dumps([o.model_dump() for o in obj], ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        path.write_text(obj.model_dump_json(indent=2), encoding="utf-8")


def load_list(path: Path, model) -> list:
    return [model.model_validate(x) for x in json.loads(path.read_text(encoding="utf-8"))]


def expand_duty_groups(ids: list[int], duty_groups: list[dict]) -> list[int]:
    """중분류 id 가 들어오면 그 하위 소분류까지 포함. 대분류면 중·소 모두."""
    by_parent: dict[int, list[int]] = {}
    for g in duty_groups:
        by_parent.setdefault(g.get("group_id"), []).append(g["id"])
    out: set[int] = set()
    stack = list(ids)
    while stack:
        i = stack.pop()
        if i in out:
            continue
        out.add(i)
        stack.extend(by_parent.get(i, []))
    return sorted(out)


def init_run(
    name: str,
    start: str,
    end: str,
    duty_groups: list[int],
    client: jasoseol.JasoseolClient,
    mode: str = "open",
    divisions: Optional[list[int]] = None,
    business_sizes: Optional[list[str]] = None,
    exclude_keywords: Optional[list[str]] = None,
    base: Path = RUNS_DIR,
) -> RunConfig:
    for s in (start, end):
        dt.date.fromisoformat(s)
    raw_groups = client._get("/api/v1/duty-groups")
    cfg = RunConfig(
        name=name,
        start=start,
        end=end,
        mode=mode,
        duty_groups=duty_groups,
        duty_groups_expanded=expand_duty_groups(duty_groups, raw_groups),
        divisions=divisions or [1, 5, 6],
        business_sizes=business_sizes or [],
        exclude_keywords=exclude_keywords if exclude_keywords is not None else ["박람회", "설명회"],
        created_at=dt.datetime.now().isoformat(timespec="seconds"),
    )
    rd = run_dir(name, base)
    rd.mkdir(parents=True, exist_ok=True)
    save_json(rd / "00_config.json", cfg)
    (rd / "duty_groups.json").write_text(json.dumps(raw_groups, ensure_ascii=False), encoding="utf-8")
    return cfg


def duty_group_names(rd: Path) -> dict[int, str]:
    p = rd / "duty_groups.json"
    if not p.exists():
        return {}
    return {g["id"]: g["name"] for g in json.loads(p.read_text(encoding="utf-8"))}


# ---------------------------------------------------------------------------
# 검토 파일(체크리스트) 렌더링 / 파싱
# ---------------------------------------------------------------------------

_ROW_RE = re.compile(r"^- \[( |x|X)\]\s*(\d+)\s*\|")
_NOTE_RE = re.compile(r"메모:\s*(.*)$")


def parse_checklist(md: str) -> dict[int, tuple[bool, str]]:
    """`- [x] 105780 | ... | 메모: 의견` → {105780: (True, '의견')}"""
    out: dict[int, tuple[bool, str]] = {}
    for line in md.splitlines():
        m = _ROW_RE.match(line.strip())
        if not m:
            continue
        note_m = _NOTE_RE.search(line)
        out[int(m.group(2))] = (m.group(1).lower() == "x", (note_m.group(1).strip() if note_m else ""))
    return out


def apply_checklist(rows: list, md_path: Path, key: str) -> int:
    """md 의 체크·메모를 rows 에 반영. 반영된 행 수 반환."""
    if not md_path.exists():
        return 0
    states = parse_checklist(md_path.read_text(encoding="utf-8"))
    n = 0
    for r in rows:
        st = states.get(getattr(r, key))
        if st is not None:
            r.selected, r.human_note = st[0], st[1]
            n += 1
    return n


def _box(sel: bool) -> str:
    return "- [x]" if sel else "- [ ]"


def render_companies_md(cfg: RunConfig, rows: list[CompanyRow]) -> str:
    sel = sum(r.selected for r in rows)
    lines = [
        f"# 2단계. 기업 필터링 — 검토 ({cfg.name})",
        "",
        f"기간 {cfg.start} ~ {cfg.end} · 후보 {len(rows)}개 · 규칙 통과 {sum(r.rule_pass for r in rows)}개 · 현재 선택 {sel}개",
        "",
        "체크 `[x]` 된 기업만 3단계(직무 필터링)로 넘어갑니다. 체크를 바꾸거나 줄 끝 `메모:` 뒤에 의견을 적고 저장한 뒤 `jobs` 를 실행하세요.",
        "형식: `- [x] <ec> | 회사 | 공고 | 마감 | 규모 | 매칭직무 | 에이전트 점수·이유 | 규칙 | 메모:`",
        "",
        "## 규칙 통과",
        "",
    ]
    def row(r: CompanyRow) -> str:
        score = f"{r.agent_score}점 {r.agent_reason}" if r.agent_score is not None else "채점 없음"
        rule = "OK" if r.rule_pass else "; ".join(r.rule_notes)
        return (
            f"{_box(r.selected)} {r.ec} | {r.company} | {r.title[:40]} | 마감 {_fmt_dt(r.end_time)} {dday(r.end_time)} "
            f"| {r.business_size or '-'} | 매칭 {r.matched_jobs}개 | {score} | {rule} | 메모: {r.human_note}"
        )
    passed = sorted([r for r in rows if r.rule_pass], key=lambda r: -(r.agent_score if r.agent_score is not None else -1))
    failed = [r for r in rows if not r.rule_pass]
    lines += [row(r) for r in passed] or ["(없음)"]
    lines += ["", "## 규칙 탈락 (필요하면 체크해서 살릴 수 있음)", ""]
    lines += [row(r) for r in failed] or ["(없음)"]
    return "\n".join(lines) + "\n"


def render_jobs_md(cfg: RunConfig, rows: list[JobRow]) -> str:
    sel = sum(r.selected for r in rows)
    lines = [
        f"# 3단계. 직무 필터링 — 검토 ({cfg.name})",
        "",
        f"직무 {len(rows)}개 · 규칙 통과 {sum(r.rule_pass for r in rows)}개 · 현재 선택 {sel}개",
        "",
        "체크 `[x]` 된 직무만 4단계(상세 수집·JD 분석)와 5단계(자소서)로 갑니다. 한 공고에는 보통 1~2개만 지원할 수 있습니다.",
        "형식: `- [x] <job_id> | 회사 | 직무 | 구분 | 직군 | 문항 요약 | 에이전트 점수·이유 | 규칙 | 메모:`",
        "",
    ]
    by_ec: dict[int, list[JobRow]] = {}
    for r in rows:
        by_ec.setdefault(r.ec, []).append(r)
    for ec, group in by_ec.items():
        g0 = group[0]
        lines += [f"## {g0.company} (ec {ec})", ""]
        group.sort(key=lambda r: (-r.rule_pass, -(r.agent_score if r.agent_score is not None else -1)))
        for r in group:
            score = f"{r.agent_score}점 {r.agent_reason}" if r.agent_score is not None else "채점 없음"
            rule = "OK" if r.rule_pass else "; ".join(r.rule_notes)
            qs = " / ".join(f"{q.number}.{q.question.splitlines()[0][:25]}({q.total_count or '무제한'})" for q in r.questions[:4]) or "문항 미등록"
            lines.append(
                f"{_box(r.selected)} {r.job_id} | {r.company} | {r.field} | {division_label(r.division)} "
                f"| {', '.join(r.duty_groups[:4]) or '-'} | {qs} | {score} | {rule} | 메모: {r.human_note}"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 1단계. 후보 크롤링
# ---------------------------------------------------------------------------


def _in_range(cfg: RunConfig, c: Candidate) -> bool:
    s = dt.date.fromisoformat(cfg.start)
    e = dt.date.fromisoformat(cfg.end)
    try:
        st = dt.datetime.fromisoformat(c.start_time).date() if c.start_time else None
        en = dt.datetime.fromisoformat(c.end_time).date() if c.end_time else None
    except Exception:
        return True
    if cfg.mode == "opened":
        return st is not None and s <= st <= e
    # open: 기간과 접수 기간이 겹침 (수시·마감 없음은 시작일 기준)
    if en is None:
        return st is None or st <= e
    return (st is None or st <= e) and en >= s


def stage_crawl(rd: Path, client: jasoseol.JasoseolClient, log: Log = print) -> list[Candidate]:
    cfg = load_config(rd)
    s = dt.date.fromisoformat(cfg.start)
    e = dt.date.fromisoformat(cfg.end)
    # 캘린더는 시작일/마감일이 범위 안에 있는 공고만 주므로 앞뒤로 넉넉히 조회한 뒤 로컬에서 정확히 필터
    q_start = (s - dt.timedelta(days=75)).isoformat() if cfg.mode == "open" else cfg.start
    q_end = (e + dt.timedelta(days=75)).isoformat() if cfg.mode == "open" else cfg.end
    log(f"[crawl] 캘린더 조회 {q_start} ~ {q_end} (mode={cfg.mode})")
    raw = client.fetch_calendar(q_start, q_end)
    seen: set[int] = set()
    cands: list[Candidate] = []
    for x in raw:
        if x["id"] in seen:
            continue
        seen.add(x["id"])
        cg = x.get("company_group") or {}
        c = Candidate(
            ec=x["id"],
            company=x.get("name") or cg.get("name") or "",
            title=x.get("title") or "",
            start_time=x.get("start_time"),
            end_time=x.get("end_time"),
            recruit_type=x.get("recruit_type") or 0,
            business_size=x.get("business_size") or cg.get("business_size"),
            business_type=x.get("business_type"),
            jobs=[
                CandJob(
                    id=int(j["id"]),
                    division=jasoseol.parse_division(j.get("division")),
                    duty_group_ids=[g["group_id"] for g in (j.get("duty_groups") or []) if "group_id" in g],
                )
                for j in (x.get("employments") or [])
            ],
        )
        if _in_range(cfg, c):
            cands.append(c)
    cands.sort(key=lambda c: (c.end_time or "9999"))
    save_json(rd / "10_candidates.json", cands)
    names = duty_group_names(rd)
    md = [
        f"# 1단계. 후보 크롤링 ({cfg.name})",
        "",
        f"기간 {cfg.start} ~ {cfg.end} ({'접수 중' if cfg.mode == 'open' else '기간 내 시작'}) · 공고 {len(cands)}개 · 직무 {sum(len(c.jobs) for c in cands)}개 · 수집 {dt.datetime.now():%Y-%m-%d %H:%M}",
        "",
        "이 단계는 검토용 목록입니다(선택은 2단계에서). 관심 직군 매칭 여부와 함께 보여 줍니다.",
        "",
        "| ec | 회사 | 공고 | 접수 | 마감 | 규모 | 직무 | 관심 직군 매칭 직무 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    tgt = set(cfg.duty_groups_expanded)
    for c in cands:
        matched = [j for j in c.jobs if set(j.duty_group_ids) & tgt and (not cfg.divisions or set(j.division) & set(cfg.divisions))]
        md.append(
            f"| {c.ec} | {c.company} | {c.title[:40]} | {_fmt_dt(c.start_time)[:10]} | {_fmt_dt(c.end_time)} {dday(c.end_time)} "
            f"| {c.business_size or '-'} | {len(c.jobs)} | {len(matched)} |"
        )
    (rd / "10_candidates.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    log(f"[crawl] 공고 {len(cands)}개 저장 → {rd / '10_candidates.md'}")
    return cands


# ---------------------------------------------------------------------------
# 2단계. 기업 필터링
# ---------------------------------------------------------------------------


def stage_companies(rd: Path, profile: str, llm=None, log: Log = print) -> list[CompanyRow]:
    cfg = load_config(rd)
    p = rd / "10_candidates.json"
    if not p.exists():
        raise SystemExit("1단계 결과가 없습니다. 먼저 `crawl` 을 실행하세요.")
    cands = load_list(p, Candidate)
    names = duty_group_names(rd)
    tgt = set(cfg.duty_groups_expanded)
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    rows: list[CompanyRow] = []
    for c in cands:
        notes: list[str] = []
        matched = [j for j in c.jobs if set(j.duty_group_ids) & tgt and (not cfg.divisions or set(j.division) & set(cfg.divisions))]
        if not matched:
            notes.append("관심 직군·채용구분 매칭 직무 없음")
        if cfg.business_sizes and (c.business_size or "") not in cfg.business_sizes:
            notes.append(f"기업 규모 제외({c.business_size or '-'})")
        if any(k in c.title or k in c.company for k in cfg.exclude_keywords):
            notes.append("제외 키워드")
        try:
            if c.end_time and dt.datetime.fromisoformat(c.end_time) < now:
                notes.append("마감 지남")
        except Exception:
            pass
        dgs = sorted({names.get(g, str(g)) for j in matched for g in j.duty_group_ids if g in tgt})
        rows.append(
            CompanyRow(
                ec=c.ec, company=c.company, title=c.title, end_time=c.end_time, business_size=c.business_size,
                matched_jobs=len(matched), matched_duty_groups=dgs, rule_pass=not notes, rule_notes=notes,
            )
        )
    passed = [r for r in rows if r.rule_pass]
    log(f"[companies] 후보 {len(rows)}개 → 규칙 통과 {len(passed)}개")
    if llm is not None and passed:
        from .screen import screen_companies

        screen_companies(passed, profile, llm, log)
        for r in passed:
            r.selected = (r.agent_score or 0) >= cfg.score_threshold
    else:
        for r in passed:
            r.selected = True
        if passed:
            log("[companies] 에이전트 채점 없음(API 키 미설정) → 규칙 통과 전부 선택. 검토 파일에서 조정하세요.")
    # 이전 검토 결과(사람 수정)가 있으면 보존
    prev = rd / "20_companies.md"
    if prev.exists():
        kept = apply_checklist(rows, prev, "ec")
        log(f"[companies] 기존 검토 파일의 체크·메모 {kept}건 유지")
    save_json(rd / "20_companies.json", rows)
    (rd / "20_companies.md").write_text(render_companies_md(cfg, rows), encoding="utf-8")
    log(f"[companies] 선택 {sum(r.selected for r in rows)}개 → 검토: {rd / '20_companies.md'}")
    return rows


# ---------------------------------------------------------------------------
# 3단계. 직무 필터링
# ---------------------------------------------------------------------------


def _cached_posting(rd: Path, ec: int, client: jasoseol.JasoseolClient, names: dict[int, str], log: Log) -> Posting:
    cache = rd / "cache" / f"{ec}.json"
    if cache.exists():
        return Posting.model_validate_json(cache.read_text(encoding="utf-8"))
    raw = client.fetch_posting_raw(ec)
    posting = jasoseol.build_posting(raw, f"{jasoseol.BASE}/recruit?ec={ec}", names)
    for job in posting.jobs:
        job.questions = client.fetch_questions(job.id)
    if posting.company_group_id:
        posting.question_analysis = client.fetch_question_analysis(posting.company_group_id)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(posting.model_dump_json(indent=2), encoding="utf-8")
    log(f"[jobs]   {posting.company}: 직무 {len(posting.jobs)}개, 문항 수집 완료")
    return posting


def stage_jobs(rd: Path, profile: str, client: jasoseol.JasoseolClient, llm=None, log: Log = print) -> list[JobRow]:
    cfg = load_config(rd)
    p = rd / "20_companies.json"
    if not p.exists():
        raise SystemExit("2단계 결과가 없습니다. 먼저 `companies` 를 실행하세요.")
    companies = load_list(p, CompanyRow)
    applied = apply_checklist(companies, rd / "20_companies.md", "ec")
    save_json(p, companies)
    selected = [c for c in companies if c.selected]
    log(f"[jobs] 검토 파일 반영 {applied}건 → 선택 기업 {len(selected)}개")
    if not selected:
        raise SystemExit("선택된 기업이 없습니다. 20_companies.md 에서 체크하세요.")
    names = duty_group_names(rd)
    tgt = set(cfg.duty_groups_expanded)
    rows: list[JobRow] = []
    for c in selected:
        posting = _cached_posting(rd, c.ec, client, names, log)
        for job in posting.jobs:
            notes: list[str] = []
            if tgt and not (set(job.duty_group_ids) & tgt):
                notes.append("관심 직군 아님")
            if cfg.divisions and job.division and not (set(job.division) & set(cfg.divisions)):
                notes.append(f"채용구분 {division_label(job.division)}")
            if not job.questions:
                notes.append("자소서 문항 미등록")
            rows.append(
                JobRow(
                    ec=c.ec, company=c.company, job_id=job.id, field=job.field, division=job.division,
                    duty_groups=[names.get(g, str(g)) for g in job.duty_group_ids if g in tgt] or job.duty_groups[:6],
                    questions=job.questions, rule_pass=not notes, rule_notes=notes, human_note="",
                )
            )
    passed = [r for r in rows if r.rule_pass]
    log(f"[jobs] 직무 {len(rows)}개 → 규칙 통과 {len(passed)}개")
    if llm is not None and passed:
        from .screen import screen_jobs

        screen_jobs(passed, profile, llm, log)
        for r in passed:
            r.selected = (r.agent_score or 0) >= cfg.score_threshold
    else:
        for r in passed:
            r.selected = True
        if passed:
            log("[jobs] 에이전트 채점 없음(API 키 미설정) → 규칙 통과 전부 선택. 검토 파일에서 조정하세요.")
    prev = rd / "30_jobs.md"
    if prev.exists():
        kept = apply_checklist(rows, prev, "job_id")
        log(f"[jobs] 기존 검토 파일의 체크·메모 {kept}건 유지")
    save_json(rd / "30_jobs.json", rows)
    (rd / "30_jobs.md").write_text(render_jobs_md(cfg, rows), encoding="utf-8")
    log(f"[jobs] 선택 {sum(r.selected for r in rows)}개 → 검토: {rd / '30_jobs.md'}")
    return rows


# ---------------------------------------------------------------------------
# 4단계. 상세 정보 수집 + JD 분석
# ---------------------------------------------------------------------------

BRIEF_TEMPLATE = """# 작성 지침 (사람이 수정) — {company} / {fields}

이 파일 내용은 5단계 자소서 작성 프롬프트에 "사람 검토 지침"으로 최우선 반영됩니다. 비워 두면 무시됩니다.

## 강조할 경험·각도
-

## 피할 것 (이미 쓴 표현, 억지 연결 등)
-

## 회사·직무에 대해 알게 된 것 (JD·홈페이지에서 직접 확인한 사실)
-

## 문항별 메모
- 문항 1:
"""


def _selected_jobs_by_ec(rd: Path) -> dict[int, list[JobRow]]:
    p = rd / "30_jobs.json"
    if not p.exists():
        raise SystemExit("3단계 결과가 없습니다. 먼저 `jobs` 를 실행하세요.")
    rows = load_list(p, JobRow)
    apply_checklist(rows, rd / "30_jobs.md", "job_id")
    save_json(p, rows)
    out: dict[int, list[JobRow]] = {}
    for r in rows:
        if r.selected:
            out.setdefault(r.ec, []).append(r)
    return out


def detail_dir(rd: Path, posting: Posting) -> Path:
    return rd / "40_details" / f"{posting.ec}_{safe_name(posting.company)}"


def stage_details(
    rd: Path, profile: str, client: jasoseol.JasoseolClient, llm=None, career_pages: int = 6, log: Log = print
) -> list[Path]:
    by_ec = _selected_jobs_by_ec(rd)
    if not by_ec:
        raise SystemExit("선택된 직무가 없습니다. 30_jobs.md 에서 체크하세요.")
    names = duty_group_names(rd)
    outs: list[Path] = []
    for ec, jobs in by_ec.items():
        posting = _cached_posting(rd, ec, client, names, log)
        out = detail_dir(rd, posting)
        out.mkdir(parents=True, exist_ok=True)
        job_ids = [j.job_id for j in jobs]
        log(f"[details] {posting.company}: 직무 {len(job_ids)}개 상세 수집")
        # JD 이미지
        img_dir = out / "jd_images"
        img_dir.mkdir(exist_ok=True)
        for i, url in enumerate(posting.jd_image_urls, 1):
            ext = url.split("?")[0].rsplit(".", 1)[-1].lower()
            dest = img_dir / f"jd_{i:02d}.{ext if ext in ('webp', 'png', 'jpg', 'jpeg', 'gif') else 'img'}"
            if not dest.exists():
                client.download(url, dest)
        # 기업 채용 홈페이지 (하위 페이지 포함)
        site_md = out / "career_site.md"
        if posting.employment_page_url and not site_md.exists():
            text = client.fetch_career_site(posting.employment_page_url, max_pages=career_pages)
            site_md.write_text(
                f"# 기업 채용 페이지 수집 — {posting.company}\n\n원본: {posting.employment_page_url}\n\n"
                + (text or "(본문을 가져오지 못했습니다 — JS 렌더링 사이트일 수 있으니 브라우저로 직접 확인하세요)"),
                encoding="utf-8",
            )
            posting.career_page_text = text
            log(f"[details]   채용 페이지 텍스트 {len(text)}자")
        elif site_md.exists():
            posting.career_page_text = site_md.read_text(encoding="utf-8")
        # 선택 직무만 남긴 posting.md
        view = posting.model_copy()
        view.jobs = [j for j in posting.jobs if j.id in job_ids]
        write_posting(out, view)
        # JD 분석
        if llm is not None:
            from .analyze import analyze

            result = analyze(posting, profile, llm, only_job_ids=job_ids, log=log)
            write_analysis(out, posting, result)
        elif not (out / "analysis.md").exists():
            (out / "analysis.md").write_text(
                f"# 직무 분석 — {posting.company} {posting.title}\n\n(API 키 미설정: Claude Code 스킬이 JD 이미지와 career_site.md 를 읽고 이 파일을 채웁니다. "
                f"형식은 report.write_analysis 와 동일, 대상 직무 id: {job_ids})\n",
                encoding="utf-8",
            )
        # 사람 지침 템플릿 (기존 파일은 보존)
        brief = out / "brief.md"
        if not brief.exists():
            brief.write_text(
                BRIEF_TEMPLATE.format(company=posting.company, fields=", ".join(j.field for j in jobs)), encoding="utf-8"
            )
        outs.append(out)
        log(f"[details]   → {out}")
    (rd / "40_details" / "README.md").write_text(
        "# 4단계. 상세 수집 — 검토\n\n각 폴더의 `analysis.md`(에이전트 JD 분석)를 읽고 `brief.md` 에 작성 지침을 적은 뒤 `letters` 를 실행하세요.\n\n"
        + "\n".join(f"- [{p.name}]({p.name}/analysis.md) · [brief]({p.name}/brief.md)" for p in outs) + "\n",
        encoding="utf-8",
    )
    return outs


# ---------------------------------------------------------------------------
# 5단계. 자기소개서 작성
# ---------------------------------------------------------------------------


def _load_analysis(out: Path) -> Optional[AnalysisResult]:
    p = out / "analysis.json"
    if p.exists():
        return AnalysisResult.model_validate_json(p.read_text(encoding="utf-8"))
    return None


def stage_letters(
    rd: Path, profile: str, llm, references: str = "", fill_ratio: float = 0.95, unlimited_default: int = 1000,
    max_rounds: int = 3, check_style: bool = True, log: Log = print,
) -> list[Path]:
    from .writer import write_cover_letter

    by_ec = _selected_jobs_by_ec(rd)
    if not by_ec:
        raise SystemExit("선택된 직무가 없습니다.")
    names = duty_group_names(rd)
    client = jasoseol.JasoseolClient()
    outs: list[Path] = []
    for ec, jobs in by_ec.items():
        posting = _cached_posting(rd, ec, client, names, log)
        ddir = detail_dir(rd, posting)
        if not ddir.exists():
            raise SystemExit(f"4단계 결과가 없습니다: {ddir}  (먼저 `details` 를 실행하세요)")
        analysis = _load_analysis(ddir) or AnalysisResult(
            company_summary=f"{posting.company} {posting.title}",
            conditions=PostingConditions(apply_period="", language=[], education=[], process=[], other=[]),
            candidates=[], notes=[],
        )
        brief_p = ddir / "brief.md"
        brief = brief_p.read_text(encoding="utf-8") if brief_p.exists() else ""
        # 템플릿 그대로면 빈 지침으로 취급
        if brief and all(line.strip() in ("", "-") or line.startswith(("#", "이 파일", "- 문항 1:")) for line in brief.splitlines()):
            brief = ""
        ldir = rd / "50_letters" / ddir.name
        for rank, jr in enumerate(jobs, 1):
            job = posting.job(jr.job_id)
            jd = next((c for c in analysis.candidates if c.job_id == job.id), None) or JDAnalysis(
                job_id=job.id, job_field=job.field, summary="(JD 분석 없음 — 직무명과 직군만 참고)",
                responsibilities=job.duty_groups[:6], requirements=[], preferred=[], conditions=[],
                fit_score=jr.agent_score or 0, fit_reasons=[jr.agent_reason] if jr.agent_reason else [], gaps=[], keywords=jr.duty_groups,
            )
            human = brief + (f"\n\n## 3단계 검토 메모\n{jr.human_note}" if jr.human_note else "")
            letter = write_cover_letter(
                posting, job, jd, analysis, profile, llm, references=references, brief=human,
                fill_ratio=fill_ratio, unlimited_default=unlimited_default, max_rounds=max_rounds,
                check_style=check_style, log=log,
            )
            path = write_cover_letter_file(ldir, posting, letter, rank)
            outs.append(path)
            log(f"[letters] → {path}")
    idx = rd / "50_letters" / "README.md"
    idx.write_text(
        "# 5단계. 자기소개서\n\n" + "\n".join(f"- [{p.parent.name} / {p.stem}]({p.parent.name}/{p.name})" for p in outs) + "\n",
        encoding="utf-8",
    )
    return outs


# ---------------------------------------------------------------------------
# 선택 조작 / 상태
# ---------------------------------------------------------------------------


def set_selection(rd: Path, stage: str, ids: list[int], selected: bool, reason: str = "") -> int:
    cfg = load_config(rd)
    if stage == "companies":
        p, model, key, render = rd / "20_companies.json", CompanyRow, "ec", render_companies_md
    elif stage == "jobs":
        p, model, key, render = rd / "30_jobs.json", JobRow, "job_id", render_jobs_md
    else:
        raise SystemExit("stage 는 companies 또는 jobs")
    if not p.exists():
        raise SystemExit(f"{p} 없음")
    rows = load_list(p, model)
    apply_checklist(rows, p.with_suffix(".md"), key)  # 사람이 md 에서 고친 것 먼저 반영
    n = 0
    for r in rows:
        if getattr(r, key) in ids:
            r.selected = selected
            if reason:
                r.human_note = (r.human_note + " " if r.human_note else "") + reason
            n += 1
    save_json(p, rows)
    p.with_suffix(".md").write_text(render(cfg, rows), encoding="utf-8")
    return n


def status(rd: Path) -> str:
    cfg = load_config(rd)
    lines = [f"run: {cfg.name}  기간 {cfg.start}~{cfg.end} ({cfg.mode})  직군 {cfg.duty_groups} → 확장 {len(cfg.duty_groups_expanded)}개  구분 {cfg.divisions}"]
    def cnt(p, model, key):
        if not p.exists():
            return None
        rows = load_list(p, model)
        apply_checklist(rows, p.with_suffix(".md"), key)
        return len(rows), sum(r.selected for r in rows)
    c1 = (rd / "10_candidates.json")
    lines.append(f"1 crawl     : {'공고 ' + str(len(load_list(c1, Candidate))) + '개' if c1.exists() else '-'}")
    c2 = cnt(rd / "20_companies.json", CompanyRow, "ec")
    lines.append(f"2 companies : {'후보 %d / 선택 %d' % c2 if c2 else '-'}")
    c3 = cnt(rd / "30_jobs.json", JobRow, "job_id")
    lines.append(f"3 jobs      : {'직무 %d / 선택 %d' % c3 if c3 else '-'}")
    d = rd / "40_details"
    lines.append(f"4 details   : {str(len([x for x in d.iterdir() if x.is_dir()])) + '개 공고' if d.exists() else '-'}")
    l = rd / "50_letters"
    lines.append(f"5 letters   : {str(len(list(l.rglob('cover_letter_*.md')))) + '개 파일' if l.exists() else '-'}")
    return "\n".join(lines)
