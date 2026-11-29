#!/usr/bin/env python3
"""Minimal JSON-Schema checker for graph_schema.json.

Dependency-free subset sufficient for this schema: $ref, type, required,
properties, enum, const, minItems/maxItems, prefixItems/items, pattern,
minLength, minimum/maximum, oneOf, format=date-time.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common


def resolve_ref(ref: str, root: dict) -> dict:
    if not ref.startswith("#/"):
        raise ValueError(f"unsupported $ref {ref}")
    node = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def type_ok(value, t: str) -> bool:
    if t == "null":
        return value is None
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    return True


def validate(value, schema: dict, root: dict, path: str = "$") -> list[str]:
    errs = []
    if "$ref" in schema:
        return validate(value, resolve_ref(schema["$ref"], root), root, path)

    if "oneOf" in schema:
        ok = 0
        sub_errs = []
        for opt in schema["oneOf"]:
            e = validate(value, opt, root, path)
            if not e:
                ok += 1
            else:
                sub_errs.append(e)
        if ok != 1:
            errs.append(f"{path}: oneOf matched {ok} branches")
        return errs

    if "const" in schema and value != schema["const"]:
        errs.append(f"{path}: expected const {schema['const']!r}, got {value!r}")
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in enum {schema['enum']}")

    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(type_ok(value, x) for x in types):
            errs.append(f"{path}: type {type(value).__name__} not in {types}")
            return errs

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: does not match {schema['pattern']}")
        if schema.get("format") == "date-time" and not re.match(r"^\d{4}-\d{2}-\d{2}T", value):
            errs.append(f"{path}: not a date-time")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: above maximum {schema['maximum']}")

    if isinstance(value, dict):
        for req in schema.get("required", []):
            if req not in value:
                errs.append(f"{path}: missing required {req!r}")
        props = schema.get("properties", {})
        for k, v in value.items():
            if k in props:
                errs.extend(validate(v, props[k], root, f"{path}.{k}"))
        add = schema.get("additionalProperties")
        if add is False:
            for k in value:
                if k not in props:
                    errs.append(f"{path}: additional property {k!r} not allowed")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: fewer than minItems {schema['minItems']}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: more than maxItems {schema['maxItems']}")
        prefix = schema.get("prefixItems", [])
        for i, sub in enumerate(prefix):
            if i < len(value):
                errs.extend(validate(value[i], sub, root, f"{path}[{i}]"))
        items = schema.get("items")
        if items:
            for i in range(len(prefix), len(value)):
                errs.extend(validate(value[i], items, root, f"{path}[{i}]"))

    return errs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--schema", required=True)
    ap.add_argument("--graph", required=True)
    args = ap.parse_args()
    schema = common.load_json(args.schema)
    graph = common.load_json(args.graph)
    errors = validate(graph, schema, schema)
    if errors:
        print(f"{len(errors)} schema errors:")
        for e in errors[:50]:
            print(" -", e)
        raise SystemExit(1)
    print(f"schema OK: {args.graph}")


if __name__ == "__main__":
    main()
