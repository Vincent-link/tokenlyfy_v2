"""Generate frontend TypeScript contract types from the live FastAPI OpenAPI schema."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
import tempfile
from typing import Any, Dict
from unittest.mock import patch


def _ts_type(schema: Dict[str, Any], *, components: Dict[str, Any]) -> str:
    if "$ref" in schema:
        ref_name = str(schema["$ref"]).rsplit("/", 1)[-1]
        return ref_name
    if "anyOf" in schema:
        variants = [_ts_type(item, components=components) for item in schema["anyOf"]]
        return " | ".join(dict.fromkeys(variants))
    if "enum" in schema:
        return " | ".join(repr(val).replace("'", '"') for val in schema["enum"])
    if "const" in schema:
        return repr(schema["const"]).replace("'", '"')

    kind = schema.get("type")
    if kind == "string":
        return "string"
    if kind in {"integer", "number"}:
        return "number"
    if kind == "boolean":
        return "boolean"
    if kind == "null":
        return "null"
    if kind == "array":
        item_schema = schema.get("items") or {}
        inner = _ts_type(item_schema, components=components) if isinstance(item_schema, dict) else "unknown"
        return f"Array<{inner}>"
    if kind == "object":
        addl = schema.get("additionalProperties")
        if isinstance(addl, dict):
            val_type = _ts_type(addl, components=components)
            return f"Record<string, {val_type}>"
        props = schema.get("properties")
        if isinstance(props, dict) and props:
            req = set(schema.get("required") or [])
            fields = []
            for key, sub in props.items():
                opt = "" if key in req else "?"
                fields.append(f"{key}{opt}: {_ts_type(sub, components=components)}")
            return "{ " + "; ".join(fields) + " }"
        return "Record<string, unknown>"
    return "unknown"


def generate_typescript(openapi: Dict[str, Any]) -> str:
    components = (openapi.get("components") or {}).get("schemas") or {}
    lines: list[str] = [
        "/* eslint-disable */",
        "/**",
        " * AUTO-GENERATED from FastAPI OpenAPI schema by scripts/generate_api_types.py.",
        " * Do not hand-edit; run `.venv/bin/python scripts/generate_api_types.py` to refresh.",
        " */",
        "",
    ]
    for name in sorted(components):
        schema = components[name]
        props = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        lines.append(f"export interface {name} {{")
        for prop_name, prop_schema in props.items():
            opt = "" if prop_name in required else "?"
            ts_t = _ts_type(prop_schema, components=components)
            lines.append(f"  {prop_name}{opt}: {ts_t};")
        lines.append("}")
        lines.append("")

    # Export canonical API path registry
    paths = sorted((openapi.get("paths") or {}).keys())
    lines.append("export type ApiPath =")
    for idx, path in enumerate(paths):
        sep = ";" if idx == len(paths) - 1 else ""
        lines.append(f'  | "{path}"{sep}')
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify that frontend/src/types/api.generated.ts is up to date.",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    out_path = repo_root / "frontend" / "src" / "types" / "api.generated.ts"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="noa-openapi-") as tmp:
        env = {
            "APP_ENV": "development",
            "USER_PROFILE_DB_PATH": str(Path(tmp) / "openapi.db"),
            "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
            "PRICE_ALERT_MONITOR_ENABLED": "0",
            "EXECUTION_AUDIT_ENABLED": "1",
        }
        with (
            patch.dict(os.environ, env, clear=False),
            patch("hello_agents.api.configuration._probe_llm_api_key", return_value=None),
        ):
            from hello_agents.api.app import create_app

            app = create_app()
            openapi = app.openapi()
            close_fn = getattr(app.state.services.storage, "close", None)
            if callable(close_fn):
                close_fn()

    rendered = generate_typescript(openapi)
    if args.check:
        existing = out_path.read_text(encoding="utf-8") if out_path.is_file() else ""
        if existing != rendered:
            print(
                f"OpenAPI TypeScript contract is out of date at {out_path}. "
                "Run `uv run --frozen --extra trading-api python scripts/generate_api_types.py`.",
                file=sys.stderr,
            )
            return 1
        print(f"OpenAPI TypeScript contract up to date ({out_path})")
        return 0

    out_path.write_text(rendered, encoding="utf-8")
    print(f"Generated {out_path} ({len((openapi.get('components') or {}).get('schemas') or {})} schemas, {len(openapi.get('paths') or {})} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
