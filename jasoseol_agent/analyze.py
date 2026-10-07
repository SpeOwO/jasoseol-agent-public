"""직무 적합도 분석: 공고 + JD 이미지 + 프로필 → AnalysisResult"""

from __future__ import annotations

from .llm import LLM, image_block, text_block
from .models import AnalysisResult, Posting
from .prompts import ANALYZE_SYSTEM, analyze_user_text

MAX_IMAGES = 8


def analyze(
    posting: Posting, profile: str, llm: LLM, top_n: int = 3, only_job_ids: list[int] | None = None, log=print
) -> AnalysisResult:
    if only_job_ids:
        top_n = len(only_job_ids)
    content: list[dict] = [text_block(analyze_user_text(posting, profile, top_n, only_job_ids))]
    for url in posting.jd_image_urls[:MAX_IMAGES]:
        content.append(image_block(url))
    if posting.jd_image_urls:
        content.append(text_block(f"위 {min(len(posting.jd_image_urls), MAX_IMAGES)}장이 공고 JD 이미지입니다."))

    log(f"[analyze] 직무 {len(posting.jobs)}개 · JD 이미지 {len(posting.jd_image_urls)}장 분석 중 (top {top_n})")
    result = llm.parse(system=ANALYZE_SYSTEM, content=content, output_format=AnalysisResult, effort="high")

    # 정리: 점수 클램프, 존재하는 job_id 만, 점수순, top_n
    valid_ids = set(only_job_ids) if only_job_ids else {j.id for j in posting.jobs}
    cands = [c for c in result.candidates if c.job_id in valid_ids]
    for c in cands:
        c.fit_score = max(0, min(100, c.fit_score))
    cands.sort(key=lambda c: c.fit_score, reverse=True)
    result.candidates = cands[:top_n]
    for c in result.candidates:
        log(f"[analyze] {c.fit_score:3d}점  {c.job_field} (id {c.job_id})")
    return result
