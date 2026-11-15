"""Cumulative bracket arithmetic shared by income-tax rules."""


def bracket_tax(amount: float, brackets) -> float:
    """Tax ``amount`` against a cumulative list of (rate, upper_limit) brackets."""
    tax = 0.0
    remaining = amount
    last_upper_limit = 0.0

    for rate, upper_limit in brackets:
        if remaining <= 0:
            break

        bracket_amount = min(remaining, upper_limit - last_upper_limit)
        tax += bracket_amount * rate
        remaining -= bracket_amount
        last_upper_limit = upper_limit

    # Brackets that end at a finite number (the illustrative 2023 tables) tax
    # the excess at the top rate.
    if remaining > 0:
        tax += remaining * brackets[-1][0]

    return tax
