import warnings
from typing import Callable, Dict, Mapping, Optional

from .coverage import (
    UnsupportedInputError,
    check_coverage,
    check_result_coverage,
)
from .models import (
    AddonTaxResult,
    FederalIncomeResult,
    Policy,
    ReturnResult,
    TaxUnit,
)
from .pack import LawPack, default_pack
from .params import AvailabilityError
from .rules.federal_capital_gains import compute_capital_gains
from .rules.rulesets import get_ruleset


COVERAGE_MODES = ("raise", "warn", "off")


def compute_net_tax(pre_credit_tax: float, total_credits: float) -> float:
    return max(0.0, pre_credit_tax - total_credits)


# -----------------------------
# Combining taxes (example pack)
# -----------------------------
#
# `parts` holds one amount per tax name. The convention (chosen so AMT can be
# added later without reshaping the pipeline):
#
#   "Fed"    -> federal regular income tax
#   "niit"   -> add-on tax, summed on top
#   "MN"     -> Minnesota income tax, summed on top
#   "amt"    -> tentative minimum tax, compared with income (future work)
#
# A combiner decides which parts add and which compare. These definitions are
# example data; a LawPack supplies the combiners actually used.

def federal_combine(parts: Mapping[str, float]) -> float:
    """Add every federal part.

    All current federal parts (income and the add-on taxes) are additive.  A
    future non-additive tax such as AMT needs its own combiner logic.
    """
    return sum(parts.values())


COMBINERS: Dict[str, Callable[[Mapping[str, float]], float]] = {
    "federal": federal_combine,
}


# -----------------------------
# Return pipeline
# -----------------------------

def _find_policy_key(
    policies: Mapping[str, Policy], jurisdiction: str, tax: str
) -> Optional[str]:
    """Return the caller's key for a policy with the given identity."""
    for key, policy in policies.items():
        if policy.jurisdiction == jurisdiction and policy.tax == tax:
            return key
    return None


def compute_return(
    unit: TaxUnit,
    policies: Mapping[str, Policy],
    *,
    pack: Optional[LawPack] = None,
    coverage: str = "raise",
) -> ReturnResult:
    """Compute several tax policies and combine them into a return total.

    The mapping must contain a federal income policy (``jurisdiction ==
    "federal"`` and ``tax == "income"``) because it supplies AGI. The caller's
    key for that policy is used as its label in ``parts`` and ``detail`` (the
    convention is ``"Fed"``). Other keys name add-on taxes (``"niit"``,
    ``"MN"``); each key must also appear in the pack's ``addon_taxes`` mapping.

    ``coverage`` controls what happens when a populated input is not fully
    modeled: ``"raise"`` (default) refuses to compute, ``"warn"`` computes but
    emits a warning, and ``"off"`` suppresses the checks. Issues are also
    returned on ``ReturnResult.coverage``.

    All law data comes from ``pack``. If none is given, the illustrative
    example pack is used, and a warning is emitted because it is not
    authoritative.
    """
    if pack is None:
        pack = default_pack()

    if coverage not in COVERAGE_MODES:
        raise ValueError(
            f"coverage must be one of {', '.join(COVERAGE_MODES)}; "
            f"got {coverage!r}"
        )

    if not pack.authoritative:
        warnings.warn(
            f"Law pack {pack.name!r} is not authoritative: {pack.provenance}",
            stacklevel=2,
        )

    income_key = _find_policy_key(policies, "federal", "income")
    if income_key is None:
        raise ValueError(
            "compute_return requires a federal income policy "
            "(jurisdiction='federal', tax='income'; it supplies AGI)"
        )

    issues = check_coverage(unit, policies, pack=pack)
    if coverage == "raise":
        errors = [issue for issue in issues if issue.severity == "error"]
        if errors:
            raise UnsupportedInputError(errors)

    if coverage == "off":
        issues = []
    else:
        for issue in issues:
            warnings.warn(
                f"{issue.code}: {issue.detail}", stacklevel=2
            )

    income_policy = policies[income_key]
    rules = get_ruleset(income_policy, pack=pack)

    # The Schedule D worksheet runs before AGI: the net capital amount, not the
    # raw gain/loss fields, is what enters gross income.
    capital = compute_capital_gains(unit, income_policy)

    agi = rules.compute_agi(unit, income_policy, capital)
    taxable = rules.compute_taxable_income(unit, income_policy, agi, capital)
    pre_credit_tax = rules.compute_pre_credit_tax(
        unit, income_policy, taxable.amount, capital
    )
    credits = rules.compute_credits(
        unit, income_policy, pre_credit_tax.total, agi
    )
    total_credits = credits.total
    net_tax = compute_net_tax(pre_credit_tax.total, total_credits)

    income_result = FederalIncomeResult(
        agi=agi,
        taxable_income=taxable.amount,
        pre_credit_tax=pre_credit_tax.total,
        total_credits=total_credits,
        net_tax=net_tax,
        ordinary_taxable_income=pre_credit_tax.ordinary_taxable_income,
        preferential_taxable_income=pre_credit_tax.preferential_taxable_income,
        ordinary_tax=pre_credit_tax.ordinary_tax,
        preferential_tax=pre_credit_tax.preferential_tax,
        capital_gains=capital,
        deductions=taxable.deductions,
        credits=credits,
        section_199a_deduction=taxable.section_199a_deduction,
        ordinary_bracket_fills=getattr(
            pre_credit_tax, "ordinary_bracket_fills", ()
        ),
        capital_gain_bracket_fills=getattr(
            pre_credit_tax, "capital_gain_bracket_fills", ()
        ),
        ordinary_marginal_rate=getattr(
            pre_credit_tax, "ordinary_marginal_rate", None
        ),
        capital_gain_marginal_rate=getattr(
            pre_credit_tax, "capital_gain_marginal_rate", None
        ),
    )

    if coverage != "off":
        result_issues = check_result_coverage(
            unit, income_policy, income_result
        )
        issues.extend(result_issues)
        for issue in result_issues:
            warnings.warn(
                f"{issue.code}: {issue.detail}", stacklevel=2
            )

    parts: Dict[str, float] = {income_key: net_tax}
    detail: Dict[str, object] = {income_key: income_result}

    for tax, policy in policies.items():
        if policy.jurisdiction == "federal" and policy.tax == "income":
            continue

        try:
            addon = pack.addon_taxes[tax]
        except KeyError:
            available = ", ".join(sorted(pack.addon_taxes)) or "(none)"
            raise AvailabilityError(
                f"{policy.jurisdiction}/{policy.tax}: no add-on tax rule is "
                f"defined for pack key {tax!r} in pack {pack.name!r}. "
                f"Available: {available}"
            ) from None

        value = addon(unit, policy, income_result)
        if isinstance(value, AddonTaxResult):
            parts[tax] = value.amount
            if value.detail is not None:
                detail[tax] = value.detail
        else:
            parts[tax] = value

    try:
        combiner = pack.combiners[income_policy.jurisdiction]
    except KeyError:
        available = ", ".join(sorted(pack.combiners)) or "(none)"
        raise AvailabilityError(
            f"{income_policy.jurisdiction}: no combiner is defined in pack "
            f"{pack.name!r}. Available: {available}"
        ) from None

    return ReturnResult(
        agi=agi,
        parts=parts,
        detail=detail,
        total_tax=combiner(parts),
        tax_year=income_policy.year,
        pack_name=pack.name,
        authoritative=pack.authoritative,
        provenance=pack.provenance,
        coverage=tuple(issues),
    )


def compute_federal_income_tax(
    unit: TaxUnit,
    policy: Policy,
    *,
    pack: Optional[LawPack] = None,
    coverage: str = "raise",
) -> FederalIncomeResult:
    """Single-tax entry point for a federal income policy."""
    if policy.tax != "income":
        raise ValueError(
            f"compute_federal_income_tax expects an 'income' policy, "
            f"got '{policy.tax}'. Use compute_return for multiple taxes."
        )
    return compute_return(
        unit, {"Fed": policy}, pack=pack, coverage=coverage
    ).detail["Fed"]
