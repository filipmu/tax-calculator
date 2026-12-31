"""Cumulative bracket arithmetic and bracket-fill reporting shared by rules."""

import math
from typing import Tuple

from ..models import BracketFill


def bracket_tax_and_fills(
    amount: float,
    brackets,
    *,
    starting_at: float = 0.0,
) -> Tuple[float, Tuple[BracketFill, ...]]:
    """Tax ``amount`` and report how each cumulative bracket was filled.

    ``brackets`` is a list of ``(rate, upper_limit)`` pairs with cumulative
    upper limits.  ``starting_at`` is income already occupying the lower
    brackets before ``amount`` is stacked on top; it is used for preferential
    income, whose rates depend on total taxable income.

    A bracket table ending at a finite upper limit taxes any excess at the
    top rate.  That excess is reported as an extra open-ended fill row so the
    fills always reconcile with the tax.
    """
    if starting_at < 0:
        raise ValueError(
            f"starting_at must be non-negative; got {starting_at}"
        )

    bracket_list = tuple(brackets)
    if not bracket_list:
        if amount <= 0:
            return 0.0, ()
        raise ValueError("brackets must not be empty for a positive amount")

    taxable = max(0.0, amount)
    total = starting_at + taxable

    tax = 0.0
    remaining = taxable
    position = starting_at
    last_upper = 0.0
    fills = []

    for rate, upper in bracket_list:
        lower = last_upper
        bracket_amount = 0.0

        if remaining > 0 and position < upper:
            cursor = max(position, lower)
            if cursor < upper:
                bracket_amount = min(remaining, upper - cursor)
                tax += bracket_amount * rate
                remaining -= bracket_amount
                position = cursor + bracket_amount

        if math.isinf(upper):
            unfilled = math.inf
        else:
            unfilled = max(0.0, upper - max(lower, total))

        fills.append(
            BracketFill(
                rate=rate,
                lower=lower,
                upper=upper,
                income=bracket_amount,
                unfilled=unfilled,
            )
        )
        last_upper = upper

    if remaining > 0:
        overflow_rate = bracket_list[-1][0]
        tax += remaining * overflow_rate
        fills.append(
            BracketFill(
                rate=overflow_rate,
                lower=last_upper,
                upper=math.inf,
                income=remaining,
                unfilled=math.inf,
            )
        )

    return tax, tuple(fills)


def marginal_rate(amount: float, brackets) -> float:
    """Return the rate on the next dollar above ``amount``.

    At an exact bracket boundary the next dollar falls in the following
    bracket.  A finite top limit still uses the top rate for excess income.
    """
    bracket_list = tuple(brackets)
    if not bracket_list:
        raise ValueError("brackets must not be empty")

    current = max(0.0, amount)
    for rate, upper in bracket_list:
        if current < upper:
            return rate
    return bracket_list[-1][0]


def bracket_tax(amount: float, brackets) -> float:
    """Tax ``amount`` against a cumulative list of (rate, upper_limit) brackets."""
    return bracket_tax_and_fills(amount, brackets)[0]


def bracket_fills(
    amount: float,
    brackets,
    *,
    starting_at: float = 0.0,
) -> Tuple[BracketFill, ...]:
    """Return the ``BracketFill`` rows for ``amount`` without needing the tax."""
    return bracket_tax_and_fills(amount, brackets, starting_at=starting_at)[1]
