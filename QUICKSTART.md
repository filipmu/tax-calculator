# Quick Start Guide

The calculator uses year-versioned parameters and rules. Federal income tax,
Net Investment Income Tax (NIIT), and Minnesota income tax are supported for
the illustrative 2023–2024 public catalog; additional years and reviewed law
data belong in a private law pack.

> **Not tax advice.** The public example pack is illustrative and not
> authoritative. A warning is emitted when it is used.

## Installation

```bash
cd /path/to/tax-calculator
pip install -e .
python3 test_installation.py
```

## Basic federal calculation

```python
from taxcalc import (
    FilingStatus,
    Income,
    Person,
    TaxUnit,
    build_policy,
    compute_federal_income_tax,
)

unit = TaxUnit(
    filing_status=FilingStatus.SINGLE,
    primary=Person(age=40),
    income=Income(
        wages_w2=150_000,
        taxable_interest=2_000,
        ordinary_dividends=5_000,
        qualified_dividends=5_000,
    ),
)

policy = build_policy("federal", "income", 2024)
result = compute_federal_income_tax(unit, policy)

print(result.agi)
print(result.taxable_income)
print(result.net_tax)
print(result.deductions)
print(result.credits)
```

Itemized deductions are supplied on the unit:

```python
from taxcalc import ItemizedDeductions

unit = TaxUnit(
    filing_status=FilingStatus.MARRIED_JOINT,
    primary=Person(age=45),
    spouse=Person(age=43),
    income=Income(wages_w2=400_000),
    itemized=ItemizedDeductions(
        state_local_income_taxes=25_000,
        mortgage_interest=35_000,
        cash_contributions_50pct_orgs=40_000,
    ),
)
```

## Multiple taxes on one return

```python
from taxcalc import build_policy, compute_return, format_return_report

policies = {
    "Fed": build_policy("federal", "income", 2024),
    "niit": build_policy("federal", "niit", 2024),
    "MN": build_policy("MN", "income", 2024),
}
result = compute_return(unit, policies)

print(result.parts["Fed"])
print(result.parts["niit"])
print(result.parts["MN"])
print(result.total_tax)
print(format_return_report(result))
```

Minnesota is an add-on tax keyed `"MN"`. Its result is available as
`result.detail["MN"]` (an `MNIncomeResult`); NIIT detail is
`result.detail["niit"]` (`NIITDetail`).

## Changing assumptions

Use `overrides` for a quick what-if without editing the catalog:

```python
policy = build_policy(
    "federal",
    "income",
    2024,
    overrides={"standard_deduction": {"single": [20_000]}},
)
```

For reviewed figures, later tax years, or changed formulas, use a private
`LawPack` loaded with `load_pack()`. See
[`examples/private_law/README.md`](examples/private_law/README.md) and
[`CUSTOM_CONFIG_GUIDE.md`](CUSTOM_CONFIG_GUIDE.md).

## Missing years fail loudly

There is no fallback to an earlier year:

```python
from taxcalc import NoEffectiveVersionError, build_policy

try:
    build_policy("federal", "income", 2025)
except NoEffectiveVersionError as exc:
    print(exc)
```

## Coverage checks

Populated inputs that the active rules do not fully model are reported on
`result.coverage` and as warnings. By default `compute_return` raises when an
input would be ignored entirely. Use `coverage="warn"` to compute anyway or
`coverage="off"` to suppress checks.

## Tests and examples

```bash
python3 test_proto2.py        # parameter, rule, and pipeline tests
python3 test_installation.py  # installation smoke test
python3 examples/private_law_demo.py
```

See [`README.md`](README.md) for the full API, coverage table, and extension
guide.
