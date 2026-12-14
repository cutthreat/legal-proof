"""Finite, typed counterexample search. No eval, code execution or network."""
from __future__ import annotations

import argparse
import ast
import itertools
import json
import keyword
import math
import sys
from pathlib import Path


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def unique(pairs):
    obj = {}
    for k, v in pairs:
        require(k not in obj, f"Повтор ключа {k}")
        obj[k] = v
    return obj


def expression(src, types):
    require(type(src) is str and 0 < len(src) <= 1024, "Нужно короткое выражение")
    node = ast.parse(src, mode="eval").body
    require(sum(1 for _ in ast.walk(node)) <= 128, "Разбейте выражение")

    def build(n):
        if isinstance(n, ast.Name):
            require(n.id in types, "Неизвестное имя " + n.id)
            return types[n.id], lambda row: row[n.id]
        if isinstance(n, ast.Constant) and type(n.value) in (str, int, bool):
            return type(n.value), lambda row: n.value
        if isinstance(n, ast.UnaryOp):
            kind, f = build(n.operand)
            if isinstance(n.op, ast.Not) and kind is bool:
                return bool, lambda row: not f(row)
            if isinstance(n.op, ast.USub) and kind is int:
                return int, lambda row: -f(row)
        if isinstance(n, ast.BoolOp):
            parts = [build(v) for v in n.values]
            require(all(k is bool for k, _ in parts), "and/or требуют логических значений")
            op = all if isinstance(n.op, ast.And) else any
            return bool, lambda row: op(f(row) for _, f in parts)
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            t1, a = build(n.left)
            t2, b = build(n.comparators[0])
            require(t1 is t2, "Разные типы в сравнении")
            import operator
            ops = {ast.Eq: operator.eq, ast.NotEq: operator.ne}
            if t1 is int:
                ops.update({ast.Lt: operator.lt, ast.LtE: operator.le,
                            ast.Gt: operator.gt, ast.GtE: operator.ge})
            op = ops.get(type(n.ops[0]))
            require(op is not None, "Неподдерживаемое сравнение")
            return bool, lambda row: op(a(row), b(row))
        raise ValueError("Недопустимая операция в " + src)

    kind, fn = build(node)
    require(kind is bool, "Выражение должно давать True или False")
    return fn


def analyze(data):
    allowed = {"domain", "assume", "rules", "checks"}
    require(isinstance(data, dict) and set(data) <= allowed, "Проверьте поля входа")
    domain, rules = data.get("domain"), data.get("rules", {})
    assume, checks = data.get("assume", []), data.get("checks")
    require(isinstance(domain, dict) and 1 <= len(domain) <= 32, "Нужен domain из 1–32 переменных")
    require(isinstance(assume, list) and len(assume) <= 64, "Проверьте assume")
    require(isinstance(rules, dict) and len(rules) <= 64, "Проверьте rules")
    require(isinstance(checks, dict) and 1 <= len(checks) <= 64, "Нужны checks")
    types = {}

    def name(k):
        require(k.isascii() and k.isidentifier() and not keyword.iskeyword(k)
                and k not in types, "Недопустимое или повторное имя " + k)

    for k, vals in domain.items():
        name(k)
        require(isinstance(vals, list) and vals, "Пустая область " + k)
        kind = type(vals[0])
        require(kind in (int, bool, str) and all(type(v) is kind for v in vals)
                and len(vals) == len(set(vals)), "Задайте разные значения одного типа для " + k)
        types[k] = kind
    size = math.prod(map(len, domain.values()))
    require(size <= 200000, f"Слишком много комбинаций ({size}), разбейте модель")
    derived = {}
    for k, src in rules.items():
        name(k)
        derived[k] = expression(src, types)
        types[k] = bool
    filters = [expression(s, types) for s in assume]
    tests = {k: expression(s, types) for k, s in checks.items()}
    counts = {k: 0 for k in rules}
    report = {k: {"failures": 0, "first_counterexample": None} for k in tests}
    n = 0
    for vals in itertools.product(*domain.values()):
        row = dict(zip(domain, vals))
        for k, fn in derived.items():
            row[k] = fn(row)
        if not all(f(row) for f in filters):
            continue
        n += 1
        for k in counts:
            counts[k] += int(row[k])
        for k, fn in tests.items():
            if not fn(row):
                record = report[k]
                if not record["failures"]:
                    record["first_counterexample"] = row
                record["failures"] += 1
    require(n, "Ограничения исключили все варианты. Результат не доказан")
    return {"enumerated": size, "admissible": n, "rule_true_counts": counts,
            "unreachable": [k for k in counts if not counts[k]], "checks": report,
            "scope": "Только перечисленные значения и заданная формализация"}


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("model", type=Path)
    args = ap.parse_args()
    try:
        require(args.model.stat().st_size <= 1024 * 1024, "Слишком большой вход")
        result = analyze(json.loads(args.model.read_text(encoding="utf-8-sig"), object_pairs_hook=unique))
        print(json.dumps(result, ensure_ascii=(sys.platform == "win32" and not sys.stdout.isatty()), indent=2))
        return int(any(c["failures"] for c in result["checks"].values()))
    except (OSError, ValueError, SyntaxError, RecursionError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=(sys.platform == "win32" and not sys.stdout.isatty())), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
