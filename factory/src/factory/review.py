"""Revisor híbrido: correções triviais determinísticas, revisão sem edição e veredito estruturado.

- Correções triviais: comandos do `.factory.toml` do alvo (ex.: formatador), executados no sandbox. Depois
  deles a conferência do apply é refeita; passou, commita; falhou, descarta e registra.
- Revisão: sessão nova do OpenCode por volta, com o provedor do Revisor e as ferramentas de edição
  desligadas (`edit`, `write`, `apply_patch`; verificado em NOTES.md, 1.4). Como o `bash` continua ligado,
  qualquer alteração deixada no workspace é descartada depois da sessão.
- Veredito: bloco JSON na última mensagem do Revisor, validado aqui. "devolvida" exige achado bloqueante.
- O Revisor nunca corrige por LLM: os achados voltam para a sessão do Dev.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from factory import gitops
from factory.session import CheckResult

TOOLS_OFF = {"edit": False, "write": False, "apply_patch": False}
MAX_ROUNDS = 3
SEVERITIES = ("bloqueante", "sugestao")


class VerdictError(ValueError):
    pass


@dataclass
class Finding:
    severity: str
    file: str
    description: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class Verdict:
    result: str  # "aprovada" | "devolvida"
    findings: list[Finding] = field(default_factory=list)

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "bloqueante"]

    @property
    def suggestions(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "sugestao"]

    def to_dict(self) -> dict[str, Any]:
        return {"result": self.result, "findings": [f.to_dict() for f in self.findings]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Verdict":
        return cls(data["result"], [Finding(**f) for f in data.get("findings", [])])


def _candidates(text: str) -> list[str]:
    """Blocos JSON possíveis na mensagem, do último para o primeiro."""
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    out = list(reversed(fenced))
    # Também o maior objeto JSON solto que termina perto do fim da mensagem.
    end = text.rfind("}")
    if end != -1:
        depth = 0
        for i in range(end, -1, -1):
            depth += text[i] == "}"
            depth -= text[i] == "{"
            if depth == 0:
                out.append(text[i:end + 1])
                break
    return out


def parse_verdict(text: str) -> Verdict:
    """Extrai e valida o veredito da última mensagem do Revisor."""
    last_error = "nenhum bloco JSON na mensagem"
    for raw in _candidates(text or ""):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            last_error = f"JSON inválido: {exc}"
            continue
        try:
            return _validate(data)
        except VerdictError as exc:
            last_error = str(exc)
    raise VerdictError(last_error)


def _validate(data: Any) -> Verdict:
    if not isinstance(data, dict):
        raise VerdictError("o veredito precisa ser um objeto JSON")
    result = data.get("resultado")
    if result not in ("aprovada", "devolvida"):
        raise VerdictError("'resultado' precisa ser 'aprovada' ou 'devolvida'")
    findings = []
    for f in data.get("achados") or []:
        if not isinstance(f, dict) or f.get("severidade") not in SEVERITIES:
            raise VerdictError(f"achado com severidade inválida: {f!r}")
        if not str(f.get("descricao", "")).strip():
            raise VerdictError("achado sem descrição")
        findings.append(Finding(f["severidade"], str(f.get("arquivo", "")), str(f["descricao"]), str(f.get("motivo", ""))))
    verdict = Verdict(result, findings)
    if result == "devolvida" and not verdict.blocking:
        raise VerdictError("veredito 'devolvida' sem nenhum achado bloqueante")
    if result == "aprovada" and verdict.blocking:
        raise VerdictError("veredito 'aprovada' com achado bloqueante")
    return verdict


def review_prompt(change: str, round_no: int) -> str:
    return f"""Você é o REVISOR desta implementação. Não altere nenhum arquivo: as ferramentas de edição estão desligadas
e qualquer alteração será descartada. Não faça perguntas; decida com o que está no repositório.

Revise a change `{change}` (volta {round_no} de no máximo {MAX_ROUNDS}):
1. Leia `openspec/changes/{change}/` inteira: proposal.md, specs/**/spec.md, design.md e tasks.md.
2. Confira se cada requisito e cada cenário das specs é atendido pelo código, e se cada tarefa marcada como
   feita está de fato implementada (e testada, quando a tarefa pede).
3. Rode a suíte de testes do repositório.
4. Classifique cada problema:
   - "bloqueante": requisito ou cenário não atendido, tarefa marcada sem implementação, teste falhando,
     comportamento errado ou contrário ao design;
   - "sugestao": estilo, nomes, organização e melhorias que não mudam o comportamento especificado.

Termine com UMA mensagem final contendo só um bloco ```json neste formato:
```json
{{"resultado": "aprovada" ou "devolvida",
  "achados": [{{"severidade": "bloqueante" ou "sugestao", "arquivo": "caminho", "descricao": "o que está errado",
               "motivo": "requisito, cenário ou tarefa que justifica"}}]}}
```
Use "devolvida" somente se houver ao menos um achado bloqueante; sem bloqueantes, use "aprovada"
(sugestões podem vir junto)."""


REVIEW_RETRY_TEXT = (
    "Sua última mensagem não trouxe um veredito válido ({error}). Responda agora apenas com o bloco ```json do "
    "veredito, no formato pedido, sem alterar arquivos."
)


def findings_prompt(verdict: Verdict, round_no: int, guidance: str = "") -> str:
    """Instrução para o Dev corrigir os achados da revisão, na mesma sessão."""
    lines = [f"O Revisor devolveu a implementação (volta {round_no}). Corrija os achados BLOQUEANTES abaixo, "
             "mantenha os testes passando, atualize tasks.md se preciso e termine quando tudo estiver resolvido."]
    if guidance.strip():
        lines += ["", f"Orientação da pessoa responsável: {guidance.strip()}"]
    lines += ["", "Bloqueantes:"]
    lines += [f"- [{f.file or 'geral'}] {f.description} (motivo: {f.reason})" for f in verdict.blocking] or ["- (nenhum)"]
    if verdict.suggestions:
        lines += ["", "Sugestões (opcionais; aplique só se forem simples e seguras):"]
        lines += [f"- [{f.file or 'geral'}] {f.description}" for f in verdict.suggestions]
    return "\n".join(lines)


def guard_reviewer_edits(ws: Path) -> list[str]:
    """Descarta o que o Revisor deixou alterado no workspace. Devolve os caminhos (para o aviso)."""
    if not gitops.is_dirty(ws):
        return []
    return gitops.discard_changes(ws)


# --- correções triviais -------------------------------------------------------------------------
@dataclass
class TrivialResult:
    status: str  # "pulada" | "sem_alteracao" | "commitada" | "descartada"
    commit: str | None = None
    discarded: list[str] = field(default_factory=list)
    detail: str = ""
    outputs: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_trivial_fixes(
    commands: tuple[str, ...] | list[str],
    run: Callable[..., subprocess.CompletedProcess],
    ws: Path,
    check: Callable[[], CheckResult],
    change: str | None,
) -> TrivialResult:
    if not commands:
        return TrivialResult("pulada", detail="nenhuma correção trivial configurada")
    outputs = []
    for cmd in commands:
        proc = run("sh", "-c", cmd)
        outputs.append({"comando": cmd, "codigo": proc.returncode, "saida": (proc.stdout + proc.stderr).strip()[-1000:]})
    if not gitops.is_dirty(ws):
        return TrivialResult("sem_alteracao", outputs=outputs)
    result = check()
    if result.ok:
        commit = gitops.commit_step(ws, "trivial", change, note="; ".join(commands))
        return TrivialResult("commitada", commit=commit, detail=result.detail, outputs=outputs)
    discarded = gitops.discard_changes(ws)
    return TrivialResult("descartada", discarded=discarded,
                         detail=f"a conferência do apply falhou depois das correções: {result.detail}", outputs=outputs)
