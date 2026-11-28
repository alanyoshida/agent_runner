"""Commit por etapa, descarte, validação do alvo e entrega da branch (repositórios temporários)."""

import shutil

import pytest

from factory import gitops
from factory.cli import main as cli_main
from factory.sandbox import clone_target

pytestmark = pytest.mark.skipif(shutil.which("openspec") is None, reason="CLI openspec não instalado")


@pytest.fixture
def target(tmp_path):
    repo = tmp_path / "alvo"
    assert cli_main(["toy-repo", str(repo)]) == 0
    return repo


@pytest.fixture
def clone(target, tmp_path):
    ws = tmp_path / "run" / "workspace"
    clone_target(target, ws, "factory/r1")
    return ws


def log(repo, rng):
    return gitops.git(repo, "log", "--format=%s", rng).stdout.splitlines()


def test_commit_per_step_with_step_in_message(clone):
    (clone / "a.txt").write_text("1")
    first = gitops.commit_step(clone, "propose", "add-x")
    (clone / "a.txt").write_text("2")
    second = gitops.commit_step(clone, "apply", "add-x")
    assert first and second and first != second
    assert log(clone, "main..factory/r1") == ["factory(apply): add-x", "factory(propose): add-x"]


def test_no_commit_without_changes(clone):
    assert gitops.commit_step(clone, "apply", "add-x") is None
    assert log(clone, "main..HEAD") == []


def test_discard_changes_keeps_excluded_files(clone):
    (clone / ".git" / "info" / "exclude").write_text("/gerado/\n")
    (clone / "gerado").mkdir()
    (clone / "gerado" / "x").write_text("fica")
    (clone / "README.md").write_text("alterado")
    (clone / "novo.txt").write_text("novo")
    changed = gitops.discard_changes(clone)
    assert sorted(changed) == ["README.md", "novo.txt"]
    assert not gitops.is_dirty(clone)
    assert (clone / "gerado" / "x").exists()


def test_validate_target(target, tmp_path):
    assert gitops.validate_target(target) is None
    plain = tmp_path / "sem-openspec"
    plain.mkdir()
    gitops.git(plain, "init", "-q")
    assert "não tem nenhum commit" in gitops.validate_target(plain)
    (plain / "f").write_text("x")
    gitops.git(plain, "add", "-A")
    gitops.git(plain, *gitops.GIT_IDENTITY, "commit", "-q", "-m", "x")
    assert "openspec init" in gitops.validate_target(plain)
    assert "não é um repositório git" in gitops.validate_target(tmp_path)
    assert "não existe" in gitops.validate_target(tmp_path / "nada")
    assert "raiz dele" in gitops.validate_target(target / "todo")


def test_deliver_adds_branch_without_touching_target(target, clone):
    (clone / "a.txt").write_text("1")
    gitops.commit_step(clone, "propose", "add-x")
    (target / "rascunho.txt").write_text("trabalho local não commitado")
    status_before = gitops.git(target, "status", "--porcelain").stdout
    current_before = gitops.git(target, "rev-parse", "--abbrev-ref", "HEAD").stdout

    ok, detail = gitops.deliver(target, clone, "factory/r1")

    assert ok, detail
    assert log(target, "main..factory/r1") == ["factory(propose): add-x"]
    assert gitops.git(target, "status", "--porcelain").stdout == status_before
    assert gitops.git(target, "rev-parse", "--abbrev-ref", "HEAD").stdout == current_before


def test_deliver_refuses_existing_branch(target, clone):
    gitops.git(target, "branch", "factory/r1")
    before = gitops.git(target, "rev-parse", "factory/r1").stdout
    (clone / "a.txt").write_text("1")
    gitops.commit_step(clone, "apply", "add-x")
    ok, detail = gitops.deliver(target, clone, "factory/r1")
    assert not ok and "já existe" in detail and str(clone) in detail
    assert gitops.git(target, "rev-parse", "factory/r1").stdout == before
