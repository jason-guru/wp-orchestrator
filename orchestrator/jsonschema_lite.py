"""Minimal JSON Schema validator for the bundle schemas in schemas/whm-deployment/1.0.

Minimal JSON Schema (draft 2020-12 subset) validator using only the standard library.

Supported keywords: type, enum, const, properties, required, additionalProperties,
patternProperties, items, minItems, maxItems, uniqueItems, minLength, maxLength, pattern,
minimum, maximum, $ref (local "#/$defs/..." and sibling files "<name>.schema.json#/..."),
allOf, anyOf, oneOf, not, if/then/else, format (accepted, not enforced), $schema, $id,
title, description, examples, default, $comment.

The published schemas only use these keywords; CI verifies they also validate identically
with the reference `jsonschema` implementation.
"""
import json
import re
from pathlib import Path

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas" / "whm-deployment" / "1.0"
_KNOWN = {
    "type", "enum", "const", "properties", "required", "additionalProperties", "patternProperties",
    "items", "minItems", "maxItems", "uniqueItems", "minLength", "maxLength", "pattern", "minimum",
    "maximum", "$ref", "allOf", "anyOf", "oneOf", "not", "if", "then", "else", "format", "$schema",
    "$id", "title", "description", "examples", "default", "$comment", "$defs",
}
_cache = {}


def load_schema(name):
    if name not in _cache:
        path = SCHEMA_DIR / name
        if path.parent != SCHEMA_DIR or not path.name.endswith(".schema.json"):
            raise ValueError(f"Invalid schema name {name}")
        _cache[name] = json.loads(path.read_text())
    return _cache[name]


def _type_ok(value, t):
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "null":
        return value is None
    raise ValueError(f"unsupported type {t}")


def _resolve(ref, root, root_name):
    file_part, _, pointer = ref.partition("#")
    doc = load_schema(file_part) if file_part else root
    name = file_part or root_name
    node = doc
    for part in [p for p in pointer.split("/") if p]:
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node, doc, name


def validate(instance, schema, *, root=None, root_name=None, path="$"):
    """Return a list of error strings (empty when valid)."""
    root = root if root is not None else schema
    errors = []
    if schema is True:
        return errors
    if schema is False:
        return [f"{path}: not allowed"]
    unknown = set(schema) - _KNOWN
    if unknown:
        raise ValueError(f"unsupported schema keywords {sorted(unknown)} at {path}")

    def sub(inst, sch, p, r=None, rn=None):
        return validate(inst, sch, root=r if r is not None else root, root_name=rn or root_name, path=p)

    if "$ref" in schema:
        node, doc, name = _resolve(schema["$ref"], root, root_name)
        errors += sub(instance, node, path, doc, name)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(instance, t) for t in types):
            return errors + [f"{path}: expected {'/'.join(types)}"]
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: must be one of {schema['enum']}")
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: must equal {schema['const']!r}")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: does not match {schema['pattern']}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems"):
            seen = [json.dumps(i, sort_keys=True) for i in instance]
            if len(seen) != len(set(seen)):
                errors.append(f"{path}: items must be unique")
        if "items" in schema:
            for i, item in enumerate(instance):
                errors += sub(item, schema["items"], f"{path}[{i}]")
    if isinstance(instance, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required property {key!r}")
        pattern_props = schema.get("patternProperties", {})
        for key, value in instance.items():
            matched = False
            if key in props:
                matched = True
                errors += sub(value, props[key], f"{path}.{key}")
            for pat, psch in pattern_props.items():
                if re.search(pat, key):
                    matched = True
                    errors += sub(value, psch, f"{path}.{key}")
            if not matched and "additionalProperties" in schema:
                ap = schema["additionalProperties"]
                if ap is False:
                    errors.append(f"{path}: unexpected property {key!r}")
                elif isinstance(ap, dict):
                    errors += sub(value, ap, f"{path}.{key}")
    for s in schema.get("allOf", []):
        errors += sub(instance, s, path)
    if "anyOf" in schema and not any(not sub(instance, s, path) for s in schema["anyOf"]):
        errors.append(f"{path}: does not match any allowed schema")
    if "oneOf" in schema:
        n = sum(1 for s in schema["oneOf"] if not sub(instance, s, path))
        if n != 1:
            errors.append(f"{path}: must match exactly one schema (matched {n})")
    if "not" in schema and not sub(instance, schema["not"], path):
        errors.append(f"{path}: matches a forbidden schema")
    if "if" in schema:
        if not sub(instance, schema["if"], path):
            if "then" in schema:
                errors += sub(instance, schema["then"], path)
        elif "else" in schema:
            errors += sub(instance, schema["else"], path)
    return errors


def validate_named(instance, name):
    return validate(instance, load_schema(name), root_name=name)
