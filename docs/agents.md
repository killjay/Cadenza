# CADenza agent index

Generated from the agent cards. Regenerate with `python backend/scripts/agent_index.py`.
Run the same command with `--check` to verify this file and the tool docstrings.

| Agent | Code | Tools | Handoffs |
| --- | --- | --- | --- |
| `architect` | [Card](../backend/cadenza_backend/agents/architect/architect_card.py) · [Client](../backend/cadenza_backend/agents/architect/architect_client.py) | None | `assembler`, `draftsman`, `librarian`, `machinist`, `multipart_planner`, `part_creator` |
| `assembler` | [Card](../backend/cadenza_backend/agents/assembler/assembler_card.py) · [Client](../backend/cadenza_backend/agents/assembler/assembler_client.py) | None | None |
| `assembly_editor` | [Card](../backend/cadenza_backend/agents/assembly_editor/assembly_editor_card.py) · [Client](../backend/cadenza_backend/agents/assembly_editor/assembly_editor_client.py) | None | None |
| `chamfer_editor` | [Card](../backend/cadenza_backend/agents/chamfer_editor/chamfer_editor_card.py) · [Client](../backend/cadenza_backend/agents/chamfer_editor/chamfer_editor_client.py) | None | None |
| `draftsman` | [Card](../backend/cadenza_backend/agents/draftsman/draftsman_card.py) · [Client](../backend/cadenza_backend/agents/draftsman/draftsman_client.py) | `lookup_hardware_dimensions`, `math_sandbox` | None |
| `edge_editor` | [Card](../backend/cadenza_backend/agents/edge_editor/edge_editor_card.py) · [Client](../backend/cadenza_backend/agents/edge_editor/edge_editor_client.py) | None | None |
| `feature_editor` | [Card](../backend/cadenza_backend/agents/feature_editor/feature_editor_card.py) · [Client](../backend/cadenza_backend/agents/feature_editor/feature_editor_client.py) | None | `multipart_planner`, `part_creator` |
| `floor_hole_editor` | [Card](../backend/cadenza_backend/agents/floor_hole_editor/floor_hole_editor_card.py) · [Client](../backend/cadenza_backend/agents/floor_hole_editor/floor_hole_editor_client.py) | None | None |
| `hollow_editor` | [Card](../backend/cadenza_backend/agents/hollow_editor/hollow_editor_card.py) · [Client](../backend/cadenza_backend/agents/hollow_editor/hollow_editor_client.py) | None | None |
| `librarian` | [Card](../backend/cadenza_backend/agents/librarian/librarian_card.py) · [Client](../backend/cadenza_backend/agents/librarian/librarian_client.py) | None | `assembler` |
| `machinist` | [Card](../backend/cadenza_backend/agents/machinist/machinist_card.py) · [Client](../backend/cadenza_backend/agents/machinist/machinist_client.py) | `lookup_hardware_dimensions`, `math_sandbox`, `geometry_probe` | None |
| `mounting_post_editor` | [Card](../backend/cadenza_backend/agents/mounting_post_editor/mounting_post_editor_card.py) · [Client](../backend/cadenza_backend/agents/mounting_post_editor/mounting_post_editor_client.py) | None | None |
| `multipart_planner` | [Card](../backend/cadenza_backend/agents/multipart_planner/multipart_planner_card.py) · [Client](../backend/cadenza_backend/agents/multipart_planner/multipart_planner_client.py) | None | None |
| `part_creator` | [Card](../backend/cadenza_backend/agents/part_creator/part_creator_card.py) · [Client](../backend/cadenza_backend/agents/part_creator/part_creator_client.py) | None | None |
| `post_bore_editor` | [Card](../backend/cadenza_backend/agents/post_bore_editor/post_bore_editor_card.py) · [Client](../backend/cadenza_backend/agents/post_bore_editor/post_bore_editor_client.py) | None | None |
| `sketch_editor` | [Card](../backend/cadenza_backend/agents/sketch_editor/sketch_editor_card.py) · [Client](../backend/cadenza_backend/agents/sketch_editor/sketch_editor_client.py) | None | None |

## Tool implementations

- [`geometry_probe`](../backend/cadenza_backend/tools/probe.py) · machinist
- [`lookup_hardware_dimensions`](../backend/cadenza_backend/tools/hardware.py) · draftsman, machinist
- [`math_sandbox`](../backend/cadenza_backend/tools/sandbox.py) · draftsman, machinist
