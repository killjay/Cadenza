from pathlib import Path
import runpy


def test_agent_index_matches_cards_and_documented_tool_owners():
    root = Path(__file__).resolve().parents[2]
    index = runpy.run_path(str(root / "backend/scripts/agent_index.py"))
    assert index["OUTPUT"].read_text(encoding="utf-8") == index["render"]()
