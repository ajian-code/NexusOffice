"""Enforce source size and import direction without inspecting generated dependency files."""

import ast
from pathlib import Path


def inspect_file(path):
    source = path.read_text()
    errors = []
    if len(source.splitlines()) > 350:
        errors.append(f"{path}: exceeds 350 lines")
    if path.suffix != ".py":
        return errors
    tree = ast.parse(source)
    maximum = 120 if "tests" in path.parts else 80
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            size = node.end_lineno - node.lineno + 1
            if size > maximum:
                errors.append(
                    f"{path}:{node.lineno}: {node.name} has {size} lines (maximum {maximum})"
                )
    return errors


def runtime_imports(tree, package):
    """Include deferred imports, but not imports used only by type checkers."""
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.If) and ast.unparse(node.test) in {
            "TYPE_CHECKING",
            "typing.TYPE_CHECKING",
        }:
            for statement in node.orelse:
                yield from runtime_imports(ast.Module(body=[statement]), package)
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1] + ([base] if base else []))
            yield base
            yield from (f"{base}.{alias.name}" for alias in node.names)
        else:
            yield from runtime_imports(node, package)


def inspect_dependencies(sources):
    graph = {}
    errors = []
    for module, source in sources.items():
        package = module.rpartition(".")[0]
        graph[module] = {
            dependency
            for dependency in runtime_imports(ast.parse(source), package)
            if dependency in sources
        }
        for dependency in sorted(graph[module]):
            if dependency.startswith("nexus.routes.") and module != "nexus.application.factory":
                errors.append(f"{module}: must not import route module {dependency}")
            if module.startswith("nexus.") and module.count(".") == 1:
                if dependency.startswith(
                    ("nexus.services.", "nexus.routes.", "nexus.application.")
                ):
                    errors.append(f"{module}: core module must not depend on {dependency}")
    visited = set()

    def visit(module, stack):
        if module in stack:
            errors.append("Circular Python dependency: " + " → ".join((*stack, module)))
            return
        if module in visited:
            return
        visited.add(module)
        for dependency in sorted(graph[module]):
            visit(dependency, (*stack, module))

    for module in graph:
        visit(module, ())
    return errors


def main():
    files = [Path("app.py")]
    for directory in ("nexus", "tests", "templates", "static", "tools"):
        files.extend(
            path for path in Path(directory).rglob("*") if path.suffix in {".py", ".css", ".html"}
        )
    failures = [error for path in files for error in inspect_file(path)]
    modules = {
        ".".join(path.with_suffix("").parts): path.read_text()
        for path in files
        if path.suffix == ".py" and path.parts[0] == "nexus" and path.name != "__init__.py"
    }
    failures.extend(inspect_dependencies(modules))
    if failures:
        raise SystemExit("\n".join(failures))
    print(
        f"Source structure checked: {len(files)} files; business functions ≤80 lines; "
        f"{len(modules)} Python modules checked for cycles and layer boundaries."
    )


if __name__ == "__main__":
    main()
