"""Generic, text-only reporting for a computed return.

The report deliberately reflects whatever is on ``ReturnResult`` instead of
translating known field names through a maintained lookup table.  A new part,
detail dataclass, or field therefore appears in the report without a report
change.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
from enum import Enum
from typing import Any, List

from .models import BracketFill, NIITDetail, ReturnResult

_INDENT = "  "


def _is_zero(value: Any) -> bool:
    """True for amounts that add no information to a concise report."""
    if value is None:
        return True
    if isinstance(value, str):
        return value == ""
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, (Mapping, Sequence)):
        return len(value) == 0
    return False


def _format_value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if math.isinf(value):
            return "unlimited" if value > 0 else "-unlimited"
        return f"{value:,.2f}"
    return str(value)


def _label(name: str) -> str:
    """Turn a snake_case field name into a readable label."""
    return name.replace("_", " ").capitalize()


def _is_structural(value: Any) -> bool:
    if isinstance(value, (str, bytes)):
        return False
    return is_dataclass(value) or isinstance(value, (Mapping, Sequence))


def _render(
    value: Any,
    level: int,
    include_zero: bool,
) -> List[str]:
    """Render a detail value structurally, returning indented lines."""
    pad = _INDENT * level

    if is_dataclass(value):
        lines: List[str] = []
        for field in fields(value):
            field_value = getattr(value, field.name)
            is_marginal = field.name.endswith("marginal_rate")
            # Bracket and NIIT rows are only meaningful with every column
            # present, even when a column is zero or an open-ended bracket is
            # unlimited.  A 0% marginal rate is also meaningful.
            always_show = isinstance(value, (BracketFill, NIITDetail)) or (
                is_marginal and field_value is not None
            )
            if not include_zero and not always_show and _is_zero(field_value):
                continue

            label = _label(field.name)
            if _is_structural(field_value):
                child_lines = _render(field_value, level + 1, include_zero)
                if child_lines:
                    lines.append(f"{pad}{label}:")
                    lines.extend(child_lines)
            elif (
                (
                    field.name == "rate"
                    and isinstance(value, (BracketFill, NIITDetail))
                )
                or is_marginal
            ) and isinstance(field_value, (int, float)):
                lines.append(
                    f"{pad}{label}: {field_value * 100:.2f}%"
                )
            else:
                lines.append(
                    f"{pad}{label}: {_format_value(field_value)}"
                )
        return lines

    if isinstance(value, Mapping):
        lines = []
        for key, item in value.items():
            label = str(key)
            if _is_structural(item):
                child_lines = _render(item, level + 1, include_zero)
                if child_lines:
                    lines.append(f"{pad}{label}:")
                    lines.extend(child_lines)
            elif include_zero or not _is_zero(item):
                lines.append(f"{pad}{label}: {_format_value(item)}")
        return lines

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        lines = []
        for index, item in enumerate(value, start=1):
            if _is_structural(item):
                child_lines = _render(item, level + 1, include_zero)
                if child_lines:
                    lines.append(f"{pad}[{index}]")
                    lines.extend(child_lines)
            elif include_zero or not _is_zero(item):
                lines.append(f"{pad}[{index}]: {_format_value(item)}")
        return lines

    return [f"{pad}{_format_value(value)}"]


def format_return_report(
    result: ReturnResult,
    *,
    include_zero: bool = False,
) -> str:
    """Return a readable text report for a computed return.

    The report is structural: it walks ``result.parts`` and ``result.detail``
    and renders dataclass fields generically.  There is no per-field name map,
    so new taxes and detail fields show up automatically.

    ``include_zero=False`` (the default) keeps the report concise by omitting
    zero and empty values.  Pass ``include_zero=True`` for a full audit.
    """
    lines: List[str] = []

    year = f" — {result.tax_year}" if result.tax_year else ""
    lines.append(f"Tax return{year}")

    authority = "" if result.authoritative else " (not authoritative)"
    lines.append(f"pack: {result.pack_name}{authority}")
    if result.provenance:
        lines.append(f"provenance: {result.provenance}")

    lines.append("")
    lines.append(f"AGI: {_format_value(result.agi)}")

    for key, amount in result.parts.items():
        lines.append("")
        lines.append(f"{key}: {_format_value(amount)}")
        detail = result.detail.get(key)
        if detail is not None:
            lines.extend(_render(detail, 1, include_zero))

    lines.append("")
    lines.append(f"Total tax: {_format_value(result.total_tax)}")

    lines.append("")
    if result.coverage:
        lines.append("Coverage:")
        for issue in result.coverage:
            lines.append(
                f"  {issue.severity} {issue.code}: {issue.detail}"
            )
    else:
        lines.append("Coverage: complete")

    return "\n".join(lines)
