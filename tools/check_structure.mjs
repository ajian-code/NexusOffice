import fs from "node:fs";
import path from "node:path";
import { parse } from "acorn";

const failures = [];
let count = 0;
const imports = new Map();
function visit(node, file) {
  if (
    node?.type === "ImportExpression" &&
    typeof node.source.value === "string"
  )
    addDependency(file, node.source.value);
  if (!node?.type) return;
  if (
    [
      "FunctionDeclaration",
      "FunctionExpression",
      "ArrowFunctionExpression",
    ].includes(node.type)
  ) {
    const length = node.loc.end.line - node.loc.start.line + 1;
    if (length > 80)
      failures.push(
        `${file}:${node.loc.start.line}: function has ${length} lines (maximum 80)`,
      );
  }
  for (const value of Object.values(node))
    if (value && typeof value === "object") {
      for (const child of Array.isArray(value) ? value : [value])
        visit(child, file);
    }
}
function addDependency(file, reference) {
  if (!reference.startsWith(".")) return;
  const dependency = path.resolve(path.dirname(file), reference);
  imports.get(path.resolve(file)).push(dependency);
  if (!fs.existsSync(dependency))
    failures.push(`${file}: missing ${reference}`);
}
function inspect(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      inspect(file);
      continue;
    }
    if (!file.endsWith(".js")) continue;
    count++;
    const source = fs.readFileSync(file, "utf8");
    if (source.trimEnd().split("\n").length > 350)
      failures.push(`${file}: exceeds 350 lines`);
    const tree = parse(source, {
      ecmaVersion: "latest",
      sourceType: "module",
      locations: true,
    });
    imports.set(path.resolve(file), []);
    visit(tree, file);
    for (const node of tree.body)
      if (
        [
          "ImportDeclaration",
          "ExportNamedDeclaration",
          "ExportAllDeclaration",
        ].includes(node.type) &&
        node.source &&
        node.source.value.startsWith(".")
      ) {
        addDependency(file, node.source.value);
      }
  }
}
inspect("static");
inspect("onlyoffice");

const visited = new Set();
function inspectDependencies(file, stack = []) {
  if (stack.includes(file)) {
    failures.push(
      `Circular module dependency: ${[...stack, file].map((f) => path.relative(".", f)).join(" → ")}`,
    );
    return;
  }
  if (visited.has(file)) return;
  visited.add(file);
  for (const dependency of imports.get(file) || [])
    inspectDependencies(dependency, [...stack, file]);
}
inspectDependencies(path.resolve("onlyoffice", "bridge.js"));
for (const entry of ["app.js", "admin.js", "docs.js", "nexus-office.js"])
  inspectDependencies(path.resolve("static", entry));
for (const file of imports.keys())
  if (!visited.has(file))
    failures.push(
      `${path.relative(".", file)}: unreachable from browser entries`,
    );

if (failures.length) {
  console.error(failures.join("\n"));
  process.exitCode = 1;
} else
  console.log(
    `JavaScript structure checked: ${count} modules, files ≤350 lines, functions ≤80 lines.`,
  );
