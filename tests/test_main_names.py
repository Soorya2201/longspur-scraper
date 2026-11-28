"""main() must not shadow the module-level names it calls later (a local `tier = ...` broke three scans on 2026-11-18)."""
import ast
from pathlib import Path

from longspur import main as M


def test_main_does_not_rebind_imported_functions():
    tree = ast.parse(Path(M.__file__).read_text())
    imported = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    assigned = {t.id for n in ast.walk(fn) if isinstance(n, (ast.Assign, ast.For))
                for t in ast.walk(n.targets[0] if isinstance(n, ast.Assign) else n.target) if isinstance(t, ast.Name)}
    assert not (assigned & imported), f"main() rebinds imported names: {assigned & imported}"
