from pathlib import Path

from jasoseol_agent.references import load_references, reference_names


def test_load_references_from_dir(tmp_path: Path):
    (tmp_path / "b.md").write_text("둘", encoding="utf-8")
    (tmp_path / "a.txt").write_text("하나", encoding="utf-8")
    (tmp_path / "c.pdf").write_bytes(b"x")
    text = load_references(None, default_dir=tmp_path)
    assert text.index("a.txt") < text.index("b.md") and "c.pdf" not in text
    assert reference_names(None, default_dir=tmp_path) == ["a.txt", "b.md"]


def test_load_references_explicit_paths_and_missing_dir(tmp_path: Path):
    f = tmp_path / "x.md"
    f.write_text("내용", encoding="utf-8")
    assert "내용" in load_references([str(f)])
    assert load_references(None, default_dir=tmp_path / "nope") == ""
