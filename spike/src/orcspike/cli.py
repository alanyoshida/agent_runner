"""Linha de comando do spike: `orcspike run`, `orcspike cleanup`."""

from __future__ import annotations

import argparse
import sys
from functools import partial
from pathlib import Path

from orcspike.config import FIXTURES_DIR, MODEL_ALIAS, RUNS_DIR, Settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orcspike",
        description="Spike: um agente OpenCode headless leva um item de roadmap de propose a apply.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="executa um item de roadmap (propose -> apply) num sandbox novo")
    run.add_argument("--item", type=Path, default=FIXTURES_DIR / "item.md", help="arquivo do item (padrão: fixtures/item.md)")
    run.add_argument(
        "--mode", choices=["auto", "interactive"], default="auto",
        help="auto: perguntas recebem a instrução fixa (sem humano); interactive: você responde no terminal",
    )
    run.add_argument("--runs", type=int, default=1, help="quantas execuções do mesmo item, cada uma em sandbox novo")
    run.add_argument("--model", default=MODEL_ALIAS, help=f"alias do modelo no LiteLLM (padrão: {MODEL_ALIAS}; mock-model não gasta tokens)")
    run.add_argument("--runs-dir", type=Path, default=RUNS_DIR, help="onde gravar workspaces, eventos e relatórios")

    clean = sub.add_parser("cleanup", help="remove sandboxes e revoga chaves de execuções que não estão mais ativas")
    clean.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "cleanup":
        from orcspike import sandbox as sbx
        from orcspike.gateway import Gateway

        settings = Settings.load()
        with Gateway(settings.litellm_url, settings.litellm_master_key) as gw:
            cleaned = sbx.cleanup_orphans(gw, runs_dir=args.runs_dir)
        print(f"limpos: {', '.join(cleaned) if cleaned else 'nenhum'}")
        return 0

    from orcspike.item import ItemError, load_item
    from orcspike.run import execute_run, run_many
    from orcspike.session import auto_answerer, interactive_answerer

    try:
        item = load_item(args.item)
    except (ItemError, OSError) as exc:
        print(f"erro: item inválido: {exc}", file=sys.stderr)
        return 2
    if args.runs < 1:
        print("erro: --runs precisa ser pelo menos 1", file=sys.stderr)
        return 2

    settings = Settings.load()
    answerer = auto_answerer if args.mode == "auto" else interactive_answerer
    executor = partial(execute_run, settings=settings, mode=args.mode, answerer=answerer, model=args.model)

    if args.runs == 1:
        report = executor(item, runs_dir=args.runs_dir)
        print(f"{report.final}: {args.runs_dir / report.run_id / 'report.md'}")
        return 0 if report.success else 1

    _, summary, batch_dir = run_many(item, args.runs, executor=executor, runs_dir=args.runs_dir)
    print(f"{summary['successes']}/{summary['runs']} bem-sucedidas: {batch_dir / 'summary.md'}")
    return 0 if summary["successes"] == summary["runs"] else 1


if __name__ == "__main__":
    sys.exit(main())
