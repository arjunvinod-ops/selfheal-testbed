from selfheal.models import Edit
from selfheal.workspace import Workspace, read_text, write_text

YAML = "service:\n  name: inventory\n  port: 8085\n bad_indent: true\n  health_path: /health\n"


def _ws(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    write_text(root / "app.yaml", YAML)
    return Workspace(root)


def test_exact_match_preferred(tmp_path):
    ws = _ws(tmp_path)
    assert ws.apply_edits([Edit("app.yaml", " bad_indent: true\n", "  bad_indent: true\n")]) == []
    assert ws.fuzzy_matches == []
    assert "\n  bad_indent: true\n" in read_text(ws.path / "app.yaml")


def test_whitespace_tolerant_match(tmp_path):
    # The LLM copied the line with 2 leading spaces instead of 1 (the real Ollama failure on CFG-01).
    ws = _ws(tmp_path)
    errors = ws.apply_edits([Edit("app.yaml", "  bad_indent: true\n  health_path: /health",
                                  "  bad_indent: true\n  health_path: /health")])
    assert errors == []
    assert ws.fuzzy_matches == ["app.yaml"]
    assert read_text(ws.path / "app.yaml") == YAML.replace(" bad_indent", "  bad_indent")


def test_ambiguous_fuzzy_match_rejected(tmp_path):
    ws = _ws(tmp_path)
    write_text(ws.path / "dup.txt", "a: 1\n  a: 1\n")
    errors = ws.apply_edits([Edit("dup.txt", "    a: 1", "a: 2")])
    assert errors and ws.fuzzy_matches == []


def test_not_found_reports_closest_text(tmp_path):
    ws = _ws(tmp_path)
    errors = ws.apply_edits([Edit("app.yaml", "bad_indnt: yes", "x")])
    assert len(errors) == 1
    assert "closest text actually in app.yaml" in errors[0]
    assert "bad_indent: true" in errors[0]


def test_empty_find_appends_to_existing_file(tmp_path):
    # DEP-02 on Ollama: the model added the missing dependency with "find": "".
    ws = _ws(tmp_path)
    write_text(ws.path / "requirements.txt", "pytest==8.3.3")
    assert ws.apply_edits([Edit("requirements.txt", "", "PyYAML==6.0.1\n")]) == []
    assert read_text(ws.path / "requirements.txt") == "pytest==8.3.3\nPyYAML==6.0.1\n"
    assert ws.relaxed == ["requirements.txt: append"]


def test_repeated_find_replaces_all_occurrences(tmp_path):
    # CFG-04 on Ollama: python-version appears once per job and replace_all was not set.
    ws = _ws(tmp_path)
    write_text(ws.path / "ci.yml", 'v: "3.99"\nv: "3.99"\nv: "3.99"\n')
    assert ws.apply_edits([Edit("ci.yml", 'v: "3.99"', 'v: "3.12"')]) == []
    assert read_text(ws.path / "ci.yml") == 'v: "3.12"\n' * 3
    assert ws.relaxed == ["ci.yml: replace_all x3"]


def test_edit_fits_only_when_find_text_is_present(tmp_path):
    (tmp_path / "ci.yml").write_text("run: python -m app.deploy\n")
    ws = Workspace(tmp_path)
    assert ws.edit_fits({"path": "ci.yml", "find": "python -m app.deploy", "replace": "x"})
    assert not ws.edit_fits({"path": "ci.yml", "find": "python -m app.deployer", "replace": "x"})
    assert not ws.edit_fits({"path": "missing.py", "find": "a", "replace": "b"})
    assert ws.edit_fits({"path": "new.yaml", "find": "", "replace": "a: 1\n"})
    assert not ws.edit_fits({"path": "../outside.txt", "find": "", "replace": "x"})
