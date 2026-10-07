"""기업·직무 1차 선별의 에이전트 채점 (LLM). 규칙 필터 뒤에 붙는다.

API 키가 없으면 호출되지 않고, Claude Code 스킬이 같은 기준으로 select/deselect 를 수행한다.
"""

from __future__ import annotations

from .llm import LLM, text_block
from .models import CompanyRow, CompanyScreen, JobRow, JobScreen
from .prompts import COMPANY_SCREEN_SYSTEM, JOB_SCREEN_SYSTEM, company_screen_text, job_screen_text

CHUNK = 40


def screen_companies(rows: list[CompanyRow], profile: str, llm: LLM, log=print) -> None:
    for i in range(0, len(rows), CHUNK):
        chunk = rows[i : i + CHUNK]
        log(f"[screen] 기업 {i + 1}~{i + len(chunk)}/{len(rows)} 채점")
        res = llm.parse(
            system=COMPANY_SCREEN_SYSTEM,
            content=[text_block(company_screen_text(chunk, profile))],
            output_format=CompanyScreen,
            effort="medium",
        )
        by_ec = {c.ec: c for c in res.items}
        for r in chunk:
            c = by_ec.get(r.ec)
            if c:
                r.agent_score = max(0, min(100, c.score))
                r.agent_reason = c.reason.strip()


def screen_jobs(rows: list[JobRow], profile: str, llm: LLM, log=print) -> None:
    for i in range(0, len(rows), CHUNK):
        chunk = rows[i : i + CHUNK]
        log(f"[screen] 직무 {i + 1}~{i + len(chunk)}/{len(rows)} 채점")
        res = llm.parse(
            system=JOB_SCREEN_SYSTEM,
            content=[text_block(job_screen_text(chunk, profile))],
            output_format=JobScreen,
            effort="medium",
        )
        by_id = {c.job_id: c for c in res.items}
        for r in chunk:
            c = by_id.get(r.job_id)
            if c:
                r.agent_score = max(0, min(100, c.score))
                r.agent_reason = c.reason.strip()
