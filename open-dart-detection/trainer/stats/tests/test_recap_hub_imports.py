"""ocdarts.com's hub image copies recap.py with only x01_metrics and target_metrics beside it
(its Dockerfile). A module-level import of any other trainer module makes the
site fail to start (0.11.47's gate: `from trainer.guest import RESERVED`)."""
import ast
import pathlib

ALLOWED = {"trainer.stats", "trainer.stats.x01_metrics", "trainer.stats.target_metrics"}


def test_recap_imports_only_what_the_hub_image_carries_at_module_level():
    src = (pathlib.Path(__file__).resolve().parents[1] / "recap.py").read_text()
    seen = set()
    for node in ast.parse(src).body:                      # module level only, not function bodies
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("trainer"):
            if node.module == "trainer.stats":
                seen |= {f"trainer.stats.{a.name}" for a in node.names}
            elif node.module is not None:
                seen.add(node.module)
        elif isinstance(node, ast.Import):
            seen |= {a.name for a in node.names if a.name.startswith("trainer")}
    assert seen <= ALLOWED, f"recap.py imports {sorted(seen - ALLOWED)} at module level"
