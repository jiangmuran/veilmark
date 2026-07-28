"""The command line interface."""

import json

import pytest

from veilmark.cli import EXIT_LOCKED, EXIT_NOT_FOUND, EXIT_OK, main

HOST = (
    "Chapter one opens on a quiet harbour, where the tide keeps its own schedule."
    " The second paragraph wanders inland, past orchards and a shuttered mill."
)


@pytest.fixture
def host_file(tmp_path):
    p = tmp_path / "host.txt"
    p.write_text(HOST, encoding="utf-8")
    return p


def test_embed_then_extract_round_trips(tmp_path, host_file):
    marked = tmp_path / "marked.txt"
    assert main(["embed", "mark-1", "-i", str(host_file), "-o", str(marked), "-p", "pw"]) == EXIT_OK
    assert marked.read_text(encoding="utf-8") != HOST
    assert main(["extract", "-i", str(marked), "-p", "pw"]) == EXIT_OK


def test_extract_prints_the_mark(capsys, tmp_path, host_file):
    marked = tmp_path / "marked.txt"
    main(["embed", "printed-mark", "-i", str(host_file), "-o", str(marked)])
    capsys.readouterr()
    main(["extract", "-i", str(marked)])
    assert capsys.readouterr().out.strip() == "printed-mark"


def test_password_comes_from_the_environment(tmp_path, host_file, monkeypatch):
    monkeypatch.setenv("VEILMARK_PASSWORD", "from-env")
    marked = tmp_path / "marked.txt"
    main(["embed", "env-mark", "-i", str(host_file), "-o", str(marked)])
    assert main(["extract", "-i", str(marked)]) == EXIT_OK
    monkeypatch.delenv("VEILMARK_PASSWORD")
    assert main(["extract", "-i", str(marked)]) == EXIT_LOCKED


def test_password_comes_from_a_file(tmp_path, host_file):
    pw = tmp_path / "pw.txt"
    pw.write_text("in-a-file\n", encoding="utf-8")
    marked = tmp_path / "marked.txt"
    main(
        ["embed", "file-mark", "-i", str(host_file), "-o", str(marked), "--password-file", str(pw)]
    )
    assert main(["extract", "-i", str(marked), "--password-file", str(pw)]) == EXIT_OK


def test_exit_codes_report_the_status(tmp_path, host_file):
    assert main(["extract", "-i", str(host_file)]) == EXIT_NOT_FOUND
    marked = tmp_path / "marked.txt"
    main(["embed", "locked-mark", "-i", str(host_file), "-o", str(marked), "-p", "right"])
    assert main(["extract", "-i", str(marked), "-p", "wrong"]) == EXIT_LOCKED


def test_detect_emits_json(capsys, tmp_path, host_file):
    marked = tmp_path / "marked.txt"
    main(["embed", "json-mark", "-i", str(host_file), "-o", str(marked), "-p", "k"])
    capsys.readouterr()
    main(["detect", "-i", str(marked), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "recoverable"
    assert payload["encrypted"] is True


def test_strip_restores_the_host(tmp_path, host_file):
    marked = tmp_path / "marked.txt"
    stripped = tmp_path / "stripped.txt"
    main(["embed", "strip-me", "-i", str(host_file), "-o", str(marked), "-p", "k"])
    assert main(["strip", "-i", str(marked), "-o", str(stripped)]) == EXIT_OK
    assert stripped.read_text(encoding="utf-8") == HOST


def test_stats_go_to_stderr_leaving_stdout_clean(capsys, host_file):
    main(["embed", "stats-mark", "-i", str(host_file), "--stats"])
    captured = capsys.readouterr()
    assert json.loads(captured.err)["k"] >= 1
    assert "stats-mark" not in captured.out  # stdout is the marked text, not the mark
