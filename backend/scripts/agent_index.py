"""Generate the agent index and verify tool ownership docstrings."""

import argparse
from collections import defaultdict
from importlib import import_module
import inspect
from pathlib import Path
import re

from cadenza_backend.agents.runtime.core import AgentCard
from cadenza_backend.tools import registry

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "backend/cadenza_backend/agents"
OUTPUT = ROOT / "docs/agents.md"


def cards():
    for path in sorted(PACKAGE.glob("*/*_card.py")):
        agent = path.parent.name
        if path.stem != f"{agent}_card":
            raise ValueError(f"Card filename does not match its agent package: {path.name}")
        module = import_module(f"cadenza_backend.agents.{agent}.{path.stem}")
        factory = getattr(module, "get_card", None)
        definitions = [factory()] if factory else [
            item for item in vars(module).values() if isinstance(item, AgentCard)]
        if len(definitions) != 1 or definitions[0].agent_id != agent:
            raise ValueError(f"Expected one card with agent ID {agent}")
        client = path.with_name(f"{agent}_client.py")
        if not client.is_file():
            raise ValueError(f"Missing client for {agent}")
        yield definitions[0], path, client


def render():
    rows = list(cards())
    ids = {card.agent_id for card, _, _ in rows}
    users = defaultdict(set)
    lines = [
        "# CADenza agent index", "",
        "Generated from the agent cards. Regenerate with `python backend/scripts/agent_index.py`.",
        "Run the same command with `--check` to verify this file and the tool docstrings.", "",
        "| Agent | Code | Tools | Handoffs |",
        "| --- | --- | --- | --- |",
    ]
    for card, path, client in rows:
        if card.handoffs - ids:
            raise ValueError(f"{card.agent_id} has an unknown handoff destination")
        for tool in card.tools:
            users[tool].add(card.agent_id)
        links = f"[Card](../{path.relative_to(ROOT).as_posix()}) · [Client](../{client.relative_to(ROOT).as_posix()})"
        tools = ", ".join(f"`{tool}`" for tool in card.tools) or "None"
        handoffs = ", ".join(f"`{item}`" for item in sorted(card.handoffs)) or "None"
        lines.append(f"| `{card.agent_id}` | {links} | {tools} | {handoffs} |")
    lines += ["", "## Tool implementations", ""]
    for name, owners in sorted(users.items()):
        tool = registry.get(name)
        docstring = inspect.getdoc(type(tool)) or ""
        documented = re.search(r"Used by: ([a-z_, ]+)\.", docstring)
        if not documented or set(documented[1].split(", ")) != owners:
            raise ValueError(f"Tool {name} has a stale Used by list. Expected: {', '.join(sorted(owners))}")
        path = Path(inspect.getfile(type(tool))).resolve().relative_to(ROOT)
        lines.append(f"- [`{name}`](../{path.as_posix()}) · {', '.join(sorted(owners))}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = render()
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text(encoding="utf-8") != content:
            parser.exit(1, "The agent index is stale. Run python backend/scripts/agent_index.py.\n")
    else:
        OUTPUT.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
