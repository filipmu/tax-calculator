# Overrides and Custom Law Packs

The calculator has no global mutable configuration. Every calculation uses a
`Policy` built for one jurisdiction, tax, and year, plus an explicit `LawPack`
(or the default illustrative pack when none is passed).

## Quick what-if: parameter overrides

`build_policy(..., overrides={...})` replaces a resolved parameter value for
that policy only. The override is a full value dict in the same shape as the
catalog entry, and unknown parameter names are rejected.

```python
from taxcalc import build_policy, compute_federal_income_tax

policy = build_policy(
    "federal",
    "income",
    2024,
    overrides={
        "standard_deduction": {
            "single": [20_000],
            "married_joint": [40_000],
            "married_separate": [20_000],
            "head_of_household": [30_000],
            "qualifying_widow": [40_000],
        },
    },
)
result = compute_federal_income_tax(unit, policy)
```

Overrides do not change the catalog or any other policy.

## Custom parameter catalog

A law pack contains its own parameter catalog keyed by
`(jurisdiction, tax, parameter_name)`. Define versions with `yearly(year, ...)`
for a single year or `since(year, ...)` for an open-ended range:

```python
from taxcalc import Parameter, yearly, since

PARAMETERS = {
    ("federal", "income", "standard_deduction"): [
        yearly(2024, {
            "single": [14600],
            # ... other selectors you use
        }),
    ],
    ("federal", "income", "capital_loss_limit"): [
        since(2023, {"single": [3000]}),
    ],
}
```

`build_policy` has no fallback: a missing year or an ambiguous overlap raises.
A parameter that first appears in a later year is absent from earlier policies.

## Custom rule wiring

For reviewed years or changed formulas, define a `LawPack` with:

- `catalog`: parameter versions;
- `rule_sets`: effective-dated `RuleSet` entries per `(jurisdiction, tax)`;
- `addon_taxes`: callables such as `compute_niit` and `compute_mn_tax`;
- `combiners`: functions that add or compare tax parts, such as
  `federal_combine`.

When logic changes, add a new `RuleSet` starting that year and shorten the old
one's end date. Never edit an old snapshot.

```python
from taxcalc import LawPack
from taxcalc.pipeline import federal_combine
from taxcalc.rules.mn_income import compute_mn_tax
from taxcalc.rules.niit_rules import compute_niit

from .params import PARAMETERS
from .rules import RULE_SETS

PACK = LawPack(
    name="my-private-law",
    authoritative=True,
    provenance="Reviewed figures and sources, 2027-01-01.",
    catalog=PARAMETERS,
    rule_sets=RULE_SETS,
    addon_taxes={"niit": compute_niit, "MN": compute_mn_tax},
    combiners={"federal": federal_combine},
)
```

Load it by module path:

```python
from taxcalc import build_policy, compute_return, load_pack

pack = load_pack("my_private_law.pack")
policies = {
    "Fed": build_policy("federal", "income", 2025, pack=pack),
    "niit": build_policy("federal", "niit", 2025, pack=pack),
    "MN": build_policy("MN", "income", 2025, pack=pack),
}
result = compute_return(unit, policies, pack=pack)
```

Pass `pack=pack` to every call. There is no global active pack and no fallback
between packs: the pack you pass is the only law used for that call.

## See also

- [`examples/private_law/README.md`](examples/private_law/README.md) — runnable
  template and checklist for making a pack authoritative.
- [`ADDING_A_TAX_YEAR.md`](ADDING_A_TAX_YEAR.md) — adding parameters and a new
  rule snapshot for a year.
- [`README.md`](README.md) — full API and coverage table.
