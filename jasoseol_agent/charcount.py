"""자소설닷컴 글자 수 카운터 재현.

사이트 번들의 characterCounter(text, count_mode, include_space)를 그대로 옮긴 것.

    for each char s:
        multibyte = escape(s).length > 4   # 코드포인트 >= 256 (한글 등)
        if include_space:
            multibyte      -> n += count_mode
            s == "\\n"      -> 직전이 "\\r" 이 아니면 n += 1   ("\\r\\n" 은 1)
            else           -> n += 1
        else:
            multibyte      -> n += count_mode
            s not in ("\\n", " ") -> n += 1

count_mode: 1 = 자, 2 = byte(한글 2byte), 3 = byte(한글 3byte).
"""

from __future__ import annotations


def count_chars(text: str, count_mode: int = 1, include_space: bool = True) -> int:
    n = 0
    prev = ""
    for ch in text:
        multibyte = ord(ch) >= 256
        if include_space:
            if multibyte:
                n += count_mode
            elif ch == "\n":
                if prev != "\r":
                    n += 1
            else:
                n += 1
        else:
            if multibyte:
                n += count_mode
            elif ch != "\n" and ch != " ":
                n += 1
        prev = ch
    return n


def normalize(text: str) -> str:
    """LLM 출력 정리: CRLF → LF, 앞뒤 공백 제거, 3줄 이상 연속 개행 축소."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text


def target_range(total_count: int, fill_ratio: float = 0.95, unlimited_default: int = 1000) -> tuple[int, int]:
    """목표 글자 수 범위. 제한이 있으면 [limit*fill_ratio, limit], 없으면 기본 분량 근처."""
    if not total_count:
        return int(unlimited_default * 0.85), unlimited_default
    return int(total_count * fill_ratio), total_count
