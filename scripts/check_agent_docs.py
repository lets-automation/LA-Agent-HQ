"""Keeps the agent instructions small and connected (idea from Keld's `just agent-context`).

Checks: CLAUDE.md stays under its byte budget, routed playbooks stay under theirs, every local link in the agent
files points to a file that exists, and learnings entries keep the one-line format. Exit 1 with the reason on failure.
Run: python scripts/check_agent_docs.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUDGETS = {  # bytes; raise only with a reason in the same change
    "CLAUDE.md": 16_384,
    "AGENTS.md": 1_024,
    "docs/agents/workflow.md": 8_192,
    "docs/agents/testing.md": 6_144,
    "docs/agents/architecture.md": 20_480,
}
EVIDENCE = ["docs/agents/history.md", "docs/agents/learnings.md"]  # searched, never loaded whole: no budget
LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
LEARNING = re.compile(r"^- \d{4}-\d{2}-\d{2} \[[a-z0-9]+(?:/[a-z0-9]+)?\] .+\(evidence: .+\)$")


def main() -> int:
    problems: list[str] = []
    for rel, cap in BUDGETS.items():
        path = ROOT / rel
        if not path.exists():
            problems.append(f"{rel}: missing")
            continue
        size = len(path.read_bytes())
        if size > cap:
            problems.append(f"{rel}: {size} bytes > budget {cap}. Move detail into a routed file instead of growing it.")
    for rel in [*BUDGETS, *EVIDENCE]:
        path = ROOT / rel
        if not path.exists():
            problems.append(f"{rel}: missing")
            continue
        for target in LINK.findall(path.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            if not (path.parent / target).resolve().exists():
                problems.append(f"{rel}: broken link -> {target}")
    log = (ROOT / "docs/agents/learnings.md").read_text(encoding="utf-8").split("## Log", 1)[-1]
    for line in log.splitlines():
        if line.startswith("- ") and not LEARNING.match(line):
            problems.append(f"learnings.md: bad entry format: {line[:80]}")
    for p in problems:
        print("FAIL", p)
    if not problems:
        sizes = ", ".join(f"{k} {len((ROOT / k).read_bytes())}B" for k in BUDGETS)
        print(f"agent docs OK ({sizes})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
