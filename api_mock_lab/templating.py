"""Response templating: ``{{...}}`` substitution.

Supported placeholders:

- ``{{id}}``           path parameter named ``id``
- ``{{query.verbose}}`` query value
- ``{{header.x-tenant}}`` request header (case-insensitive name)
- ``{{body.user.name}}``  nested field of the JSON request body
- ``{{now}}``          current UTC time, ISO-8601 (``...Z``)
- ``{{uuid}}``         a fresh UUID4 string

Rules:

- Substitution applies to strings anywhere in the JSON body (keys are not
  templated), to header values, and to raw text bodies.
- If a string is *exactly* one placeholder and the resolved value is not
  a string (e.g. ``"{{body.age}}"`` where age is ``30``), the native JSON
  value is kept, so numbers/booleans survive round-tripping.
- Unknown/missing values resolve to the empty string.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

_PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_MISSING = object()


class TemplateContext:
    def __init__(self, path_params: dict[str, str], query: dict[str, str],
                 headers: dict[str, str], json_body: Any) -> None:
        self.path_params = path_params
        self.query = query
        self.headers = {k.lower(): v for k, v in headers.items()}
        self.json_body = json_body

    def resolve(self, expr: str) -> Any:
        expr = expr.strip()
        if expr == "now":
            return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        if expr == "uuid":
            return str(uuid.uuid4())
        if expr.startswith("query."):
            return self.query.get(expr[len("query."):], _MISSING)
        if expr.startswith("header."):
            return self.headers.get(expr[len("header."):].lower(), _MISSING)
        if expr.startswith("body."):
            return _dig(self.json_body, expr[len("body."):].split("."))
        if expr.startswith("param."):
            return self.path_params.get(expr[len("param."):], _MISSING)
        # Bare name: path parameter.
        return self.path_params.get(expr, _MISSING)


def _dig(value: Any, parts: list[str]) -> Any:
    cur = value
    for part in parts:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


def render_string(template: str, ctx: TemplateContext) -> Any:
    """Render one string; a lone placeholder keeps its native type."""
    whole = _PLACEHOLDER.fullmatch(template.strip()) if template.strip().startswith("{{") else None
    if whole is not None and template.strip() == template:
        value = ctx.resolve(whole.group(1))
        return "" if value is _MISSING else value

    def repl(match: re.Match[str]) -> str:
        value = ctx.resolve(match.group(1))
        if value is _MISSING:
            return ""
        return str(value).lower() if isinstance(value, bool) else str(value)

    return _PLACEHOLDER.sub(repl, template)


def render_value(value: Any, ctx: TemplateContext) -> Any:
    """Recursively render every string inside a JSON-like value."""
    if isinstance(value, str):
        return render_string(value, ctx)
    if isinstance(value, dict):
        return {k: render_value(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [render_value(v, ctx) for v in value]
    return value


def render_headers(headers: dict[str, str], ctx: TemplateContext) -> dict[str, str]:
    return {k: str(render_string(v, ctx)) for k, v in headers.items()}
