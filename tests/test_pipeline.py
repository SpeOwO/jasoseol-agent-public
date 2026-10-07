from pathlib import Path

from jasoseol_agent import pipeline
from jasoseol_agent.jasoseol import parse_division
from jasoseol_agent.models import Candidate, CandJob, CompanyRow, JobRow, Question, RunConfig


def test_parse_division_forms():
    assert parse_division("1") == [1]
    assert parse_division("[1, 2]") == [1, 2]
    assert parse_division([1, 2]) == [1, 2]
    assert parse_division(4) == [4]
    assert parse_division(None) == []


def test_expand_duty_groups_includes_children():
    groups = [
        {"id": 94, "group_id": None}, {"id": 163, "group_id": 94}, {"id": 179, "group_id": 163},
        {"id": 180, "group_id": 163}, {"id": 167, "group_id": 94}, {"id": 999, "group_id": 1},
    ]
    assert pipeline.expand_duty_groups([163], groups) == [163, 179, 180]
    assert pipeline.expand_duty_groups([94], groups) == [94, 163, 167, 179, 180]


def test_checklist_roundtrip(tmp_path: Path):
    cfg = RunConfig(name="t", start="2026-09-01", end="2026-09-30", duty_groups=[163], duty_groups_expanded=[163, 179])
    rows = [
        CompanyRow(ec=1, company="A", title="공채", matched_jobs=2, rule_pass=True, selected=True, agent_score=80, agent_reason="맞음"),
        CompanyRow(ec=2, company="B", title="박람회", rule_pass=False, rule_notes=["제외 키워드"], selected=False),
    ]
    md = pipeline.render_companies_md(cfg, rows)
    states = pipeline.parse_checklist(md)
    assert states == {1: (True, ""), 2: (False, "")}
    # 사람이 체크를 뒤집고 메모를 남김
    md2 = md.replace("- [x] 1 |", "- [ ] 1 |").replace("- [ ] 2 |", "- [x] 2 |").replace("| 메모: \n", "| 메모: 살려서 보자\n", 1)
    p = tmp_path / "20_companies.md"
    p.write_text(md2, encoding="utf-8")
    n = pipeline.apply_checklist(rows, p, "ec")
    assert n == 2 and rows[0].selected is False and rows[1].selected is True
    assert rows[0].human_note == "살려서 보자"


def test_jobs_md_groups_by_company_and_parses():
    cfg = RunConfig(name="t", start="2026-09-01", end="2026-09-30")
    q = Question(id=1, number=1, question="지원동기\n상세", total_count=1000)
    rows = [
        JobRow(ec=10, company="A", job_id=101, field="DE", division=[1], duty_groups=["데이터엔지니어"], questions=[q], selected=True),
        JobRow(ec=10, company="A", job_id=102, field="HR", division=[1], rule_pass=False, rule_notes=["관심 직군 아님"]),
        JobRow(ec=20, company="B", job_id=201, field="DA", division=[2], selected=False),
    ]
    md = pipeline.render_jobs_md(cfg, rows)
    assert md.count("## ") == 2 and "지원동기(1000)" in md
    assert pipeline.parse_checklist(md) == {101: (True, ""), 102: (False, ""), 201: (False, "")}


def test_in_range_modes():
    c = Candidate(ec=1, company="A", title="t", start_time="2026-08-20T00:00:00+09:00", end_time="2026-09-10T23:00:00+09:00")
    open_cfg = RunConfig(name="t", start="2026-09-01", end="2026-09-30", mode="open")
    opened_cfg = RunConfig(name="t", start="2026-09-01", end="2026-09-30", mode="opened")
    assert pipeline._in_range(open_cfg, c) is True  # 8/20 시작, 9/10 마감 → 9월에 접수 중
    assert pipeline._in_range(opened_cfg, c) is False  # 9월에 시작하지 않음
    ended = Candidate(ec=2, company="B", title="t", start_time="2026-07-01T00:00:00+09:00", end_time="2026-08-30T00:00:00+09:00")
    assert pipeline._in_range(open_cfg, ended) is False


def test_stage_companies_rules_and_selection(tmp_path: Path):
    rd = tmp_path / "run"
    rd.mkdir()
    cfg = RunConfig(name="run", start="2026-09-01", end="2026-12-31", duty_groups=[163], duty_groups_expanded=[163, 179], divisions=[1])
    pipeline.save_json(rd / "00_config.json", cfg)
    (rd / "duty_groups.json").write_text('[{"id":179,"name":"데이터엔지니어","group_id":163}]', encoding="utf-8")
    cands = [
        Candidate(ec=1, company="좋은회사", title="신입 공채", end_time="2099-01-01T00:00:00+09:00", business_size="big_business",
                  jobs=[CandJob(id=11, division=[1], duty_group_ids=[179])]),
        Candidate(ec=2, company="다른회사", title="신입 공채", end_time="2099-01-01T00:00:00+09:00",
                  jobs=[CandJob(id=21, division=[1], duty_group_ids=[115])]),
        Candidate(ec=3, company="박람회사", title="일자리 박람회", end_time="2099-01-01T00:00:00+09:00",
                  jobs=[CandJob(id=31, division=[1], duty_group_ids=[179])]),
    ]
    pipeline.save_json(rd / "10_candidates.json", cands)
    rows = pipeline.stage_companies(rd, "프로필", llm=None, log=lambda *_: None)
    by = {r.ec: r for r in rows}
    assert by[1].rule_pass and by[1].selected and by[1].matched_duty_groups == ["데이터엔지니어"]
    assert not by[2].rule_pass and "매칭 직무 없음" in by[2].rule_notes[0]
    assert not by[3].rule_pass and "제외 키워드" in by[3].rule_notes
    assert (rd / "20_companies.md").exists()
    # select/deselect 로 조작 후 md 재렌더
    n = pipeline.set_selection(rd, "companies", [3], True, reason="박람회지만 확인")
    assert n == 1
    st = pipeline.parse_checklist((rd / "20_companies.md").read_text(encoding="utf-8"))
    assert st[3] == (True, "박람회지만 확인")
