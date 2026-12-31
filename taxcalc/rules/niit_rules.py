from ..models import (
    AddonTaxResult,
    FederalIncomeResult,
    NIITDetail,
    Policy,
    TaxUnit,
)
from ..params import param


def compute_niit(
    unit: TaxUnit, policy: Policy, income_result: FederalIncomeResult
) -> AddonTaxResult:
    """Net Investment Income Tax.

    3.8% of the lesser of net investment income and MAGI above the threshold.

    Net investment income uses net capital gains, not the net capital loss
    deducted on the return: a capital loss does not reduce NII (Form 8960
    ignores net capital losses).  Qualified dividends are included in ordinary
    dividends, so they are not added separately.
    """
    rate = param(policy, "niit_rate")
    threshold = param(policy, "niit_threshold", unit.filing_status.value)

    capital = income_result.capital_gains
    if capital is None:
        raise ValueError(
            "compute_niit requires an income result with capital gain detail"
        )

    net_capital_gain = max(0.0, capital.net_short_term) + max(
        0.0, capital.net_long_term
    )

    # Rental income is folded into other_sched_1 and is not separable here.
    net_investment_income = (
        unit.income.taxable_interest
        + unit.income.ordinary_dividends
        + net_capital_gain
    )

    magi = income_result.agi  # MAGI equals AGI for this prototype
    magi_over_threshold = max(0.0, magi - threshold)

    if magi <= threshold:
        amount_taxed = 0.0
    else:
        amount_taxed = min(net_investment_income, magi - threshold)
    tax = amount_taxed * rate

    detail = NIITDetail(
        rate=rate,
        threshold=threshold,
        magi=magi,
        net_investment_income=net_investment_income,
        magi_over_threshold=magi_over_threshold,
        amount_taxed=amount_taxed,
        tax=tax,
        remaining_before_threshold=max(0.0, threshold - magi),
        remaining_net_investment_income=max(
            0.0, net_investment_income - amount_taxed
        ),
    )
    return AddonTaxResult(amount=tax, detail=detail)
