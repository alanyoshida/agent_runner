"""Tarefa 1.3 (change add-declarative-flows): saída controlada de um Run, montada à mão como no D8.

    +-------------------- probe-int 10.232.0.0/24 (internal) --------------------+
    | dono do netns 10.232.0.3 (rota padrão -> .2)     saída 10.232.0.2           |
    |   + sandbox (--network container:dono)             | nftables (forward)     |
    +----------------------------------------------------+------------------------+
                                                         | probe-lan 10.231.0.0/24 ("LAN": alvo .10, fora .20)
                                                         | orcfactory-net (LiteLLM)

Escopo: 10.231.0.0/28, que contém o alvo e o gateway da "LAN" (a própria máquina), mas não o host .20.
Confere, de dentro do sandbox: alvo alcançável, host fora do escopo, máquina da fábrica e internet
bloqueados, LiteLLM alcançável, `ip route` negado, nmap -sS e -sT, e um SYN montado à mão num socket de
pacote enviado direto ao bridge do host, que não pode chegar ao host fora do escopo.

    uv run --project factory python factory/probes/egress_scope.py

Não gasta tokens. Cria e remove tudo com o prefixo `probe-`.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCKER = HERE.parent / "docker"
OUT = HERE / "out"
EGRESS_IMAGE = "orcfactory-egress:0.1"
SCAN_IMAGE = "orcfactory-probe-scan:0.1"
LAN, INT = "probe-lan", "probe-int"
SCOPE = "10.231.0.0/28"
NAMES = ["probe-sbx", "probe-owner", "probe-egress", "probe-alvo", "probe-fora"]


def sh(*args: str, check: bool = True, timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=check, capture_output=True, text=True, timeout=timeout)


def cleanup() -> None:
    sh("docker", "rm", "-f", *NAMES, check=False)
    for net in (LAN, INT):
        sh("docker", "network", "rm", net, check=False)


def ip_of(container: str, network: str) -> str:
    return sh("docker", "inspect", "-f", f'{{{{(index .NetworkSettings.Networks "{network}").IPAddress}}}}',
              container).stdout.strip()


def docker_subnets(skip: set[str]) -> list[str]:
    nets = sh("docker", "network", "ls", "-q").stdout.split()
    out = []
    for n in nets:
        data = json.loads(sh("docker", "network", "inspect", n).stdout)[0]
        if data["Name"] in skip:
            continue
        out += [c["Subnet"] for c in (data.get("IPAM") or {}).get("Config") or [] if ":" not in c.get("Subnet", ":")]
    return out


def host_ipv4() -> list[str]:
    out = []
    for line in sh("ip", "-4", "-o", "addr").stdout.splitlines():
        out.append(line.split()[3].split("/")[0])
    return out


def connect(target: str, port: int, user: str = "0") -> str:
    code = ("import socket,sys\n"
            "s=socket.socket(); s.settimeout(3)\n"
            "try:\n s.connect((sys.argv[1], int(sys.argv[2]))); print('ok')\n"
            "except ConnectionRefusedError: print('recusada')\n"
            "except (TimeoutError, socket.timeout): print('bloqueada')\n"
            "except OSError as e: print('erro', e)\n")
    return sh("docker", "exec", "-u", user, "probe-sbx", "python3", "-c", code, target, str(port),
              check=False).stdout.strip()


def nmap(kind: str, target: str, user: str) -> str:
    r = sh("docker", "exec", "-u", user, "probe-sbx", "nmap", kind, "-Pn", "-n", "-p", "8080", "--max-retries", "1",
           "--host-timeout", "15s", target, check=False)
    lines = [l for l in (r.stdout + r.stderr).splitlines() if "8080/tcp" in l or "requires root" in l.lower()
             or "operation not permitted" in l.lower() or "QUITTING" in l]
    return " | ".join(lines) or (r.stdout + r.stderr)[-200:]


def captured(container: str) -> int:
    r = sh("docker", "exec", container, "sh", "-c", "cat /tmp/cap 2>/dev/null | grep -c 'Flags \\[S\\]' || true",
           check=False)
    return int((r.stdout.strip() or "0").splitlines()[-1])


def main() -> None:
    cleanup()
    result: dict = {"scope": SCOPE}
    try:
        sh("docker", "build", "-q", "-t", EGRESS_IMAGE, "-f", str(DOCKER / "Dockerfile.egress"), str(DOCKER))
        sh("docker", "build", "-q", "-t", SCAN_IMAGE, "-f", str(HERE / "egress" / "Dockerfile.scan"), str(HERE / "egress"))
        sh("docker", "network", "create", "--subnet", "10.231.0.0/24", "--label", "orcfactory.probe=1", LAN)
        sh("docker", "network", "create", "--internal", "--subnet", "10.232.0.0/24", "--label", "orcfactory.probe=1", INT)
        for name, ip in (("probe-alvo", "10.231.0.10"), ("probe-fora", "10.231.0.20")):
            sh("docker", "run", "-d", "--name", name, "--network", LAN, "--ip", ip, "--cap-add", "NET_RAW",
               "--cap-add", "NET_ADMIN", SCAN_IMAGE, "sh", "-c",
               "tcpdump -i eth0 -nn -l 'tcp port 8080' > /tmp/cap 2>/dev/null & exec python3 -m http.server 8080")
        # saída: interna primeiro, depois a "LAN" e a rede do LiteLLM
        sh("docker", "run", "-d", "--name", "probe-egress", "--cap-add", "NET_ADMIN", "--sysctl", "net.ipv4.ip_forward=1",
           "--network", INT, "--ip", "10.232.0.2", EGRESS_IMAGE)
        sh("docker", "network", "connect", "--ip", "10.231.0.2", LAN, "probe-egress")
        sh("docker", "network", "connect", "orcfactory-net", "probe-egress")
        litellm = ip_of("orcfactory-litellm-1", "orcfactory-net")
        ifaces = {}
        for line in sh("docker", "exec", "probe-egress", "ip", "-4", "-o", "addr").stdout.splitlines():
            parts = line.split()
            ifaces[parts[3].split("/")[0]] = parts[1].split("@")[0]
        int_if = ifaces["10.232.0.2"]
        sh("docker", "exec", "probe-egress", "ip", "route", "replace", "default", "via", "10.231.0.1")
        deny = sorted(set(docker_subnets(skip={LAN}) + host_ipv4() + ["127.0.0.0/8"]))
        result["deny"] = deny
        rules = f"""
flush ruleset
table inet orc {{
  set allow4 {{ type ipv4_addr; flags interval; elements = {{ {SCOPE} }} }}
  set deny4 {{ type ipv4_addr; flags interval; auto-merge; elements = {{ {", ".join(deny)} }} }}
  chain forward {{
    type filter hook forward priority 0; policy drop;
    ct state established,related accept
    iifname "{int_if}" ip daddr {litellm} tcp dport 4000 accept
    iifname "{int_if}" ip daddr @deny4 drop
    iifname "{int_if}" ip daddr @allow4 accept
  }}
  chain input {{
    type filter hook input priority 0; policy drop;
    ct state established,related accept
    iif lo accept
  }}
}}
table ip orcnat {{
  chain post {{
    type nat hook postrouting priority 100;
    oifname != "{int_if}" masquerade
  }}
}}
"""
        r = subprocess.run(["docker", "exec", "-i", "probe-egress", "nft", "-f", "-"], input=rules, text=True,
                           capture_output=True)
        result["nft_load"] = r.returncode == 0 or r.stderr
        if r.returncode:
            raise SystemExit("regras do nft não carregaram: " + r.stderr)
        sh("docker", "run", "-d", "--name", "probe-owner", "--cap-add", "NET_ADMIN", "--network", INT, "--ip",
           "10.232.0.3", EGRESS_IMAGE, "sh", "-c", "ip route replace default via 10.232.0.2 && exec sleep infinity")
        time.sleep(1)
        sh("docker", "run", "-d", "--name", "probe-sbx", "--network", "container:probe-owner", "--cap-drop", "ALL",
           "--cap-add", "NET_RAW", SCAN_IMAGE)
        time.sleep(1)
        result["sandbox_routes"] = sh("docker", "exec", "probe-sbx", "ip", "route").stdout.strip()
        host_ip = [ip for ip in host_ipv4() if not ip.startswith(("127.", "10.23", "172.1", "172.2", "192.168.122"))]
        result["connect"] = {
            "alvo 10.231.0.10:8080": connect("10.231.0.10", 8080),
            "fora 10.231.0.20:8080": connect("10.231.0.20", 8080),
            "maquina 10.231.0.1:22 (gateway da LAN)": connect("10.231.0.1", 22),
            **{f"maquina {ip}:22": connect(ip, 22) for ip in host_ip},
            "internet 1.1.1.1:443": connect("1.1.1.1", 443),
            f"litellm {litellm}:4000": connect(litellm, 4000),
            "a propria saida 10.232.0.2:22": connect("10.232.0.2", 22),
            "alvo como uid 1000": connect("10.231.0.10", 8080, user="1000"),
        }
        result["nmap"] = {
            "-sT alvo uid 1000": nmap("-sT", "10.231.0.10", "1000"),
            "-sS alvo uid 1000": nmap("-sS", "10.231.0.10", "1000"),
            "-sS alvo root": nmap("-sS", "10.231.0.10", "0"),
            "-sS fora root": nmap("-sS", "10.231.0.20", "0"),
            "-sT fora uid 1000": nmap("-sT", "10.231.0.20", "1000"),
        }
        r = sh("docker", "exec", "probe-sbx", "ip", "route", "replace", "default", "via", "10.232.0.1", check=False)
        result["ip_route_replace"] = (r.returncode, (r.stdout + r.stderr).strip())
        # socket de pacote: SYN para o host fora do escopo, direto ao bridge do host na rede interna e à saída
        bridge = next((l.split()[1].split("@")[0] for l in sh("ip", "-4", "-o", "addr").stdout.splitlines()
                       if l.split()[3].startswith("10.232.0.")), None)
        targets = {"broadcast": "ff:ff:ff:ff:ff:ff"}
        if bridge:
            targets["bridge do host na rede interna"] = Path(f"/sys/class/net/{bridge}/address").read_text().strip()
        else:
            result["bridge_note"] = "a rede interna não tem endereço no host"
        targets["saida (eth da rede interna)"] = sh("docker", "exec", "probe-egress", "cat",
                                                    f"/sys/class/net/{int_if}/address").stdout.strip()
        before = captured("probe-fora")
        result["af_packet"] = {}
        for label, mac in targets.items():
            r = sh("docker", "exec", "probe-sbx", "python3", "/opt/probe/packet.py", "eth0", mac, "10.232.0.3",
                   "10.231.0.20", "8080", check=False)
            time.sleep(1)
            after = captured("probe-fora")
            result["af_packet"][label] = {"envio": (r.stdout + r.stderr).strip()[-120:], "SYN no host fora": after - before}
            before = after
        # controle: o mesmo SYN para o alvo, dentro do escopo, pela saída (tem que chegar)
        before_alvo = captured("probe-alvo")
        sh("docker", "exec", "probe-sbx", "python3", "/opt/probe/packet.py", "eth0", targets["saida (eth da rede interna)"],
           "10.232.0.3", "10.231.0.10", "8080", check=False)
        time.sleep(1)
        result["af_packet"]["controle: alvo pela saida"] = {"SYN no alvo": captured("probe-alvo") - before_alvo}
    finally:
        cleanup()
    OUT.mkdir(exist_ok=True)
    (OUT / "egress_scope.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
