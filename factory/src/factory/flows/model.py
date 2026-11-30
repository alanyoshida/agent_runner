"""Documentos `FlowTemplate` e `Agent` e a validação completa (design D2).

A validação tem duas camadas e devolve todos os erros de uma vez, cada um com o caminho do campo:

1. a estrutura, pelos modelos Pydantic (chaves em inglês, em camelCase no documento);
2. as regras do grafo: nomes únicos, dependências existentes, sem ciclos, expressões que só apontam para
   tarefas anteriores, `egress` de tipo `cidr`, `rerun` só para tarefa anterior ao portão e agentes cadastrados.

Um documento válido é guardado na forma canônica (`canonical`), a mesma que a exportação em YAML produz.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Literal, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic.alias_generators import to_camel

from factory.flows import expr

API_VERSION = "orcstrator/v1alpha1"
KINDS = ("FlowTemplate", "Agent")
NAME_PATTERN = r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"
IDENT_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
NAME_RE = re.compile(NAME_PATTERN)
TASK_KINDS = ("agent", "gate", "forEach", "repeatUntil", "aggregate")


class FlowValidationError(ValueError):
    """Documento recusado. `errors` lista todos os problemas, cada um com `path` e `message`."""

    def __init__(self, errors: list[dict[str, str]]) -> None:
        self.errors = errors
        super().__init__("; ".join(f"{e['path'] or '(documento)'}: {e['message']}" for e in errors))


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, alias_generator=to_camel)


# --- comum --------------------------------------------------------------------------------------------
class Metadata(_Base):
    name: str = Field(pattern=NAME_PATTERN, description="Nome único dentro do tipo, em kebab-case.")
    description: str = ""


Permission = Literal["allow", "deny"]


class OutputSchema(_Base):
    schema_: dict[str, Any] = Field(alias="schema", description="JSON Schema (2020-12) da saída.")


class OutputSpec(_Base):
    file: str = Field(min_length=1, description="Arquivo de saída, relativo à pasta de trabalho do Run.")
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")

    @field_validator("file")
    @classmethod
    def _relative(cls, value: str) -> str:
        if value.startswith("/") or ".." in value.split("/"):
            raise ValueError("o arquivo de saída precisa ser um caminho relativo dentro da pasta de trabalho")
        return value


# --- Agent --------------------------------------------------------------------------------------------
class AgentTools(_Base):
    read: Permission = "allow"
    edit: Permission = "allow"
    glob: Permission = "allow"
    grep: Permission = "allow"
    list: Permission = "allow"
    bash: Permission = "allow"
    webfetch: Permission = "deny"


class AgentSpec(_Base):
    system_prompt: str = Field(min_length=1)
    model: str = Field(min_length=1, description="Nome de modelo do gateway de LLM, com preço conhecido.")
    budget_usd: float = Field(gt=0, description="Orçamento máximo por Run, em dólares.")
    tools: AgentTools = Field(default_factory=AgentTools)
    output: OutputSchema | None = None


class AgentDoc(_Base):
    api_version: Literal["orcstrator/v1alpha1"]
    kind: Literal["Agent"]
    metadata: Metadata
    spec: AgentSpec


# --- FlowTemplate -------------------------------------------------------------------------------------
ParamType = Literal["string", "number", "boolean", "cidr"]


def coerce_value(kind: str, value: Any) -> Any:
    """Converte e confere um valor de parâmetro. `cidr` volta normalizado (`192.168.10.0/24`)."""
    if kind == "string":
        if not isinstance(value, str):
            raise ValueError("esperado texto")
        return value
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("esperado número")
        return value
    if kind == "boolean":
        if not isinstance(value, bool):
            raise ValueError("esperado verdadeiro ou falso")
        return value
    if kind == "cidr":
        if not isinstance(value, str):
            raise ValueError("esperado um CIDR IPv4, como 192.168.10.0/24")
        try:
            net = ipaddress.ip_network(value.strip() if "/" in value else f"{value.strip()}/32", strict=False)
        except ValueError:
            raise ValueError(f"`{value}` não é um CIDR válido") from None
        if net.version != 4:
            raise ValueError("só IPv4 é aceito no escopo de rede")
        return str(net)
    raise ValueError(f"tipo desconhecido: {kind}")


class Parameter(_Base):
    name: str = Field(pattern=IDENT_PATTERN)
    type: ParamType = "string"
    required: bool = False
    default: Any = None
    description: str = ""

    @model_validator(mode="after")
    def _default_type(self) -> "Parameter":
        if self.default is not None:
            self.default = coerce_value(self.type, self.default)
        return self


class Arguments(_Base):
    parameters: list[Parameter] = Field(default_factory=list)


class SandboxSpec(_Base):
    image: str = Field(min_length=1)
    egress: str | None = Field(default=None, description="Expressão de um parâmetro do tipo cidr.")


class GateField(_Base):
    name: str = Field(pattern=IDENT_PATTERN)
    label: str = ""
    type: Literal["text", "choice", "boolean"] = "text"
    required: bool = False
    options: list[str] | None = None

    @model_validator(mode="after")
    def _options(self) -> "GateField":
        if self.type == "choice" and not self.options:
            raise ValueError("um campo `choice` precisa de `options`")
        return self


class Rerun(_Base):
    rerun: str


class GateAction(_Base):
    id: str = Field(pattern=NAME_PATTERN)
    label: str = ""
    effect: Union[Literal["continue", "reject"], Rerun] = "continue"
    fields: list[GateField] = Field(default_factory=list)


class GateSpec(_Base):
    title: str = ""
    context: dict[str, Any] = Field(default_factory=dict)
    actions: list[GateAction] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_actions(self) -> "GateSpec":
        ids = [a.id for a in self.actions]
        if len(ids) != len(set(ids)):
            raise ValueError("ações do portão com o mesmo `id`")
        return self


class AgentTaskSpec(_Base):
    ref: str = Field(pattern=NAME_PATTERN, description="Nome de um Agent cadastrado.")
    prompt: str = Field(min_length=1)
    output: OutputSpec
    timeout_seconds: int = Field(default=900, ge=30, description="Tempo ativo máximo da tarefa, em segundos.")


class ForEachSpec(_Base):
    items: str
    as_: str = Field(alias="as", pattern=IDENT_PATTERN)
    parallelism: int = Field(default=1, ge=1)
    agent: AgentTaskSpec


class AggregateSpec(_Base):
    from_: str = Field(alias="from")
    agent: AgentTaskSpec


class RepeatUntilSpec(_Base):
    condition: str
    max_iterations: int = Field(ge=1)
    tasks: list["Task"] = Field(min_length=1)


class Task(_Base):
    name: str = Field(pattern=NAME_PATTERN)
    dependencies: list[str] = Field(default_factory=list)
    agent: AgentTaskSpec | None = None
    gate: GateSpec | None = None
    for_each: ForEachSpec | None = None
    repeat_until: RepeatUntilSpec | None = None
    aggregate: AggregateSpec | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> "Task":
        present = [k for k, attr in zip(TASK_KINDS, ("agent", "gate", "for_each", "repeat_until", "aggregate"))
                   if getattr(self, attr) is not None]
        if len(present) != 1:
            raise ValueError("cada tarefa precisa de exatamente um tipo: " + ", ".join(TASK_KINDS))
        return self

    @property
    def kind(self) -> str:
        for k, attr in zip(TASK_KINDS, ("agent", "gate", "for_each", "repeat_until", "aggregate")):
            if getattr(self, attr) is not None:
                return k
        raise AssertionError("tarefa sem tipo")

    @property
    def agent_spec(self) -> AgentTaskSpec | None:
        return self.agent or (self.for_each.agent if self.for_each else None) or (
            self.aggregate.agent if self.aggregate else None)


RepeatUntilSpec.model_rebuild()


class Position(_Base):
    x: float
    y: float


class Layout(_Base):
    positions: dict[str, Position] = Field(default_factory=dict)


class FlowTemplateSpec(_Base):
    arguments: Arguments = Field(default_factory=Arguments)
    sandbox: SandboxSpec
    tasks: list[Task] = Field(min_length=1)
    layout: Layout | None = Field(default=None, description="Posições das tarefas no desenho; não muda a execução.")


class FlowTemplateDoc(_Base):
    api_version: Literal["orcstrator/v1alpha1"]
    kind: Literal["FlowTemplate"]
    metadata: Metadata
    spec: FlowTemplateSpec

    def parameters(self) -> dict[str, Parameter]:
        return {p.name: p for p in self.spec.arguments.parameters}

    def walk(self) -> Iterator["Located"]:
        yield from _walk(self.spec.tasks, "spec.tasks", None, ())

    def agent_refs(self) -> set[str]:
        """Nomes dos agentes que as tarefas do template usam."""
        return {loc.task.agent_spec.ref for loc in self.walk() if loc.task.agent_spec is not None}

    def task(self, name: str) -> Task:
        for loc in self.walk():
            if loc.task.name == name:
                return loc.task
        raise KeyError(name)


Document = Union[AgentDoc, FlowTemplateDoc]


# --- percurso ------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Located:
    task: Task
    path: str  # caminho no documento, como spec.tasks.2.repeatUntil.tasks.0
    block: str | None  # nome do repeatUntil que contém a tarefa, ou None no nível de cima
    enclosing: tuple[str, ...]  # repeatUntil que contêm a tarefa, do mais externo ao mais interno


def _walk(tasks: list[Task], path: str, block: str | None, enclosing: tuple[str, ...]) -> Iterator[Located]:
    for i, t in enumerate(tasks):
        yield Located(t, f"{path}.{i}", block, enclosing)
        if t.repeat_until:
            yield from _walk(t.repeat_until.tasks, f"{path}.{i}.repeatUntil.tasks", t.name, (*enclosing, t.name))


# --- erros do Pydantic em português -------------------------------------------------------------------
_MESSAGES = {
    "missing": "campo obrigatório",
    "extra_forbidden": "campo desconhecido",
    "string_pattern_mismatch": "formato inválido",
    "string_too_short": "não pode ficar vazio",
    "too_short": "precisa de pelo menos um item",
    "literal_error": "valor não aceito",
    "greater_than": "precisa ser maior que {gt}",
    "greater_than_equal": "precisa ser pelo menos {ge}",
    "int_type": "esperado número inteiro",
    "float_type": "esperado número",
    "float_parsing": "esperado número",
    "int_parsing": "esperado número inteiro",
    "string_type": "esperado texto",
    "bool_type": "esperado verdadeiro ou falso",
    "dict_type": "esperado um objeto",
    "list_type": "esperado uma lista",
    "model_type": "esperado um objeto",
}


def _loc(loc: tuple) -> str:
    return ".".join(str(p) for p in loc if not (isinstance(p, str) and p in ("function-after",)) and
                    not (isinstance(p, str) and p.startswith(("function-", "tagged-union", "literal["))))


def _pydantic_errors(exc: ValidationError) -> list[dict[str, str]]:
    out = []
    seen = set()
    for e in exc.errors():
        path = _loc(e["loc"])
        kind = e["type"]
        if kind == "value_error":
            message = str(e.get("ctx", {}).get("error") or e["msg"]).removeprefix("Value error, ")
        elif kind == "string_pattern_mismatch":
            ident = e.get("ctx", {}).get("pattern") == IDENT_PATTERN
            message = ("precisa ser um identificador (letras, números e _), como `scope`" if ident else
                       "precisa ser kebab-case (letras minúsculas, números e hífens), como `recon-scanner`")
        elif kind in _MESSAGES:
            message = _MESSAGES[kind].format(**(e.get("ctx") or {}))
        else:
            message = e["msg"]
        key = (path, message)
        if key not in seen:
            seen.add(key)
            out.append({"path": path, "message": message})
    return out


# --- regras do grafo ----------------------------------------------------------------------------------
@dataclass
class _Graph:
    doc: FlowTemplateDoc
    agent_exists: Callable[[str], bool] | None
    errors: list[dict[str, str]] = field(default_factory=list)

    def err(self, path: str, message: str) -> None:
        self.errors.append({"path": path, "message": message})

    def run(self) -> list[dict[str, str]]:
        located = list(self.doc.walk())
        self.by_name: dict[str, Located] = {}
        for loc in located:
            if loc.task.name in self.by_name:
                self.err(f"{loc.path}.name", f"já existe uma tarefa `{loc.task.name}`")
            else:
                self.by_name[loc.task.name] = loc
        self.siblings: dict[str | None, list[Task]] = {}
        for loc in located:
            self.siblings.setdefault(loc.block, []).append(loc.task)
        self._dependencies(located)
        self.ancestors = {loc.task.name: self._ancestors(loc) for loc in located}
        self._sandbox()
        for loc in located:
            self._task(loc)
        return self.errors

    # dependências e ciclos, por nível
    def _dependencies(self, located: list[Located]) -> None:
        for loc in located:
            names = {t.name for t in self.siblings[loc.block]}
            for i, dep in enumerate(loc.task.dependencies):
                if dep == loc.task.name:
                    self.err(f"{loc.path}.dependencies.{i}", "uma tarefa não pode depender de si mesma")
                elif dep not in names:
                    where = "neste nível" if loc.block is None else f"dentro de `{loc.block}`"
                    self.err(f"{loc.path}.dependencies.{i}", f"a tarefa `{dep}` não existe {where}")
        for block, tasks in self.siblings.items():
            graph = {t.name: [d for d in t.dependencies if d != t.name and any(s.name == d for s in tasks)]
                     for t in tasks}
            for cycle in _cycles(graph):
                first = self.by_name[cycle[0]]
                self.err(f"{first.path}.dependencies", "ciclo entre tarefas: " + " -> ".join([*cycle, cycle[0]]))

    def _same_level_ancestors(self, name: str, block: str | None) -> set[str]:
        deps = {t.name: t.dependencies for t in self.siblings[block]}
        out: set[str] = set()
        stack = list(deps.get(name, []))
        while stack:
            d = stack.pop()
            if d in out or d not in deps:
                continue
            out.add(d)
            stack.extend(deps[d])
        return out

    def _descendants(self, name: str) -> set[str]:
        task = self.by_name[name].task
        if not task.repeat_until:
            return set()
        out = set()
        for t in task.repeat_until.tasks:
            out |= {t.name} | self._descendants(t.name)
        return out

    def _ancestors(self, loc: Located) -> set[str]:
        """Tarefas que com certeza terminaram antes desta: as dependências (transitivas) no nível dela, as do
        bloco que a contém, e tudo o que fica dentro de um bloco do qual ela depende."""
        names = self._same_level_ancestors(loc.task.name, loc.block)
        block = loc.block
        while block is not None:
            outer = self.by_name[block]
            names |= self._same_level_ancestors(block, outer.block)
            block = outer.block
        for n in list(names):
            if n in self.by_name:
                names |= self._descendants(n)
        return names

    def _sandbox(self) -> None:
        egress = self.doc.spec.sandbox.egress
        if egress is None:
            return
        try:
            ref = expr.single(egress)
        except expr.ExprError as exc:
            self.err("spec.sandbox.egress", str(exc))
            return
        params = self.doc.parameters()
        if ref.kind != "param" or ref.path:
            self.err("spec.sandbox.egress", "o escopo precisa ser um parâmetro, como {{ workflow.parameters.scope }}")
        elif ref.name not in params:
            self.err("spec.sandbox.egress", f"o parâmetro `{ref.name}` não está declarado")
        elif params[ref.name].type != "cidr":
            self.err("spec.sandbox.egress",
                     f"o parâmetro `{ref.name}` é do tipo {params[ref.name].type}; o escopo precisa de um parâmetro do tipo cidr")

    def _task(self, loc: Located) -> None:
        t, path = loc.task, loc.path
        visible = self.ancestors[t.name]
        in_loop = bool(loc.enclosing)
        spec = t.agent_spec
        if spec is not None:
            sub = {"agent": "agent", "forEach": "forEach.agent", "aggregate": "aggregate.agent"}[t.kind]
            if self.agent_exists is not None and not self.agent_exists(spec.ref):
                self.err(f"{path}.{sub}.ref", f"o agente `{spec.ref}` não está cadastrado")
            var = t.for_each.as_ if t.for_each else None
            self._texts(f"{path}.{sub}.prompt", spec.prompt, visible, var, in_loop)
            self._texts(f"{path}.{sub}.output.file", spec.output.file, visible, var, in_loop)
        if t.gate:
            for i, a in enumerate(t.gate.actions):
                if isinstance(a.effect, Rerun):
                    target = a.effect.rerun
                    if target not in self.by_name:
                        self.err(f"{path}.gate.actions.{i}.effect.rerun", f"a tarefa `{target}` não existe")
                    elif target not in self._same_level_ancestors(t.name, loc.block):
                        self.err(f"{path}.gate.actions.{i}.effect.rerun",
                                 f"`{target}` precisa vir antes do portão `{t.name}` (uma dependência dele)")
                    elif self.by_name[target].task.kind not in ("agent", "aggregate"):
                        self.err(f"{path}.gate.actions.{i}.effect.rerun", "só uma tarefa de agente pode ser refeita")
            for key, value in t.gate.context.items():
                for text in expr.texts(value):
                    self._texts(f"{path}.gate.context.{key}", text, visible, None, in_loop)
        if t.for_each:
            self._single(f"{path}.forEach.items", t.for_each.items, visible, kind="items", in_loop=in_loop)
        if t.aggregate:
            src = t.aggregate.from_
            if src not in self.by_name:
                self.err(f"{path}.aggregate.from", f"a tarefa `{src}` não existe")
            elif src not in self._same_level_ancestors(t.name, loc.block):
                self.err(f"{path}.aggregate.from",
                         f"a agregação `{t.name}` precisa depender de `{src}`, a tarefa de onde vêm as saídas")
        if t.repeat_until:
            inner = visible | self._descendants(t.name)
            self._single(f"{path}.repeatUntil.condition", t.repeat_until.condition, inner, kind="condition",
                         in_loop=False)

    def _check_ref(self, path: str, ref: expr.Ref, visible: set[str], var: str | None, in_loop: bool) -> None:
        params = self.doc.parameters()
        if ref.kind == "param":
            if ref.name not in params:
                self.err(path, f"{{{{ {ref.raw} }}}}: o parâmetro `{ref.name}` não está declarado")
            return
        if ref.kind == "var":
            if ref.name == "loop":
                if not in_loop:
                    self.err(path, f"{{{{ {ref.raw} }}}}: `loop` só existe dentro de um repeatUntil")
                elif ref.path != ("iteration",):
                    self.err(path, f"{{{{ {ref.raw} }}}}: use loop.iteration")
            elif var is None or ref.name != var:
                self.err(path, f"{{{{ {ref.raw} }}}}: `{ref.name}` não é um parâmetro, uma tarefa nem a variável deste forEach")
            return
        if ref.name not in self.by_name:
            self.err(path, f"{{{{ {ref.raw} }}}}: a tarefa `{ref.name}` não existe")
            return
        if ref.name not in visible:
            self.err(path, f"{{{{ {ref.raw} }}}}: `{ref.name}` não termina antes desta tarefa; declare a dependência")
            return
        kind = self.by_name[ref.name].task.kind
        allowed = {"gate": ("action", "fields"), "repeatUntil": ("iterations",)}.get(kind, ("outputs",))
        if ref.field not in allowed:
            self.err(path, f"{{{{ {ref.raw} }}}}: numa tarefa {kind}, use " + " ou ".join(allowed))

    def _texts(self, path: str, text: str, visible: set[str], var: str | None, in_loop: bool) -> None:
        for ref in expr.refs_or_errors(text):
            if isinstance(ref, expr.ExprError):
                self.err(path, str(ref))
            else:
                self._check_ref(path, ref, visible, var, in_loop)

    def _single(self, path: str, text: str, visible: set[str], *, kind: str, in_loop: bool) -> None:
        try:
            ref = expr.single(text, allow_not=(kind == "condition"))
        except expr.ExprError as exc:
            self.err(path, str(exc))
            return
        self._check_ref(path, ref, visible, None, in_loop)


def _cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """Ciclos do grafo de dependências (um por componente), na ordem em que aparecem."""
    color: dict[str, int] = {}
    stack: list[str] = []
    found: list[list[str]] = []
    reported: set[frozenset[str]] = set()

    def visit(n: str) -> None:
        color[n] = 1
        stack.append(n)
        for d in graph.get(n, []):
            if color.get(d) == 1:
                cycle = stack[stack.index(d):]
                key = frozenset(cycle)
                if key not in reported:
                    reported.add(key)
                    found.append(list(reversed(cycle)))
            elif color.get(d) is None:
                visit(d)
        stack.pop()
        color[n] = 2

    for n in graph:
        if color.get(n) is None:
            visit(n)
    return found


# --- entrada ------------------------------------------------------------------------------------------
def load_data(source: str | bytes | dict[str, Any]) -> dict[str, Any]:
    """Lê YAML ou JSON (JSON é YAML). Recusa o que não for um objeto."""
    if isinstance(source, dict):
        return source
    try:
        data = yaml.safe_load(source)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (linha {mark.line + 1}, coluna {mark.column + 1})" if mark else ""
        raise FlowValidationError([{"path": "", "message": f"YAML inválido{where}: {getattr(exc, 'problem', exc)}"}]) from None
    if not isinstance(data, dict):
        raise FlowValidationError([{"path": "", "message": "o documento precisa ser um objeto com apiVersion, kind, metadata e spec"}])
    return data


def parse(source: str | bytes | dict[str, Any], *, agent_exists: Callable[[str], bool] | None = None,
          kind: str | None = None) -> Document:
    """Valida um documento inteiro e devolve o modelo. Levanta `FlowValidationError` com todos os erros."""
    data = load_data(source)
    errors: list[dict[str, str]] = []
    if data.get("apiVersion") != API_VERSION:
        errors.append({"path": "apiVersion",
                       "message": f"`{data.get('apiVersion')}` não é aceito; use {API_VERSION}"})
    doc_kind = data.get("kind")
    if doc_kind not in KINDS:
        errors.append({"path": "kind", "message": f"`{doc_kind}` não é um tipo aceito; use FlowTemplate ou Agent"})
    elif kind is not None and doc_kind != kind:
        errors.append({"path": "kind", "message": f"esperado um documento {kind}, recebido {doc_kind}"})
    if errors:
        raise FlowValidationError(errors)
    model = FlowTemplateDoc if doc_kind == "FlowTemplate" else AgentDoc
    try:
        doc = model.model_validate(data)
    except ValidationError as exc:
        raise FlowValidationError(_pydantic_errors(exc)) from None
    if isinstance(doc, FlowTemplateDoc):
        graph_errors = _Graph(doc, agent_exists).run()
        if graph_errors:
            raise FlowValidationError(graph_errors)
    return doc


def canonical(doc: Document) -> dict[str, Any]:
    """Forma guardada e exportada: chaves do documento, sem campos vazios opcionais."""
    return doc.model_dump(by_alias=True, mode="json", exclude_none=True)


def content_hash(doc: Document) -> str:
    return hashlib.sha256(json.dumps(canonical(doc), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def to_yaml(doc: Document | dict[str, Any]) -> str:
    data = doc if isinstance(doc, dict) else canonical(doc)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def resolve_arguments(doc: FlowTemplateDoc, given: dict[str, Any] | None) -> dict[str, Any]:
    """Confere os argumentos de um Run contra os parâmetros declarados e preenche os valores padrão."""
    given = dict(given or {})
    params = doc.parameters()
    errors = []
    for name in sorted(set(given) - set(params)):
        errors.append({"path": f"arguments.{name}", "message": f"o template não declara o parâmetro `{name}`"})
    out: dict[str, Any] = {}
    for name, p in params.items():
        if name in given and given[name] is not None and given[name] != "":
            try:
                out[name] = coerce_value(p.type, given[name])
            except ValueError as exc:
                errors.append({"path": f"arguments.{name}", "message": str(exc)})
        elif p.default is not None:
            out[name] = p.default
        elif p.required:
            errors.append({"path": f"arguments.{name}", "message": f"o parâmetro `{name}` é obrigatório"})
    if errors:
        raise FlowValidationError(errors)
    return out


def document_schemas() -> dict[str, dict[str, Any]]:
    """JSON Schema dos dois documentos, gerado dos modelos (para o canvas e editores externos)."""
    return {"FlowTemplate": FlowTemplateDoc.model_json_schema(by_alias=True),
            "Agent": AgentDoc.model_json_schema(by_alias=True)}
