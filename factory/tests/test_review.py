"""Revisor híbrido (spec change-review): veredito, guarda de edição e correções triviais."""

import subprocess

import pytest

from factory import gitops
from factory.cli import main as cli_main
from factory.review import (
    TOOLS_OFF,
    Verdict,
    VerdictError,
    findings_prompt,
    guard_reviewer_edits,
    parse_verdict,
    review_prompt,
    run_trivial_fixes,
)
from factory.sandbox import clone_target
from factory.session import CheckResult

APPROVED = '''Revisei tudo.
```json
{"resultado": "aprovada", "achados": [{"severidade": "sugestao", "arquivo": "todo/cli.py", "descricao": "nome", "motivo": "estilo"}]}
```'''

RETURNED = '''```json
{"resultado": "devolvida", "achados": [
  {"severidade": "bloqueante", "arquivo": "todo/cli.py", "descricao": "done não valida id", "motivo": "Cenário: Id inexistente"},
  {"severidade": "sugestao", "arquivo": "tests/test_cli.py", "descricao": "renomear teste", "motivo": "estilo"}]}
```'''


# --- veredito (8.2) -------------------------------------------------------------------------------

def test_valid_verdicts():
    v = parse_verdict(APPROVED)
    assert v.result == "aprovada" and len(v.suggestions) == 1
    r = parse_verdict(RETURNED)
    assert r.result == "devolvida" and r.blocking[0].reason == "Cenário: Id inexistente"
    assert Verdict.from_dict(r.to_dict()) == r


def test_bare_json_at_end_is_accepted():
    assert parse_verdict('ok, segue: {"resultado": "aprovada", "achados": []}').result == "aprovada"


def test_returned_without_blocking_is_rejected():
    with pytest.raises(VerdictError, match="bloqueante"):
        parse_verdict('```json\n{"resultado": "devolvida", "achados": [{"severidade": "sugestao", "descricao": "x"}]}\n```')


def test_approved_with_blocking_is_rejected():
    with pytest.raises(VerdictError):
        parse_verdict('{"resultado": "aprovada", "achados": [{"severidade": "bloqueante", "descricao": "x"}]}')


def test_missing_verdict():
    with pytest.raises(VerdictError, match="nenhum bloco JSON"):
        parse_verdict("Terminei a revisão, está tudo certo.")
    with pytest.raises(VerdictError):
        parse_verdict('```json\n{"resultado": "talvez"}\n```')


def test_last_valid_block_wins():
    text = '```json\n{"resultado": "devolvida", "achados": []}\n```\ncorrigindo:\n' + APPROVED
    assert parse_verdict(text).result == "aprovada"


def test_prompts():
    p = review_prompt("add-prioridade", 2)
    assert "openspec/changes/add-prioridade/" in p and "volta 2" in p and "Não altere" in p
    assert TOOLS_OFF == {"edit": False, "write": False, "apply_patch": False}
    fp = findings_prompt(parse_verdict(RETURNED), 1, guidance="priorize o erro de id")
    assert "done não valida id" in fp and "priorize o erro de id" in fp and "opcionais" in fp


# --- guarda e correções triviais (8.1) ---------------------------------------------------------

@pytest.fixture
def ws(tmp_path):
    repo = tmp_path / "alvo"
    assert cli_main(["toy-repo", str(repo)]) == 0
    w = tmp_path / "run" / "workspace"
    clone_target(repo, w, "factory/r1")
    return w


def local(ws):
    def run(*cmd):
        return subprocess.run(list(cmd), cwd=ws, capture_output=True, text=True, timeout=60)

    return run


def test_reviewer_edit_is_discarded(ws):
    (ws / "todo" / "__init__.py").write_text("# o Revisor mexeu aqui\n")
    discarded = guard_reviewer_edits(ws)
    assert discarded == ["todo/__init__.py"]
    assert not gitops.is_dirty(ws)
    assert guard_reviewer_edits(ws) == []


def test_trivial_skipped_without_config(ws):
    result = run_trivial_fixes((), local(ws), ws, lambda: CheckResult(True), "c")
    assert result.status == "pulada"


def test_trivial_formatter_commits(ws):
    head_before = gitops.head(ws)
    result = run_trivial_fixes(("printf '\\n' >> README.md",), local(ws), ws, lambda: CheckResult(True, "ok"), "add-x")
    assert result.status == "commitada" and result.commit and result.commit != head_before
    assert gitops.git(ws, "log", "-1", "--format=%s").stdout.strip() == "factory(trivial): add-x"


def test_trivial_breaking_tests_is_discarded(ws):
    head_before = gitops.head(ws)
    result = run_trivial_fixes(("echo quebra > todo/__init__.py",), local(ws), ws,
                               lambda: CheckResult(False, "testes falhando"), "add-x")
    assert result.status == "descartada"
    assert result.discarded == ["todo/__init__.py"]
    assert "testes falhando" in result.detail
    assert gitops.head(ws) == head_before and not gitops.is_dirty(ws)


def test_trivial_without_changes(ws):
    result = run_trivial_fixes(("true",), local(ws), ws, lambda: CheckResult(True), "add-x")
    assert result.status == "sem_alteracao"
