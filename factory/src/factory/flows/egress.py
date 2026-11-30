"""Saída controlada que impõe o escopo de rede de um Run ao sandbox (design D8; spec sandbox-network-scope).

    rede interna do Run (internal, sem IP do host)            orcfactory-net
    +-------------------------------------------------+      +--------------------------------------+
    | dono do netns .3 (rota padrão -> .2)            |      |                                      |
    |   + sandbox (--network container:dono)          | ---> | saída .2  (nftables, NET_ADMIN)       | --> host --> LAN
    +-------------------------------------------------+      |  forward: LiteLLM, CIDR - exclusões   |
                                                             |  dnat: 127.0.0.1:<porta> -> sandbox   |
                                                             +--------------------------------------+

- A rede interna é `internal` e sem endereço do host (`inhibit_ipv4`): o sandbox não alcança a máquina pela
  camada 2, e qualquer destino fora da rede interna passa pelo `forward` da saída.
- O sandbox não tem `NET_ADMIN`: não troca a rota nem as regras. Quem define a rota é o dono do netns.
- A API do OpenCode chega ao sandbox pela porta publicada na saída, em 127.0.0.1, e só a partir do gateway
  da rede da fábrica.
- O sandbox fala com o LiteLLM pelo IP da saída na rede interna (porta 4000), que a saída encaminha ao
  LiteLLM pelo nome. Assim uma mudança de IP do LiteLLM não quebra um Run em pausa.
- O plano (sub-rede, IPs e escopo efetivo) fica em `runs/<id>/egress.json`; a recriação usa só ele.
"""

from __future__ import annotations

import ipaddress
import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

from factory.config import SANDBOX_LABEL, SANDBOX_NETWORK

EGRESS_IMAGE = "orcfactory-egress:0.1"
EGRESS_LABEL = "orcfactory.egress"
EGRESS_FILE = "egress.json"
RULES_FILE = "egress.nft.tpl"
SUBNET_POOL = ipaddress.ip_network("10.231.0.0/16")
SUBNET_PREFIX = 28
LITELLM_PORT = 4000
OPENCODE_PORT = 4096
ALWAYS_DENIED = ("127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4", "0.0.0.0/8", "255.255.255.255/32")


class EgressError(RuntimeError):
    pass


@dataclass
class EgressPlan:
    run_id: str
    scope: str | None  # CIDR do Run, já normalizado; None = só o gateway de LLM
    subnet: str
    egress_ip: str
    sandbox_ip: str
    port: int  # porta do host (127.0.0.1) que chega à API do OpenCode do sandbox
    exclusions: list[str] = field(default_factory=list)
    extra_networks: list[str] = field(default_factory=list)  # redes de laboratório ligadas à saída

    @property
    def network(self) -> str:
        return f"orcfactory-{self.run_id}-net"

    @property
    def egress_container(self) -> str:
        return f"orcfactory-{self.run_id}-egress"

    @property
    def owner_container(self) -> str:
        return f"orcfactory-{self.run_id}-netns"

    @property
    def llm_base_url(self) -> str:
        return f"http://{self.egress_ip}:{LITELLM_PORT}/v1"


def _docker(*args: str, check: bool = True, timeout: float = 120) -> subprocess.CompletedProcess:
    proc = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise EgressError(f"docker {args[0]} falhou: {proc.stderr.strip()[:500]}")
    return proc


# --- endereços ---------------------------------------------------------------------------------------
def host_ipv4() -> list[str]:
    """Todos os IPv4 da máquina que hospeda a fábrica."""
    proc = subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True, timeout=10)
    out = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) > 3:
            out.append(parts[3].split("/")[0])
    return out


def host_routes() -> list[ipaddress.IPv4Network]:
    proc = subprocess.run(["ip", "-4", "route"], capture_output=True, text=True, timeout=10)
    nets = []
    for line in proc.stdout.splitlines():
        first = line.split()[0] if line.split() else ""
        if first and first != "default":
            try:
                nets.append(ipaddress.ip_network(first, strict=False))
            except ValueError:
                pass
    return nets


def docker_subnets() -> list[ipaddress.IPv4Network]:
    ids = _docker("network", "ls", "-q").stdout.split()
    if not ids:
        return []
    data = json.loads(_docker("network", "inspect", *ids).stdout)
    nets = []
    for n in data:
        for cfg in ((n.get("IPAM") or {}).get("Config") or []):
            subnet = cfg.get("Subnet") or ""
            if subnet and ":" not in subnet:
                nets.append(ipaddress.ip_network(subnet, strict=False))
    return nets


def exclusions(subnet: str) -> list[str]:
    """Bloqueados mesmo dentro do CIDR: a máquina, loopback e afins, as redes do Docker e a própria interna."""
    items = {f"{ip}/32" for ip in host_ipv4()} | set(ALWAYS_DENIED) | {str(n) for n in docker_subnets()} | {subnet}
    return sorted(items, key=lambda s: (ipaddress.ip_network(s).network_address, ipaddress.ip_network(s).prefixlen))


def exclusions_without(items: list[str], networks: tuple[str, ...]) -> list[str]:
    """Tira das exclusões as sub-redes das redes do Docker dadas (a LAN simulada dos testes)."""
    keep_out = set()
    for net in networks:
        data = json.loads(_docker("network", "inspect", net).stdout)[0]
        keep_out |= {c["Subnet"] for c in (data.get("IPAM") or {}).get("Config") or [] if ":" not in c.get("Subnet", ":")}
    return [i for i in items if i not in keep_out]


def summary(cidr: str, lab_networks: tuple[str, ...] = ()) -> dict:
    """Quantidade de endereços de um CIDR e as exclusões que caem dentro dele (para o formulário e o portão)."""
    net = ipaddress.ip_network(cidr, strict=False)
    inside = []
    items = exclusions(str(SUBNET_POOL))
    if lab_networks:
        items = exclusions_without(items, lab_networks)
    for item in items:
        ex = ipaddress.ip_network(item, strict=False)
        if ex.overlaps(net):
            inside.append(item)
    return {"cidr": str(net), "addresses": net.num_addresses, "excluded_inside": inside,
            "machine": [ip for ip in host_ipv4() if ipaddress.ip_address(ip) in net]}


def pick_subnet(scope: str | None) -> ipaddress.IPv4Network:
    """Primeira sub-rede /28 do pool que não cruza redes do Docker, rotas da máquina nem o escopo do Run."""
    taken = docker_subnets() + host_routes()
    scope_net = ipaddress.ip_network(scope, strict=False) if scope else None
    for candidate in SUBNET_POOL.subnets(new_prefix=SUBNET_PREFIX):
        if any(candidate.overlaps(t) for t in taken):
            continue
        if scope_net is not None and candidate.overlaps(scope_net):
            continue
        return candidate
    raise EgressError(f"não há sub-rede livre em {SUBNET_POOL} para a rede interna do Run")


def plan(run_id: str, scope: str | None, port: int) -> EgressPlan:
    subnet = pick_subnet(scope)
    hosts = list(subnet.hosts())
    return EgressPlan(run_id=run_id, scope=scope, subnet=str(subnet), egress_ip=str(hosts[1]),
                      sandbox_ip=str(hosts[2]), port=port, exclusions=exclusions(str(subnet)))


# --- regras ------------------------------------------------------------------------------------------
def rules(p: EgressPlan) -> str:
    """Modelo das regras; `@LITELLM@` e `@APIGW@` são resolvidos pela saída a cada carga (egress-load)."""
    allow = ""
    allow_rule = ""
    if p.scope:
        allow = f"  set allow4 {{ type ipv4_addr; flags interval; elements = {{ {p.scope} }} }}\n"
        allow_rule = f"    ip saddr {p.subnet} ip daddr @allow4 add @contacted {{ ip daddr }} accept\n"
    # Só as tabelas da saída são trocadas: o Docker põe no container as regras do DNS interno (tabela
    # `ip nat`), e um `flush ruleset` as apagaria, deixando a saída sem resolver o nome do LiteLLM.
    return (
        "table inet orcstrator\n"
        "delete table inet orcstrator\n"
        "table ip orcstrator_nat\n"
        "delete table ip orcstrator_nat\n"
        "table inet orcstrator {\n"
        f"  set deny4 {{ type ipv4_addr; flags interval; auto-merge; elements = {{ {', '.join(p.exclusions)} }} }}\n"
        f"{allow}"
        # Registro da saída: destinos de conexões novas aceitas e bloqueadas (lido no fim do Run).
        "  set contacted { type ipv4_addr; flags dynamic; size 65535; }\n"
        "  set blocked { type ipv4_addr; flags dynamic; size 65535; }\n"
        "  chain forward {\n"
        "    type filter hook forward priority 0; policy drop;\n"
        "    ct state established,related accept\n"
        f"    ip saddr {p.subnet} ip daddr @LITELLM@ tcp dport {LITELLM_PORT} accept\n"
        f"    ip saddr {p.subnet} ip daddr @deny4 add @blocked {{ ip daddr }} drop\n"
        f"{allow_rule}"
        f"    ip saddr @APIGW@ ip daddr {p.sandbox_ip} tcp dport {OPENCODE_PORT} accept\n"
        f"    ip saddr {p.subnet} add @blocked {{ ip daddr }} drop\n"
        "  }\n"
        "  chain input {\n"
        "    type filter hook input priority 0; policy drop;\n"
        "    ct state established,related accept\n"
        "    iif lo accept\n"
        "  }\n"
        "}\n"
        "table ip orcstrator_nat {\n"
        "  chain prerouting {\n"
        "    type nat hook prerouting priority -100;\n"
        f"    ip saddr {p.subnet} ip daddr {p.egress_ip} tcp dport {LITELLM_PORT} dnat to @LITELLM@:{LITELLM_PORT}\n"
        f"    ip saddr != {p.subnet} tcp dport {OPENCODE_PORT} dnat to {p.sandbox_ip}:{OPENCODE_PORT}\n"
        "  }\n"
        "  chain postrouting {\n"
        "    type nat hook postrouting priority 100;\n"
        f"    ip saddr {p.subnet} masquerade\n"
        "  }\n"
        "}\n"
    )


def save(p: EgressPlan, run_dir: Path) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / EGRESS_FILE).write_text(json.dumps(asdict(p), indent=2))
    (run_dir / RULES_FILE).write_text(rules(p))


def load(run_dir: Path) -> EgressPlan | None:
    path = run_dir / EGRESS_FILE
    if not path.exists():
        return None
    return EgressPlan(**json.loads(path.read_text()))


# --- ciclo de vida -----------------------------------------------------------------------------------
def _state(container: str) -> str | None:
    proc = _docker("inspect", "-f", "{{.State.Status}}", container, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def _labels(p: EgressPlan, runs_dir: Path) -> list[str]:
    return ["--label", f"{EGRESS_LABEL}={p.run_id}", "--label", f"{SANDBOX_LABEL}.runs_dir={runs_dir}"]


def _create_network(p: EgressPlan, runs_dir: Path) -> None:
    if _docker("network", "inspect", p.network, check=False).returncode == 0:
        return
    _docker("network", "create", "--internal", "--subnet", p.subnet,
            "--opt", "com.docker.network.bridge.inhibit_ipv4=true", *_labels(p, runs_dir), p.network)


def _run_egress(p: EgressPlan, run_dir: Path) -> None:
    _docker("run", "-d", "--name", p.egress_container, *_labels(p, run_dir.parent),
            "--cap-drop", "ALL", "--cap-add", "NET_ADMIN", "--security-opt", "no-new-privileges",
            "--sysctl", "net.ipv4.ip_forward=1", "--memory", "64m", "--pids-limit", "64",
            "--network", SANDBOX_NETWORK, "-p", f"127.0.0.1:{p.port}:{OPENCODE_PORT}",
            "-v", f"{run_dir / RULES_FILE}:/etc/orcstrator/egress.nft.tpl:ro",
            EGRESS_IMAGE, "sh", "-c", "egress-load && exec sleep infinity")
    _docker("network", "connect", "--ip", p.egress_ip, p.network, p.egress_container)
    for net in p.extra_networks:
        # Prioridade de gateway negativa: a rota padrão da saída continua na rede da fábrica. Sem isso o Docker
        # pode escolher a rede de laboratório como padrão e passar a entregar a porta publicada por ela, com um
        # endereço de origem que as regras não aceitam (a API do sandbox para de responder).
        _docker("network", "connect", "--gw-priority", "-100", net, p.egress_container)
    _wait_loaded(p)


def _wait_loaded(p: EgressPlan, timeout_s: float = 20) -> None:
    import time

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        state = _state(p.egress_container)
        if state != "running":
            logs = _docker("logs", "--tail", "20", p.egress_container, check=False)
            raise EgressError(f"a saída controlada não subiu ({state}): {(logs.stdout + logs.stderr).strip()[-400:]}")
        logs = _docker("logs", p.egress_container, check=False)
        if "regras carregadas" in logs.stdout + logs.stderr:
            return
        time.sleep(0.3)
    raise EgressError("a saída controlada não carregou as regras a tempo")


def _run_owner(p: EgressPlan, runs_dir: Path) -> None:
    _docker("run", "-d", "--name", p.owner_container, *_labels(p, runs_dir),
            "--cap-drop", "ALL", "--cap-add", "NET_ADMIN", "--security-opt", "no-new-privileges",
            "--memory", "16m", "--pids-limit", "16", "--network", p.network, "--ip", p.sandbox_ip,
            EGRESS_IMAGE, "sh", "-c", f"ip route replace default via {p.egress_ip} && exec sleep infinity")


def up(p: EgressPlan, run_dir: Path) -> None:
    """Cria a rede interna, a saída e o dono do netns. O sandbox entra depois, com `container:<dono>`."""
    save(p, run_dir)
    _create_network(p, run_dir.parent)
    _run_egress(p, run_dir)
    _run_owner(p, run_dir.parent)


def ensure(p: EgressPlan, run_dir: Path) -> None:
    """Para a retomada: religa o que estiver parado, recria a saída perdida e recarrega as regras.

    O dono do netns não pode ser recriado sem perder o sandbox (o netns é dele): sem ele, levanta EgressError.
    """
    if (run_dir / RULES_FILE).read_text() != rules(p):
        (run_dir / RULES_FILE).write_text(rules(p))
    if _docker("network", "inspect", p.network, check=False).returncode != 0:
        raise EgressError(f"a rede interna do Run {p.run_id} não existe mais")
    state = _state(p.egress_container)
    if state is None:
        _run_egress(p, run_dir)
    elif state != "running":
        _docker("start", p.egress_container)
        _wait_loaded(p)
    else:
        proc = _docker("exec", p.egress_container, "egress-load", check=False)
        if proc.returncode != 0:
            raise EgressError(f"não consegui recarregar as regras da saída: {(proc.stdout + proc.stderr).strip()[-300:]}")
    owner = _state(p.owner_container)
    if owner is None:
        raise EgressError(f"o dono da rede do sandbox de {p.run_id} foi perdido")
    if owner != "running":
        _docker("start", p.owner_container)


def record(p: EgressPlan) -> dict[str, list[str]] | None:
    """Destinos que o sandbox contatou e os que a saída bloqueou, desde a última carga das regras."""
    out: dict[str, list[str]] = {}
    for name, key in (("contacted", "contatados"), ("blocked", "bloqueados")):
        proc = _docker("exec", p.egress_container, "nft", "-j", "list", "set", "inet", "orcstrator", name, check=False)
        if proc.returncode != 0:
            return None
        items: list[str] = []
        for entry in json.loads(proc.stdout).get("nftables", []):
            for elem in (entry.get("set") or {}).get("elem") or []:
                value = elem.get("elem", {}).get("val") if isinstance(elem, dict) else elem
                items.append(str(value))
        out[key] = sorted(set(items), key=lambda ip: ipaddress.ip_address(ip))
    return out


def down(run_id: str) -> None:
    """Remove a saída, o dono do netns e a rede interna de um Run (o que existir)."""
    names = _docker("ps", "-a", "-q", "--filter", f"label={EGRESS_LABEL}={run_id}", check=False).stdout.split()
    if names:
        _docker("rm", "-f", *names, check=False)
    nets = _docker("network", "ls", "-q", "--filter", f"label={EGRESS_LABEL}={run_id}", check=False).stdout.split()
    for net in nets:
        _docker("network", "rm", net, check=False)


def runs_with_egress(runs_dir: Path) -> set[str]:
    """Runs desta pasta que têm saída, dono ou rede (para a limpeza)."""
    out = set()
    for what in (["ps", "-a"], ["network", "ls"]):
        proc = _docker(*what, "--filter", f"label={EGRESS_LABEL}", "--filter",
                       f"label={SANDBOX_LABEL}.runs_dir={runs_dir.resolve()}",
                       "--format", f'{{{{.Label "{EGRESS_LABEL}"}}}}', check=False)
        out |= {line.strip() for line in proc.stdout.splitlines() if line.strip()}
    return out
