"""Keep the purpose of every test visible in the source and test reports."""

import ast
from pathlib import Path


def _undocumented_tests(root: Path) -> list[str]:
    """List each test function below ``root`` that has no docstring."""
    missing = []

    for folder in ("tests", "benchmarks"):
        for path in sorted((root / folder).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

            for node in ast.walk(tree):
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name.startswith("test_")
                    and not (ast.get_docstring(node) or "").strip()
                ):
                    missing.append(f"{path.relative_to(root)}:{node.lineno} {node.name}")

    return missing


def test_each_test_explains_its_purpose() -> None:
    """Identify tests missing a summary, including benchmark and parametrized cases."""
    root = Path(__file__).resolve().parents[1]
    missing = _undocumented_tests(root)

    assert not missing, "Explain what each test protects:\n" + "\n".join(missing)
