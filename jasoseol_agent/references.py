"""참고 문서 로딩 — 이전 자소서·경험기술서·handoff 등.

용도: (1) 문체·구조 예시, (2) 이미 쓴 문장·각도와의 중복 회피, (3) 프로필을 보충하는 사실 확인.
기본 위치는 프로젝트의 references/ 디렉터리(*.md, *.txt).
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "references"
MAX_CHARS_PER_FILE = 30000


def load_references(paths: list[str] | None = None, default_dir: Path = DEFAULT_DIR) -> str:
    files: list[Path] = []
    if paths:
        for p in paths:
            pp = Path(p)
            if pp.is_dir():
                files += sorted(x for x in pp.iterdir() if x.suffix.lower() in (".md", ".txt"))
            elif pp.exists():
                files.append(pp)
    elif default_dir.is_dir():
        files = sorted(x for x in default_dir.iterdir() if x.suffix.lower() in (".md", ".txt"))
    parts = []
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace").strip()
        if len(text) > MAX_CHARS_PER_FILE:
            text = text[:MAX_CHARS_PER_FILE] + "\n…(이하 생략)"
        parts.append(f"<<< 참고 문서: {f.name} >>>\n{text}\n<<< 끝: {f.name} >>>")
    return "\n\n".join(parts)


def reference_names(paths: list[str] | None = None, default_dir: Path = DEFAULT_DIR) -> list[str]:
    text = load_references(paths, default_dir)
    return [line[len("<<< 참고 문서: "):-len(" >>>")] for line in text.splitlines() if line.startswith("<<< 참고 문서: ")]
