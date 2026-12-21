import assert from "node:assert/strict";
import test from "node:test";
import { installLet, emptyCell } from "../onlyoffice/spreadsheet.js";

const name = value => ({ type: 10, value });
const number = value => ({ type: 0, value });
const mul = { type: 9, b3: 2, Ec: ([a, b]) => a * b };
const letToken = () => ({ type: 8, name: "LET", pk: true });

class Formula {
  constructor(tokens) {
    this.ff = tokens;
    this.ljb = "LET";
  }
  nJ() { return this.Wj; }
  Xnb() { this.committed = this.ff; }
  Uh() {
    const stack = [];
    for (const t of this.ff) {
      if (t.type === 0) stack.push(t.value);
      else if (t.type === 9) stack.push(t.Ec(stack.splice(-t.b3)));
      else if (t.type === 10 && t.Ec) stack.push(t.Ec());
      else return "native";
    }
    this.value = stack.pop();
    this.Xnb();
    return this.value;
  }
}

installLet({ AscCommonExcel: { EF: Formula } });

test("LET binds sequential local names once per evaluation and preserves the original formula", () => {
  const tokens = [
    name("_xlpm.unit"), number(5), name("_xlpm.total"), name("_xlpm.unit"), number(4), mul,
    name("_xlpm.TOTAL"), number(2), mul, 5, letToken(),
  ];
  const formula = new Formula(tokens);
  assert.equal(formula.Uh(), 40);
  assert.equal(formula.committed, tokens);
  assert.equal(formula.value, 40);
  tokens[1] = number(6);
  assert.equal(formula.Uh(), 48);
  assert.equal(formula.ff, tokens);
});

test("LET resolves mixed prefixes after editing an imported Excel formula", () => {
  const expr = [name("_xlpm.cost"), number(4), name("COST"), number(2), mul, 3, letToken()];
  assert.equal(new Formula(expr).Uh(), 8);
  const duplicate = [name("_xlpm.cost"), number(4), name("COST"), number(5), name("cost"), 5, letToken()];
  assert.equal(new Formula(duplicate).Uh(), "native");
});

test("nested LET can read and shadow the outer name without leaking it", () => {
  const x = () => name("_xlpm.x");
  const inner = [x(), x(), number(3), mul, x(), 3, letToken()];
  const tokens = [x(), number(2), ...inner, x(), mul, 3, letToken(), number(4), mul];
  assert.equal(new Formula(tokens).Uh(), 48);
  const bound = [name("cost"), x(), number(6), x(), 3, letToken(), name("cost"), 3, letToken()];
  assert.equal(new Formula(bound).Uh(), 6);
  assert.equal(new Formula([...bound, ...bound, mul]).Uh(), 36);
});

test("other functions or invalid LET expressions retain the native evaluation path", () => {
  const tokens = [name("_xlpm.v"), number(2), name("_xlpm.v"), 3, letToken()];
  const normal = new Formula(tokens);
  normal.ljb = null;
  assert.equal(normal.Uh(), "native");
  for (const invalid of [
    [...tokens.slice(0, 3), 4, letToken()],
    [name("_xlpm.v"), number(2), ...tokens.slice(0, 3), 5, letToken()],
  ]) assert.equal(new Formula(invalid).Uh(), "native");
});

test("LET stores Excel prefixes only on bound names once", () => {
  const arg = name("cost"), ref = name("COST");
  const fn = { ...letToken(), pk: false };
  const formula = new Formula([arg, number(4), ref, number(2), mul, 3, fn]);
  formula.Wj = "LET(cost,4,COST*2)";
  formula.nJ = () => [fn.pk, arg.value, ref.value].join(",");
  assert.equal(formula.Uh(), 8);
  assert.equal(formula.Wj, "true,_xlpm.cost,_xlpm.COST");
  assert.equal(formula.Uh(), 8);
  assert.equal(arg.value, "_xlpm.cost");
});

test("empty Delete skips only an empty single cell outside edit mode", () => {
  const range = { ka: 1, sa: 1, r1: 0, r2: 0 };
  let empty = true;
  const view = {
    model: { Xd: { yj: () => range, UAa: () => true } },
    JN: () => ({ nX: () => empty }),
  };
  const api = {
    isCellEdited: false,
    za: { lc: () => view },
    asc_getCellInfo: () => ({
      asc_getSelectionType: () => 1, asc_getMerge: () => -1, asc_getHyperlink: () => null,
    }),
  };
  const check = () => emptyCell(api, { RangeCells: 1 });
  assert.equal(check(), true);
  empty = false;
  assert.equal(check(), false);
  empty = true;
  range.r2 = 3;
  assert.equal(check(), false);
  range.r2 = 0;
  api.isCellEdited = true;
  assert.equal(check(), false);
  api.isCellEdited = false;
  view.n8 = true;
  assert.equal(check(), false);
});
