"""Sandbox de um Run de fluxo e saída controlada pelo escopo (tarefas 5.2 a 5.4; spec sandbox-network-scope).

Docker e o gateway da fábrica de verdade, com o `mock-model`. A "LAN" é uma rede do Docker criada pelo teste
(`10.239.0.0/24`), com um alvo em `.10` e um host fora do escopo em `.20`; o escopo `10.239.0.0/28` contém o
alvo e o gateway dessa rede, que é a própria máquina.
"""

from __future__ import annotations

import json
import subprocess
import uuid

import pytest

from factory import sandbox as sbx
from factory.flows import egress, model

pytestmark = [pytest.mark.docker, pytest.mark.litellm]

LAN = "orcfactory-lab-test"  # vem antes de orcfactory-net: cobre a escolha da rota padrão da saída
SCOPE = "10.239.0.0/28"


def agent(name: str, **tools) -> model.AgentDoc:
    doc = model.parse({"apiVersion": "orcstrator/v1alpha1", "kind": "Agent", "metadata": {"name": name},
                       "spec": {"systemPrompt": f"Você é {name}.", "model": "mock-model", "budgetUsd": 0.05,
                                "tools": tools}})
    assert isinstance(doc, model.AgentDoc)
    return doc


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, timeout=120)


def connect(sandbox: sbx.Sandbox, host: str, port: int) -> str:
    code = ("import socket,sys\ns=socket.socket(); s.settimeout(3)\n"
            "try:\n s.connect((sys.argv[1], int(sys.argv[2]))); print('ok')\n"
            "except ConnectionRefusedError: print('recusada')\n"
            "except (TimeoutError, socket.timeout): print('bloqueada')\n"
            "except OSError as e: print('erro', e)\n")
    return docker("exec", sandbox.container, "python3", "-c", code, host, str(port), check=False).stdout.strip()


@pytest.fixture(scope="module")
def egress_image():
    if docker("image", "inspect", egress.EGRESS_IMAGE, check=False).returncode != 0:
        pytest.skip(f"imagem {egress.EGRESS_IMAGE} ausente: rode `factory images build --only egress`")


@pytest.fixture(scope="module")
def lan(agent_image):
    docker("network", "rm", LAN, check=False)
    docker("network", "create", "--subnet", "10.239.0.0/24", LAN)
    hosts = {}
    for name, ip in (("orcfactory-test-alvo", "10.239.0.10"), ("orcfactory-test-fora", "10.239.0.20")):
        docker("rm", "-f", name, check=False)
        docker("run", "-d", "--name", name, "--network", LAN, "--ip", ip, "--entrypoint", "python3", agent_image,
               "-m", "http.server", "8080")
        hosts[name] = ip
    yield hosts
    docker("rm", "-f", *hosts, check=False)
    docker("network", "rm", LAN, check=False)


@pytest.fixture
def flow_sandbox(settings, gateway, agent_image, egress_image):
    created = []

    def make(scope: str | None, *, extra_networks: tuple[str, ...] = (), agents=None):
        run_id = f"t-flow-{uuid.uuid4().hex[:8]}"
        sb = sbx.provision_flow(run_id, settings, gateway, image=agent_image,
                                agents=agents or {"alfa": agent("alfa"), "beta": agent("beta", bash="deny")},
                                scope=scope, extra_networks=extra_networks)
        created.append(sb)
        return sb

    yield make
    for sb in created:
        sbx.remove(sb, gateway)


def leftovers(run_id: str) -> list[str]:
    names = docker("ps", "-a", "--format", "{{.Names}}").stdout.split()
    nets = docker("network", "ls", "--format", "{{.Name}}").stdout.split()
    return [n for n in names + nets if run_id in n]


# --- provisionamento (5.2) ---------------------------------------------------------------------------
def test_flow_sandbox_has_one_agent_and_key_per_flow_agent(flow_sandbox, settings, gateway):
    sb = flow_sandbox(None)
    with sb.client() as client:
        agents = {a["name"]: a for a in client.get("/agent").json()}
    assert agents["alfa"]["model"] == {"providerID": "litellm-alfa", "modelID": "mock-model"} or \
        agents["alfa"]["model"]["providerID"] == "litellm-alfa"
    assert agents["beta"]["prompt"] == "Você é beta."
    assert set(sb.info.keys) == {"alfa", "beta"} and sb.info.keys["alfa"] != sb.info.keys["beta"]
    config = (sb.run_dir / sbx.FLOW_CONFIG_FILE).read_text()
    assert all(key not in config for key in sb.info.keys.values())
    assert "sk-" not in json.dumps(json.loads(config))
    assert sorted(p.name for p in sb.workspace.iterdir()) == []  # pasta de trabalho vazia
    run_keys = gateway.run_keys(runs_dir=str(settings.runs_dir.resolve()))[sb.run_id]
    assert sorted(role for role, _ in run_keys) == ["alfa", "beta"]
    assert all(gateway.spend(key).max_budget_usd == 0.05 for key in sb.info.keys.values())  # o orçamento do agente
    inspect = json.loads(docker("inspect", sb.container).stdout)[0]
    assert inspect["Config"]["Image"] == "orcfactory-agent:0.1"  # a imagem declarada no template
    mounts = {m["Destination"]: m["Source"] for m in inspect["Mounts"]}
    assert mounts["/workspace"] == str(sb.run_dir / "workspace") and sb.workspace.parent == sb.run_dir


def test_unpriced_model_is_refused_before_anything(settings, gateway, agent_image, egress_image):
    doc = agent("caro")
    doc.spec.model = "modelo-sem-preco"
    with pytest.raises(sbx.SandboxError, match="modelo sem preço"):
        sbx.provision_flow("t-flow-sem-preco", settings, gateway, image=agent_image, agents={"caro": doc}, scope=None)
    assert leftovers("t-flow-sem-preco") == []


# --- escopo (5.3) ------------------------------------------------------------------------------------
def test_scope_is_enforced_by_the_network(flow_sandbox, lan):
    sb = flow_sandbox(SCOPE, extra_networks=(LAN,))
    plan = egress.load(sb.run_dir)
    assert plan.scope == SCOPE
    assert connect(sb, "10.239.0.10", 8080) == "ok"                  # dentro do escopo
    assert connect(sb, "10.239.0.20", 8080) == "bloqueada"           # fora do escopo
    assert connect(sb, "1.1.1.1", 443) == "bloqueada"                # internet
    assert connect(sb, "10.239.0.1", 22) == "bloqueada"              # a máquina, dentro do CIDR
    for ip in egress.host_ipv4():
        if not ip.startswith("127."):  # 127.0.0.1 dentro do sandbox é o loopback dele, não a máquina
            assert connect(sb, ip, 22) == "bloqueada", ip            # a máquina, por qualquer endereço
    assert connect(sb, plan.egress_ip, 22) == "bloqueada"            # a própria saída
    assert connect(sb, plan.egress_ip, egress.LITELLM_PORT) == "ok"   # o gateway de LLM, pela saída
    # Um processo no netns do sandbox, com as mesmas restrições dele (sem root, sem capacidades), não troca a rota.
    import os

    route = docker("run", "--rm", "--network", f"container:{plan.owner_container}", "--cap-drop", "ALL",
                   "--security-opt", "no-new-privileges", "--user", f"{os.getuid()}:{os.getgid()}", egress.EGRESS_IMAGE,
                   "ip", "route", "replace", "default", "via", plan.subnet.split("/")[0], check=False)
    assert route.returncode != 0 and "Operation not permitted" in route.stderr, route
    table = docker("exec", sb.container, "cat", "/proc/net/route").stdout.splitlines()[1:]
    default = [line.split() for line in table if line.split()[1] == "00000000"]
    gateway_hex = default[0][2]
    gw = ".".join(str(int(gateway_hex[i:i + 2], 16)) for i in (6, 4, 2, 0))
    assert gw == plan.egress_ip
    seen = egress.record(plan)  # o registro da saída: o que passou e o que foi barrado
    assert "10.239.0.10" in seen["contatados"] and "10.239.0.20" not in seen["contatados"]
    assert {"10.239.0.20", "1.1.1.1", "10.239.0.1"} <= set(seen["bloqueados"])


def test_llm_gateway_answers_through_the_egress(flow_sandbox):
    sb = flow_sandbox(None)
    plan = egress.load(sb.run_dir)
    code = ("import urllib.request,sys\n"
            "print(urllib.request.urlopen(sys.argv[1], timeout=5).status)")
    out = docker("exec", sb.container, "python3", "-c", code, f"http://{plan.egress_ip}:4000/health/liveliness", check=False)
    assert out.stdout.strip() == "200", out.stderr


def test_flow_without_scope_reaches_only_the_gateway(flow_sandbox, lan):
    sb = flow_sandbox(None, extra_networks=(LAN,))
    assert connect(sb, "10.239.0.10", 8080) == "bloqueada"
    assert connect(sb, "1.1.1.1", 443) == "bloqueada"


# --- retomada e remoção (5.4) ------------------------------------------------------------------------
def test_lost_egress_is_recreated_with_the_same_scope(flow_sandbox, settings, lan):
    sb = flow_sandbox(SCOPE, extra_networks=(LAN,))
    plan = egress.load(sb.run_dir)
    docker("rm", "-f", plan.egress_container)
    again = sbx.attach(sb.run_id, settings.runs_dir)  # recria a saída, religada também à "LAN"
    assert egress.load(again.run_dir).scope == SCOPE
    assert connect(again, "10.239.0.10", 8080) == "ok"
    sbx.attach(sb.run_id, settings.runs_dir)  # reabrir de novo, como cada tarefa faz, não zera o registro
    assert "10.239.0.10" in egress.record(plan)["contatados"]
    assert connect(again, "10.239.0.20", 8080) == "bloqueada"
    with again.client() as client:
        assert client.get("/agent").status_code == 200


def test_unrecoverable_egress_is_an_error_with_the_cause(flow_sandbox, settings):
    sb = flow_sandbox(None)
    plan = egress.load(sb.run_dir)
    docker("rm", "-f", plan.owner_container)
    with pytest.raises(sbx.SandboxError, match="a saída controlada não pôde ser recriada: .*dono da rede"):
        sbx.attach(sb.run_id, settings.runs_dir)


def test_nothing_is_left_after_removal(settings, gateway, agent_image, egress_image):
    run_id = f"t-flow-{uuid.uuid4().hex[:8]}"
    sb = sbx.provision_flow(run_id, settings, gateway, image=agent_image, agents={"alfa": agent("alfa")}, scope=SCOPE)
    assert len(leftovers(run_id)) == 4  # sandbox, saída, dono do netns e rede interna
    sbx.remove(sb, gateway)
    assert leftovers(run_id) == []
    assert run_id not in gateway.run_keys(runs_dir=str(settings.runs_dir.resolve()))


def test_cleanup_removes_egress_of_finished_runs(settings, gateway, agent_image, egress_image):
    run_id = f"t-flow-{uuid.uuid4().hex[:8]}"
    sbx.provision_flow(run_id, settings, gateway, image=agent_image, agents={"alfa": agent("alfa")}, scope=None)
    sbx.mark_final(settings.runs_dir / run_id, {"run_id": run_id, "estado_final": "concluída"})
    assert run_id in sbx.cleanup(gateway, runs_dir=settings.runs_dir)
    assert leftovers(run_id) == []


# --- contagem e exclusões (5.5) ----------------------------------------------------------------------
def test_cidr_summary_counts_addresses_and_shows_the_machine():
    wide = egress.summary("192.168.0.0/16")
    assert wide["cidr"] == "192.168.0.0/16" and wide["addresses"] == 65_536
    host = next(ip for ip in egress.host_ipv4() if not ip.startswith("127."))
    around = egress.summary(f"{host}/24")
    assert around["addresses"] == 256 and host in around["machine"] and f"{host}/32" in around["excluded_inside"]
