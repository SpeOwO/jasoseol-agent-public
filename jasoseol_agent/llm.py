"""Claude 호출 래퍼 (Anthropic Python SDK).

- 모델: claude-opus-5 (기본), adaptive thinking, effort 조절
- 구조화 출력: client.beta.messages.parse(output_format=<pydantic 모델>)
- 서버측 refusal fallback 기본 활성 (fallbacks="default" + beta 헤더)
- system 프롬프트는 cache_control 로 캐시 (한 실행 안에서 프로필/규칙이 반복되므로)
"""

from __future__ import annotations

import sys
from typing import Any, Type, TypeVar

import anthropic
from pydantic import BaseModel

MODEL = "claude-opus-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


class LLMRefusal(LLMError):
    pass


def image_block(url: str) -> dict:
    return {"type": "image", "source": {"type": "url", "url": url}}


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


class LLM:
    def __init__(
        self,
        model: str = MODEL,
        effort: str = "high",
        use_fallbacks: bool = True,
        verbose: bool = True,
        client: anthropic.Anthropic | None = None,
    ):
        # ANTHROPIC_API_KEY (또는 ANTHROPIC_AUTH_TOKEN / ant auth login 프로필) 로 인증
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort
        self.use_fallbacks = use_fallbacks
        self.verbose = verbose
        self.total_in = 0
        self.total_out = 0

    def parse(
        self,
        *,
        system: str,
        content: list[dict],
        output_format: Type[T],
        max_tokens: int = 16000,
        effort: str | None = None,
    ) -> T:
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content}],
            output_format=output_format,
            thinking={"type": "adaptive"},
            output_config={"effort": effort or self.effort},
        )
        if self.use_fallbacks:
            kwargs["fallbacks"] = "default"
            kwargs["betas"] = [FALLBACK_BETA]

        resp = self.client.beta.messages.parse(**kwargs)

        u = resp.usage
        self.total_in += (u.input_tokens or 0) + (getattr(u, "cache_read_input_tokens", 0) or 0) + (
            getattr(u, "cache_creation_input_tokens", 0) or 0
        )
        self.total_out += u.output_tokens or 0
        if self.verbose:
            print(
                f"  [llm] {resp.model} stop={resp.stop_reason} in={u.input_tokens} "
                f"cache_read={getattr(u, 'cache_read_input_tokens', 0)} out={u.output_tokens}",
                file=sys.stderr,
            )

        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            raise LLMRefusal(f"모델이 요청을 거절했습니다: {getattr(details, 'explanation', details)}")
        if resp.stop_reason == "max_tokens":
            raise LLMError("max_tokens 에 걸려 출력이 잘렸습니다. --max-tokens 를 늘리거나 문항 수를 나눠 실행하세요.")
        if resp.parsed_output is None:
            raise LLMError("구조화 출력 파싱 실패 (parsed_output=None)")
        return resp.parsed_output


def describe_api_error(e: Exception) -> str:
    """CLI 에서 보여줄 친절한 메시지."""
    if isinstance(e, anthropic.AuthenticationError):
        return "인증 실패: ANTHROPIC_API_KEY 환경변수를 설정하세요 (또는 `ant auth login`)."
    if isinstance(e, anthropic.PermissionDeniedError):
        return "권한 없음: 이 API 키로는 해당 모델/기능을 쓸 수 없습니다."
    if isinstance(e, anthropic.NotFoundError):
        return f"모델 또는 엔드포인트를 찾을 수 없습니다: {e.message}"
    if isinstance(e, anthropic.RateLimitError):
        return "레이트 리밋: 잠시 후 다시 실행하세요."
    if isinstance(e, anthropic.BadRequestError):
        return f"잘못된 요청: {e.message}"
    if isinstance(e, anthropic.APIStatusError):
        return f"API 오류 {e.status_code}: {e.message}"
    if isinstance(e, anthropic.APIConnectionError):
        return "네트워크 오류: api.anthropic.com 에 연결할 수 없습니다."
    return f"{type(e).__name__}: {e}"
