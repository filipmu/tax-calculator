#!/usr/bin/env python3
"""Proto2 smoke and regression tests for the parameter/policy design.

Run with:
    python test_proto2.py
"""

from dataclasses import dataclass
from datetime import date
import warnings

from taxcalc import (
    AddonTaxResult,
    AmbiguousVersionError,
    AvailabilityError,
    BracketFill,
    CoverageIssue,
    EXAMPLE_PACK,
    FilingStatus,
    Income,
    ItemizedDeductions,
    LawPack,
    MNIncomeResult,
    MissingParameterError,
    NIITDetail,
    NoEffectiveVersionError,
    Person,
    Policy,
    PreCreditTax,
    TaxUnit,
    UnsupportedInputError,
    build_policy,
    check_coverage,
    compute_deductions,
    compute_federal_income_tax,
    compute_mn_income,
    compute_return,
    format_return_report,
    get_ruleset,
    load_pack,
    optional_param,
    param,
    resolve,
    since,
    yearly,
)
from taxcalc.params import PARAMETERS, validate


def make_taxpayer() -> TaxUnit:
    return TaxUnit(
        filing_status=FilingStatus.MARRIED_JOINT,
        primary=Person(age=45),
        spouse=Person(age=43),
        dependents=[
            Person(age=5, relationship="child", full_time_student=True),
            Person(age=12, relationship="child", full_time_student=True),
        ],
        income=Income(
            wages_w2=400000,
            taxable_interest=5000,
            ordinary_dividends=55000,
            qualified_dividends=45000,
            long_term_capital_gain_loss=100000,
            other_sched_1=20000,
        ),
    )


def test_resolve_by_year() -> None:
    versions = PARAMETERS[("federal", "income", "standard_deduction")]
    assert resolve(versions, 2023, label="std")["single"] == [13850]
    assert resolve(versions, 2024, label="std")["single"] == [14600]


def test_missing_year_raises() -> None:
    versions = PARAMETERS[("federal", "income", "standard_deduction")]
    try:
        resolve(versions, 2026, label="std")
    except NoEffectiveVersionError as exc:
        assert "2026" in str(exc)
        assert "2023-01-01" in str(exc)
    else:
        raise AssertionError("expected NoEffectiveVersionError for 2026")


def test_overlap_raises() -> None:
    overlapping = [
        yearly(2023, {"default": [1]}),
        yearly(2023, {"default": [2]}),
    ]
    try:
        validate(overlapping, label="overlap")
    except AmbiguousVersionError:
        pass
    else:
        raise AssertionError("expected AmbiguousVersionError for overlapping years")


def test_build_policy() -> None:
    policy = build_policy("federal", "income", 2023)
    assert param(policy, "standard_deduction", "single") == 13850
    assert param(policy, "brackets", "married_joint") == [
        (0.10, 22000),
        (0.12, 89450),
        (0.22, 190750),
    ]
    assert param(policy, "child_credit_amount") == 2000


def test_missing_parameter() -> None:
    policy = build_policy("federal", "income", 2024)
    try:
        param(policy, "amt_exemption")
    except MissingParameterError as exc:
        assert "amt_exemption" in str(exc)
    else:
        raise AssertionError("expected MissingParameterError")


def test_unknown_override() -> None:
    try:
        build_policy("federal", "income", 2024, overrides={"nope": 1})
    except MissingParameterError:
        pass
    else:
        raise AssertionError("expected MissingParameterError for unknown override")


def test_later_parameter_is_absent_earlier() -> None:
    catalog = {
        ("federal", "income", "standard_deduction"): [
            yearly(2023, {"single": [1]}),
            yearly(2024, {"single": [2]}),
        ],
        ("federal", "income", "phaseout_threshold"): [
            since(2025, {"default": [400000]}),
        ],
    }

    p2024 = build_policy("federal", "income", 2024, catalog=catalog)
    assert "phaseout_threshold" not in p2024.parameters
    assert param(p2024, "standard_deduction", "single") == 2

    # 2025 has no standard deduction version yet: a missing year, not a
    # not-yet-existing parameter, so it must raise.
    try:
        build_policy("federal", "income", 2025, catalog=catalog)
    except NoEffectiveVersionError:
        pass
    else:
        raise AssertionError("expected missing 2025 standard deduction to raise")

    catalog[("federal", "income", "standard_deduction")].append(
        yearly(2025, {"single": [3]})
    )
    p2025 = build_policy("federal", "income", 2025, catalog=catalog)
    assert param(p2025, "phaseout_threshold") == 400000
    assert param(p2025, "standard_deduction", "single") == 3


def single_unit(**income_fields) -> TaxUnit:
    return TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(**income_fields),
    )


def test_income_2023_regression() -> None:
    result = compute_federal_income_tax(make_taxpayer(), build_policy("federal", "income", 2023))
    # The $100,000 long-term gain and $45,000 of qualified dividends are now
    # taxed at preferential rates instead of ordinary rates.  The $4,000
    # tentative child credit is fully phased out at this AGI.
    assert result.pre_credit_tax == 101971.0
    assert result.total_credits == 0.0
    assert result.net_tax == 101971.0
    assert result.preferential_taxable_income == 145000.0
    assert result.ordinary_taxable_income == 407300.0
    assert result.credits.family_credit_phaseout == 4000.0


def test_income_2024() -> None:
    result = compute_federal_income_tax(make_taxpayer(), build_policy("federal", "income", 2024))
    assert result.pre_credit_tax == 106979.0
    assert result.net_tax == 106979.0
    assert result.preferential_tax == 21750.0
    assert result.ordinary_tax == 85229.0


def test_niit() -> None:
    policies = {
        "Fed": build_policy("federal", "income", 2024),
        "niit": build_policy("federal", "niit", 2024),
    }
    result = compute_return(make_taxpayer(), policies)
    # Rental income is now inside other_sched_1, so it is not part of NII.
    assert result.parts["niit"] == 6080.0  # 160000 * 3.8%
    assert result.total_tax == result.parts["Fed"] + result.parts["niit"]
    detail = result.detail["niit"]
    assert isinstance(detail, NIITDetail)
    assert detail.rate == 0.038
    assert detail.threshold == 250_000.0
    assert detail.net_investment_income == 160_000.0
    assert detail.magi_over_threshold == 330_000.0
    assert detail.amount_taxed == 160_000.0
    assert detail.tax == 6080.0
    assert detail.remaining_before_threshold == 0.0
    assert detail.remaining_net_investment_income == 0.0


def test_niit_detail_reports_both_limits() -> None:
    policies = {
        "Fed": build_policy("federal", "income", 2024),
        "niit": build_policy("federal", "niit", 2024),
    }

    below = compute_return(
        single_unit(wages_w2=100_000, taxable_interest=10_000),
        policies,
    )
    below_detail = below.detail["niit"]
    assert below.parts["niit"] == 0.0
    assert below_detail.magi_over_threshold == 0.0
    assert below_detail.amount_taxed == 0.0
    assert below_detail.remaining_before_threshold == 90_000.0
    assert below_detail.remaining_net_investment_income == 10_000.0

    magi_limited = compute_return(
        single_unit(wages_w2=190_000, taxable_interest=50_000),
        policies,
    )
    limited_detail = magi_limited.detail["niit"]
    assert magi_limited.parts["niit"] == 1520.0  # 40,000 x 3.8%
    assert limited_detail.magi_over_threshold == 40_000.0
    assert limited_detail.amount_taxed == 40_000.0
    assert limited_detail.remaining_before_threshold == 0.0
    assert limited_detail.remaining_net_investment_income == 10_000.0


def test_income_1040_lines() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(
            wages_w2=100_000,
            taxable_interest=1_000,
            ordinary_dividends=2_000,
            taxable_ira=3_000,
            taxable_pensions_annuities=4_000,
            taxable_social_security=5_000,
            short_term_capital_gain_loss=6_000,
            long_term_capital_gain_loss=7_000,
            other_sched_1=8_000,
            adjustments_sched_1=2_000,
        ),
    )
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))
    assert result.agi == 134_000.0


def test_ruleset_reuse() -> None:
    p2023 = build_policy("federal", "income", 2023)
    p2024 = build_policy("federal", "income", 2024)
    assert get_ruleset(p2023) is get_ruleset(p2024)


def test_ruleset_no_fallback() -> None:
    p2026 = Policy(year=2026, jurisdiction="federal", tax="income")
    try:
        get_ruleset(p2026)
    except NoEffectiveVersionError as exc:
        assert "2026" in str(exc)
    else:
        raise AssertionError("expected NoEffectiveVersionError for 2026 rules")


def test_override_changes_result() -> None:
    unit = single_unit(wages_w2=100_000)
    unit.dependents.append(Person(age=5, relationship="child"))
    base = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))
    hypothetical = build_policy(
        "federal", "income", 2024,
        overrides={"child_credit_amount": {"default": [4000]}},
    )
    changed = compute_federal_income_tax(unit, hypothetical)
    assert base.total_credits == 2000.0
    assert changed.total_credits == 4000.0
    assert changed.net_tax == base.net_tax - 2000.0


def test_example_pack_is_not_authoritative() -> None:
    assert EXAMPLE_PACK.authoritative is False
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        compute_federal_income_tax(make_taxpayer(), build_policy("federal", "income", 2024))
    assert any("not authoritative" in str(item.message) for item in caught)


def test_return_carries_pack_identity() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = compute_return(
            make_taxpayer(),
            {"Fed": build_policy("federal", "income", 2024)},
        )
    assert result.pack_name == EXAMPLE_PACK.name
    assert result.authoritative is False
    assert result.provenance == EXAMPLE_PACK.provenance


def test_authoritative_pack_does_not_warn() -> None:
    pack = LawPack(
        name="private-test",
        authoritative=True,
        provenance="test pack",
        catalog=EXAMPLE_PACK.catalog,
        rule_sets=EXAMPLE_PACK.rule_sets,
        addon_taxes=EXAMPLE_PACK.addon_taxes,
        combiners=EXAMPLE_PACK.combiners,
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = compute_federal_income_tax(
            make_taxpayer(),
            build_policy("federal", "income", 2024, pack=pack),
            pack=pack,
            # This fixture populates other_sched_1, which has a coverage
            # warning of its own; turn coverage off to isolate the pack check.
            coverage="off",
        )
    assert not caught
    assert result.net_tax == 106979.0


def test_pack_replaces_example_catalog() -> None:
    catalog = {
        ("federal", "income", "standard_deduction"): [
            yearly(2024, {"single": [1]}),
        ],
    }
    pack = LawPack(
        name="tiny",
        authoritative=True,
        provenance="tiny test catalog",
        catalog=catalog,
        rule_sets={},
        addon_taxes={},
        combiners={},
    )

    policy = build_policy("federal", "income", 2024, pack=pack)
    assert set(policy.parameters) == {"standard_deduction"}

    # The example catalog must not leak into a caller-supplied pack.
    try:
        build_policy("federal", "income", 2023, pack=pack)
    except NoEffectiveVersionError:
        pass
    else:
        raise AssertionError("expected the pack's catalog to have no 2023 data")


def test_addon_tax_is_pluggable() -> None:
    def zero_niit(unit: TaxUnit, policy: Policy, income_result) -> float:
        return 0.0

    pack = LawPack(
        name="zero-niit",
        authoritative=True,
        provenance="test pack",
        catalog=EXAMPLE_PACK.catalog,
        rule_sets=EXAMPLE_PACK.rule_sets,
        addon_taxes={"niit": zero_niit},
        combiners=EXAMPLE_PACK.combiners,
    )
    policies = {
        "Fed": build_policy("federal", "income", 2024, pack=pack),
        "niit": build_policy("federal", "niit", 2024, pack=pack),
    }
    result = compute_return(make_taxpayer(), policies, pack=pack)
    assert result.parts["niit"] == 0.0
    assert result.total_tax == result.parts["Fed"]


def test_missing_addon_tax_raises() -> None:
    pack = LawPack(
        name="no-addons",
        authoritative=True,
        provenance="test pack",
        catalog=EXAMPLE_PACK.catalog,
        rule_sets=EXAMPLE_PACK.rule_sets,
        addon_taxes={},
        combiners=EXAMPLE_PACK.combiners,
    )
    policies = {
        "Fed": build_policy("federal", "income", 2024, pack=pack),
        "niit": build_policy("federal", "niit", 2024, pack=pack),
    }
    try:
        compute_return(make_taxpayer(), policies, pack=pack)
    except AvailabilityError as exc:
        assert "niit" in str(exc)
    else:
        raise AssertionError("expected AvailabilityError for a missing add-on tax")


def test_load_pack() -> None:
    from taxcalc.example_pack import EXAMPLE_PACK as module_pack

    assert load_pack("taxcalc.example_pack") is module_pack


def test_capital_gain_netting_and_preferential_rates() -> None:
    result = compute_federal_income_tax(
        single_unit(wages_w2=60_000, long_term_capital_gain_loss=10_000),
        build_policy("federal", "income", 2024),
    )
    capital = result.capital_gains
    assert capital.net_long_term == 10_000.0
    assert capital.preferential_income == 10_000.0
    assert result.agi == 70_000.0
    assert result.taxable_income == 55_400.0
    assert result.ordinary_taxable_income == 45_400.0
    assert result.preferential_taxable_income == 10_000.0
    assert result.ordinary_tax == 5_216.0
    assert result.preferential_tax == 1_256.25
    assert result.pre_credit_tax == 6_472.25


def test_preferential_income_at_zero_rate() -> None:
    result = compute_federal_income_tax(
        single_unit(wages_w2=20_000, long_term_capital_gain_loss=10_000),
        build_policy("federal", "income", 2024),
    )
    assert result.taxable_income == 15_400.0
    assert result.preferential_taxable_income == 10_000.0
    assert result.preferential_tax == 0.0
    assert result.ordinary_tax == 540.0


def test_capital_loss_limit_and_carryforward() -> None:
    result = compute_federal_income_tax(
        single_unit(
            wages_w2=60_000,
            short_term_capital_gain_loss=-5_000,
            long_term_capital_gain_loss=-1_000,
        ),
        build_policy("federal", "income", 2024),
    )
    capital = result.capital_gains
    assert capital.allowed_loss == 3_000.0
    assert capital.carryforward_short_term == 3_000.0
    assert capital.carryforward_long_term == 0.0
    assert result.agi == 57_000.0


def test_capital_loss_under_limit_is_fully_deducted() -> None:
    capital = compute_federal_income_tax(
        single_unit(wages_w2=60_000, short_term_capital_gain_loss=-2_000),
        build_policy("federal", "income", 2024),
    ).capital_gains
    assert capital.allowed_loss == 2_000.0
    assert capital.carryforward_short_term == 0.0


def test_short_gain_offsets_long_loss() -> None:
    capital = compute_federal_income_tax(
        single_unit(
            wages_w2=60_000,
            short_term_capital_gain_loss=5_000,
            long_term_capital_gain_loss=-8_000,
        ),
        build_policy("federal", "income", 2024),
    ).capital_gains
    assert capital.net_short_term == 0.0
    assert capital.net_long_term == -3_000.0
    assert capital.ordinary_capital_gain == 0.0
    assert capital.preferential_income == 0.0
    assert capital.allowed_loss == 3_000.0
    assert capital.carryforward_short_term == 0.0
    assert capital.carryforward_long_term == 0.0


def test_long_term_carryforward_reduces_preferential_gain() -> None:
    capital = compute_federal_income_tax(
        single_unit(
            wages_w2=60_000,
            long_term_capital_gain_loss=10_000,
            long_term_capital_loss_carryforward=4_000,
        ),
        build_policy("federal", "income", 2024),
    ).capital_gains
    assert capital.net_long_term == 6_000.0
    assert capital.preferential_income == 6_000.0


def test_mfs_capital_loss_limit() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.MARRIED_SEPARATE,
        primary=Person(age=40),
        spouse=Person(age=40),
        income=Income(
            wages_w2=60_000,
            short_term_capital_gain_loss=-5_000,
        ),
    )
    capital = compute_federal_income_tax(
        unit, build_policy("federal", "income", 2024)
    ).capital_gains
    assert capital.allowed_loss == 1_500.0
    assert capital.carryforward_short_term == 3_500.0


def test_qualified_dividends_survive_capital_loss() -> None:
    result = compute_federal_income_tax(
        single_unit(
            wages_w2=60_000,
            ordinary_dividends=2_000,
            qualified_dividends=2_000,
            short_term_capital_gain_loss=-5_000,
        ),
        build_policy("federal", "income", 2024),
    )
    assert result.capital_gains.preferential_income == 2_000.0
    assert result.capital_gains.allowed_loss == 3_000.0
    assert result.agi == 59_000.0


def test_capital_loss_carryforward_round_trip() -> None:
    policy = build_policy("federal", "income", 2024)
    first = compute_federal_income_tax(
        single_unit(wages_w2=60_000, short_term_capital_gain_loss=-10_000),
        policy,
    ).capital_gains
    assert first.allowed_loss == 3_000.0
    assert first.carryforward_short_term == 7_000.0

    # Feed the reported carryforward back in as next year's input.
    expected = [(3_000.0, 4_000.0), (3_000.0, 1_000.0), (1_000.0, 0.0)]
    carry = first.carryforward_short_term
    for allowed, remaining in expected:
        detail = compute_federal_income_tax(
            single_unit(
                wages_w2=60_000,
                short_term_capital_loss_carryforward=carry,
            ),
            policy,
        ).capital_gains
        assert detail.allowed_loss == allowed
        assert detail.carryforward_short_term == remaining
        carry = detail.carryforward_short_term


def test_coverage_reports_partial_inputs() -> None:
    policies = {"Fed": build_policy("federal", "income", 2024)}
    unit = single_unit(
        wages_w2=100_000,
        other_sched_1=5_000,
        tax_exempt_interest=1_000,
        taxable_social_security=2_000,
    )
    unit.dependents.append(Person(age=18))

    issues = check_coverage(unit, policies)
    codes = {issue.code for issue in issues}
    assert codes == {
        "other-sched-1-unmodeled",
        "amt-unmodeled",
        "social-security-taxability-unmodeled",
    }
    assert all(issue.severity == "warning" for issue in issues)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = compute_return(unit, policies)
    assert {issue.code for issue in result.coverage} == codes

    quiet = compute_return(unit, policies, coverage="off")
    assert quiet.coverage == ()


def test_refundable_ctc_is_flagged() -> None:
    unit = single_unit(wages_w2=10_000)
    unit.dependents.append(Person(age=5, relationship="child"))
    policies = {"Fed": build_policy("federal", "income", 2024)}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = compute_return(unit, policies)
    assert "refundable-ctc-unmodeled" in {
        issue.code for issue in result.coverage
    }
    assert result.parts["Fed"] == 0.0


def test_ctc_phaseout_reduces_the_family_credit() -> None:
    unit = single_unit(wages_w2=210_000)
    unit.dependents.append(Person(age=5, relationship="child"))
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    credits = result.credits
    assert credits.qualifying_children == 1
    assert credits.family_credit_before_phaseout == 2_000.0
    # $10,000 over the $200,000 threshold = 10 increments x $50.
    assert credits.family_credit_phaseout == 500.0
    assert credits.family_credit == 1_500.0
    assert result.total_credits == 1_500.0


def test_ctc_phaseout_rounds_up_partial_thousands() -> None:
    unit = single_unit(wages_w2=200_500)
    unit.dependents.append(Person(age=5, relationship="child"))
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    # $500 over the threshold is one $1,000 increment.
    assert result.credits.family_credit_phaseout == 50.0
    assert result.credits.family_credit == 1_950.0


def test_other_dependent_credit_matches_the_spreadsheet() -> None:
    unit = single_unit(wages_w2=100_000)
    unit.dependents = [
        Person(age=17, relationship="child"),
        Person(age=19, relationship="child"),
    ]
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    credits = result.credits
    assert credits.qualifying_children == 0
    assert credits.other_dependents == 2
    assert credits.child_credit_before_phaseout == 0.0
    assert credits.other_dependent_credit_before_phaseout == 1_000.0
    assert credits.family_credit == 1_000.0
    assert result.total_credits == 1_000.0


def test_mixed_child_and_other_dependent() -> None:
    unit = single_unit(wages_w2=100_000)
    unit.dependents = [
        Person(age=5, relationship="child"),
        Person(age=18, relationship="child"),
    ]
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    credits = result.credits
    assert credits.qualifying_children == 1
    assert credits.other_dependents == 1
    assert credits.child_credit_before_phaseout == 2_000.0
    assert credits.other_dependent_credit_before_phaseout == 500.0
    assert credits.family_credit == 2_500.0


def test_other_dependent_credit_is_part_of_the_phaseout() -> None:
    unit = single_unit(wages_w2=210_000)
    unit.dependents = [
        Person(age=17, relationship="child"),
        Person(age=19, relationship="child"),
    ]
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    # The $1,000 family credit is reduced by $500, not by a separate ODC rule.
    assert result.credits.family_credit_before_phaseout == 1_000.0
    assert result.credits.family_credit_phaseout == 500.0
    assert result.credits.family_credit == 500.0


def test_section_199a_reit_deduction() -> None:
    unit = single_unit(
        wages_w2=100_000,
        ordinary_dividends=5_000,
        qualified_reit_income=2_000,
    )
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    assert result.agi == 105_000.0
    # 20% x 2,000 REIT income, well inside the overall limitation.
    assert result.section_199a_deduction == 400.0
    assert result.taxable_income == 90_000.0


def test_section_199a_limit_uses_net_capital_gain() -> None:
    unit = single_unit(
        wages_w2=10_000,
        ordinary_dividends=20_000,
        qualified_reit_income=20_000,
        long_term_capital_gain_loss=50_000,
    )
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    assert result.agi == 80_000.0
    # 20% x (65,400 taxable before QBI - 50,000 net capital gain) = 3,080,
    # which is below the tentative 20% x 20,000 = 4,000.
    assert result.section_199a_deduction == 3_080.0
    assert result.taxable_income == 62_320.0


def test_foreign_tax_credit_is_applied() -> None:
    unit = single_unit(wages_w2=100_000)
    unit.foreign_tax_credit = 500
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    assert result.credits.foreign_tax_credit == 500.0
    assert result.credits.allowed == 500.0
    assert result.total_credits == 500.0


def test_foreign_tax_credit_is_limited_to_tax() -> None:
    unit = single_unit(wages_w2=10_000)
    unit.foreign_tax_credit = 500
    result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    assert result.pre_credit_tax == 0.0
    assert result.credits.foreign_tax_credit == 500.0
    assert result.credits.allowed == 0.0
    assert result.total_credits == 0.0


def test_credit_and_reit_parameters_resolve() -> None:
    policy = build_policy("federal", "income", 2024)
    assert param(policy, "child_credit_phaseout_start", "single") == 200_000
    assert (
        param(policy, "child_credit_phaseout_start", "married_joint")
        == 400_000
    )
    assert param(policy, "child_credit_phaseout_step") == 1_000
    assert param(policy, "child_credit_phaseout_reduction") == 50
    assert param(policy, "other_dependent_credit_amount") == 500
    assert param(policy, "section_199a_rate") == 0.20


def test_reit_and_foreign_credit_input_validation() -> None:
    try:
        Income(ordinary_dividends=1_000, qualified_reit_income=2_000)
    except ValueError as exc:
        assert "qualified_reit_income" in str(exc)
    else:
        raise AssertionError("expected REIT income above dividends to raise")

    try:
        Income(qualified_reit_income=-1)
    except ValueError as exc:
        assert "qualified_reit_income" in str(exc)
    else:
        raise AssertionError("expected negative REIT income to raise")

    try:
        TaxUnit(
            filing_status=FilingStatus.SINGLE,
            primary=Person(age=40),
            income=Income(),
            foreign_tax_credit=-1,
        )
    except ValueError as exc:
        assert "foreign_tax_credit" in str(exc)
    else:
        raise AssertionError("expected negative foreign credit to raise")


def test_foreign_tax_credit_coverage() -> None:
    unit = single_unit(wages_w2=100_000)
    unit.foreign_tax_credit = 500
    policies = {"Fed": build_policy("federal", "income", 2024)}
    codes = {issue.code for issue in check_coverage(unit, policies)}
    assert "foreign-tax-credit-limit-unmodeled" in codes


def test_spreadsheet_like_return_with_odc_reit_and_ftc() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.MARRIED_JOINT,
        primary=Person(age=59),
        spouse=Person(age=56),
        dependents=[
            Person(age=22, full_time_student=True),
            Person(age=19, full_time_student=True),
        ],
        income=Income(
            wages_w2=69_913,
            qualified_dividends=39_434,
            taxable_interest=4_474,
            ordinary_dividends=53_134,
            long_term_capital_gain_loss=99_650,
            other_sched_1=163,
            qualified_reit_income=2_350,
        ),
        foreign_tax_credit=484,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = compute_federal_income_tax(
            unit, build_policy("federal", "income", 2024)
        )

    # The two dependents are 17 or older, so they produce the $500 ODC each.
    assert result.credits.qualifying_children == 0
    assert result.credits.other_dependent_credit_before_phaseout == 1_000.0
    assert result.credits.family_credit == 1_000.0
    assert result.credits.foreign_tax_credit == 484.0
    assert result.credits.allowed == 1_484.0
    # 20% x 2,350 qualified REIT income.
    assert result.section_199a_deduction == 470.0


def test_coverage_mode_is_validated() -> None:
    unit = single_unit(wages_w2=100_000)
    policies = {"Fed": build_policy("federal", "income", 2024)}
    try:
        compute_return(unit, policies, coverage="nope")
    except ValueError as exc:
        assert "coverage" in str(exc)
    else:
        raise AssertionError("expected ValueError for an unknown coverage mode")


def test_income_input_validation() -> None:
    try:
        Income(ordinary_dividends=10, qualified_dividends=20)
    except ValueError as exc:
        assert "qualified_dividends" in str(exc)
    else:
        raise AssertionError("expected qualified dividends above ordinary to raise")

    for field in (
        "short_term_capital_loss_carryforward",
        "long_term_capital_loss_carryforward",
    ):
        try:
            Income(**{field: -1})
        except ValueError as exc:
            assert field in str(exc)
        else:
            raise AssertionError(f"expected negative {field} to raise")


def test_unsupported_input_error_message() -> None:
    error = UnsupportedInputError([
        CoverageIssue(
            code="x-unmodeled", detail="not modeled", severity="error"
        )
    ])
    assert "x-unmodeled" in str(error)
    assert error.issues[0].code == "x-unmodeled"


def test_age_65_stops_the_calculation() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=65, blind=True),
        income=Income(wages_w2=100_000),
    )
    policies = {"Fed": build_policy("federal", "income", 2024)}

    try:
        compute_return(unit, policies)
    except UnsupportedInputError as exc:
        assert "age-65-additional-deduction-unmodeled" in str(exc)
        assert "blind-additional-deduction-unmodeled" in str(exc)
    else:
        raise AssertionError("expected an unsupported-input error")

    # Exploratory mode computes anyway and reports the issues.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = compute_return(unit, policies, coverage="warn")
    assert {
        "age-65-additional-deduction-unmodeled",
        "blind-additional-deduction-unmodeled",
    } <= {issue.code for issue in result.coverage}


def deduction_policy(**overrides) -> Policy:
    """A 2026 policy with the Schedule A parameters, for rule-level tests."""
    parameters = {
        "standard_deduction": {"single": [16100]},
        "brackets": {"single": [
            (0.10, 12400),
            (0.12, 50400),
            (0.22, 105700),
            (0.24, 201775),
            (0.32, 256225),
            (0.35, 640600),
            (0.37, float("inf")),
        ]},
        "medical_expense_floor": {"default": [0.075]},
        "salt_cap": {"single": [40400]},
        "salt_cap_phaseout_threshold": {"single": [505000]},
        "salt_cap_phaseout_rate": {"default": [0.30]},
        "salt_cap_floor": {"single": [10000]},
        "charitable_cash_limit": {"default": [0.60]},
        "charitable_floor": {"default": [0.005]},
        "itemized_deduction_limit_rate": {"default": [2 / 37]},
    }
    parameters.update(overrides)
    return Policy(
        year=2026,
        jurisdiction="federal",
        tax="income",
        parameters=parameters,
    )


def test_itemized_deductions_beat_the_standard_deduction() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=200_000),
        itemized=ItemizedDeductions(
            state_local_income_taxes=12_000,
            real_estate_taxes=8_000,
            mortgage_interest=15_000,
            cash_contributions_50pct_orgs=10_000,
        ),
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    deductions = result.deductions
    assert deductions is not None
    assert deductions.standard == 14_600.0
    assert deductions.state_local_taxes == 10_000.0
    assert deductions.mortgage_interest == 15_000.0
    assert deductions.charitable == 10_000.0
    assert deductions.itemized == 35_000.0
    assert deductions.used == 35_000.0
    assert deductions.is_itemizing
    assert result.taxable_income == 165_000.0
    assert result.pre_credit_tax == 32_642.5


def test_standard_deduction_wins_when_itemized_is_smaller() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
        itemized=ItemizedDeductions(state_local_income_taxes=2_000),
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = compute_federal_income_tax(unit, build_policy("federal", "income", 2024))

    assert result.deductions.itemized == 2_000.0
    assert result.deductions.used == 14_600.0
    assert not result.deductions.is_itemizing
    assert result.taxable_income == 85_400.0


def test_medical_expenses_use_the_agi_floor() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
        itemized=ItemizedDeductions(medical_dental_expenses=20_000),
    )
    # 20,000 - 7.5% x 100,000
    assert compute_deductions(
        unit, build_policy("federal", "income", 2024), 100_000
    ).medical == 12_500.0


def test_salt_cap_phases_down_for_high_income() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=550_000),
        itemized=ItemizedDeductions(state_local_income_taxes=48_000),
    )
    # 40,400 - 30% x (550,000 - 505,000)
    detail = compute_deductions(unit, deduction_policy(), 550_000)
    assert detail.state_local_taxes == 26_900.0


def test_charitable_floor_and_section_68_limitation() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=700_000),
        itemized=ItemizedDeductions(
            state_local_income_taxes=50_000,
            mortgage_interest=40_000,
            cash_contributions_50pct_orgs=19_600,
        ),
    )
    detail = compute_deductions(unit, deduction_policy(), 700_000)

    # SALT phases down to the $10,000 floor.
    assert detail.state_local_taxes == 10_000.0
    # 19,600 - 0.5% x 700,000
    assert detail.charitable == 16_100.0
    # 2/37 x (700,000 - 640,600), capped at the deductions themselves.
    assert round(detail.limitation, 2) == 3_210.81
    assert round(detail.itemized, 2) == 62_889.19


def test_itemized_parameters_resolve_from_the_catalog() -> None:
    policy = build_policy("federal", "income", 2024)
    assert param(policy, "salt_cap", "single") == 10_000
    assert param(policy, "salt_cap", "married_separate") == 5_000
    assert param(policy, "medical_expense_floor") == 0.075
    assert param(policy, "charitable_cash_limit") == 0.60
    # Provisions that start later are absent, not defaulted.
    assert optional_param(policy, "salt_cap_phaseout_threshold") is None
    assert optional_param(policy, "itemized_deduction_limit_rate") is None


def test_itemized_deductions_reject_negative_amounts() -> None:
    try:
        ItemizedDeductions(medical_dental_expenses=-1)
    except ValueError as exc:
        assert "medical_dental_expenses" in str(exc)
    else:
        raise AssertionError("expected a negative deduction to raise")


def test_itemized_coverage_checks() -> None:
    policies = {"Fed": build_policy("federal", "income", 2024)}
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
        itemized=ItemizedDeductions(
            mortgage_interest=10_000,
            noncash_contributions=5_000,
        ),
    )
    codes = {issue.code for issue in check_coverage(unit, policies)}
    assert codes == {
        "mortgage-debt-limit-unmodeled",
        "noncash-charity-limit-unmodeled",
    }

    unit.itemized = ItemizedDeductions(casualty_theft_losses=1_000)
    try:
        compute_return(unit, policies)
    except UnsupportedInputError as exc:
        assert "casualty-loss-unmodeled" in str(exc)
    else:
        raise AssertionError("expected an unsupported casualty loss")


def test_mn_tax_from_federal_agi() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 100_000
    )
    assert result.federal_agi == 100_000.0
    assert result.standard_deduction == 14_575.0
    assert result.mn_taxable_income == 85_425.0
    # 31,690 x 5.35% + (85,425 - 31,690) x 6.8%
    assert round(result.tax, 2) == 5_349.40


def test_mn_subtracts_us_treasury_interest() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(
            wages_w2=100_000,
            taxable_interest=10_000,
            us_treasury_interest=4_000,
        ),
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 110_000
    )
    assert result.treasury_subtraction == 4_000.0
    assert result.mn_taxable_income == 91_425.0
    assert round(result.tax, 2) == 5_757.40


def test_mn_subtracts_us_treasury_dividends() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(
            wages_w2=100_000,
            ordinary_dividends=10_000,
            us_treasury_dividends=4_000,
        ),
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 110_000
    )
    assert result.treasury_subtraction == 4_000.0
    assert result.mn_taxable_income == 91_425.0


def test_mn_subtracts_both_treasury_sources() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(
            wages_w2=100_000,
            taxable_interest=10_000,
            us_treasury_interest=2_000,
            ordinary_dividends=10_000,
            us_treasury_dividends=4_000,
        ),
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 120_000
    )
    assert result.treasury_subtraction == 6_000.0
    assert result.mn_taxable_income == 99_425.0


def test_mn_limitation_uses_federal_agi_before_subtractions() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(
            wages_w2=250_000,
            taxable_interest=50_000,
            us_treasury_interest=50_000,
        ),
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 300_000
    )
    # The worksheet uses Form M1 line 1 (federal AGI), not MN AGI after the
    # Treasury subtraction: 3% x (300,000 - 232,500).
    assert result.standard_deduction_limitation == 2_025.0
    assert result.mn_taxable_income == 237_450.0


def test_mn_standard_deduction_limitation() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=300_000),
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 300_000
    )
    # 3% x (300,000 - 232,500), below the 80% cap.
    assert result.standard_deduction_limitation == 2_025.0
    assert result.standard_deduction == 12_550.0
    assert result.mn_taxable_income == 287_450.0
    assert round(result.tax, 2) == 22_896.57


def test_mn_dependent_exemption_phaseout() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=300_000),
        dependents=[Person(age=5)],
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 300_000
    )
    # 5,050 total; 67,450 over the threshold / 2,500 = 27 steps x 2%.
    assert result.dependent_exemptions_before_phaseout == 5_050.0
    assert result.dependent_exemption_phaseout == 2_727.0
    assert result.dependent_exemptions == 2_323.0
    assert result.mn_taxable_income == 285_127.0


def test_mn_mfs_thresholds_are_halved() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.MARRIED_SEPARATE,
        primary=Person(age=40),
        spouse=Person(age=40),
        income=Income(wages_w2=150_000),
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 150_000
    )
    # 3% x (150,000 - 116,250), below the 80% cap.
    assert result.standard_deduction_limitation == 1_012.5
    assert result.standard_deduction == 13_562.5


def test_mn_tax_is_an_addon() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
    )
    policies = {
        "Fed": build_policy("federal", "income", 2024),
        "MN": build_policy("MN", "income", 2024),
    }
    result = compute_return(unit, policies)
    assert round(result.parts["MN"], 2) == 5_349.40
    assert round(
        result.total_tax,
        2,
    ) == round(result.parts["Fed"] + result.parts["MN"], 2)
    assert isinstance(result.detail["MN"], MNIncomeResult)
    assert result.detail["MN"].mn_taxable_income == 85_425.0


def test_mn_coverage_checks() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(
            wages_w2=100_000,
            taxable_social_security=5_000,
            tax_exempt_interest=2_000,
        ),
        itemized=ItemizedDeductions(mortgage_interest=10_000),
    )
    policies = {
        "Fed": build_policy("federal", "income", 2024),
        "MN": build_policy("MN", "income", 2024),
    }
    codes = {issue.code for issue in check_coverage(unit, policies)}
    assert {
        "mn-itemized-deductions-unmodeled",
        "mn-social-security-subtraction-unmodeled",
        "mn-additions-unmodeled",
        "mn-amt-unmodeled",
    } <= codes


def test_mn_2025_and_later_fail_loudly() -> None:
    for year in (2025, 2026, 2027):
        try:
            build_policy("MN", "income", year)
        except NoEffectiveVersionError as exc:
            assert str(year) in str(exc)
        else:
            raise AssertionError(
                f"expected {year} Minnesota data to be unavailable"
            )


def test_us_treasury_interest_cannot_exceed_taxable_interest() -> None:
    try:
        Income(taxable_interest=1_000, us_treasury_interest=2_000)
    except ValueError as exc:
        assert "us_treasury_interest" in str(exc)
    else:
        raise AssertionError("expected treasury interest above taxable to raise")


def test_us_treasury_dividends_cannot_exceed_ordinary_dividends() -> None:
    try:
        Income(ordinary_dividends=1_000, us_treasury_dividends=2_000)
    except ValueError as exc:
        assert "us_treasury_dividends" in str(exc)
    else:
        raise AssertionError(
            "expected treasury dividends above ordinary dividends to raise"
        )


def test_us_treasury_dividends_do_not_change_federal_agi() -> None:
    policy = build_policy("federal", "income", 2024)

    def make_unit(us_treasury_dividends: float) -> TaxUnit:
        return TaxUnit(
            filing_status=FilingStatus.SINGLE,
            primary=Person(age=40),
            income=Income(
                wages_w2=100_000,
                ordinary_dividends=10_000,
                us_treasury_dividends=us_treasury_dividends,
            ),
        )

    base = compute_federal_income_tax(make_unit(0.0), policy)
    marked = compute_federal_income_tax(make_unit(4_000.0), policy)

    assert marked.agi == base.agi
    assert marked.net_tax == base.net_tax


def test_bracket_fill_helper() -> None:
    from taxcalc.rules.brackets import bracket_tax_and_fills

    tax, fills = bracket_tax_and_fills(
        30_000,
        [(0.10, 10_000), (0.20, 20_000), (0.30, float("inf"))],
    )
    assert tax == 6_000.0
    assert fills == (
        BracketFill(0.10, 0, 10_000, 10_000.0, 0.0),
        BracketFill(0.20, 10_000, 20_000, 10_000.0, 0.0),
        BracketFill(0.30, 20_000, float("inf"), 10_000.0, float("inf")),
    )

    # Preferential income starts stacking above ordinary income.
    tax, fills = bracket_tax_and_fills(
        15_000,
        [(0.0, 20_000), (0.15, float("inf"))],
        starting_at=15_000,
    )
    assert tax == 1_500.0
    assert fills[0].income == 5_000.0
    assert fills[0].unfilled == 0.0
    assert fills[1].income == 10_000.0
    assert fills[1].unfilled == float("inf")

    # Excess above a finite top limit gets an open-ended overflow row.
    tax, fills = bracket_tax_and_fills(
        300, [(0.10, 100), (0.20, 200)]
    )
    assert tax == 50.0
    assert len(fills) == 3
    assert fills[-1] == BracketFill(
        0.20, 200, float("inf"), 100.0, float("inf")
    )


def test_marginal_rate_helper() -> None:
    from taxcalc.rules.brackets import marginal_rate

    brackets = [(0.10, 100), (0.20, 200), (0.30, float("inf"))]
    assert marginal_rate(0, brackets) == 0.10
    assert marginal_rate(99, brackets) == 0.10
    # At an exact boundary the next dollar falls in the next bracket.
    assert marginal_rate(100, brackets) == 0.20
    assert marginal_rate(200, brackets) == 0.30
    assert marginal_rate(1_000_000, brackets) == 0.30

    finite_top = [(0.10, 100), (0.20, 200)]
    assert marginal_rate(200, finite_top) == 0.20
    assert marginal_rate(300, finite_top) == 0.20


def test_federal_income_bracket_fills() -> None:
    result = compute_federal_income_tax(
        single_unit(wages_w2=60_000, long_term_capital_gain_loss=10_000),
        build_policy("federal", "income", 2024),
    )

    ordinary = result.ordinary_bracket_fills
    assert len(ordinary) == 7
    assert ordinary[0] == BracketFill(0.10, 0, 11_600, 11_600.0, 0.0)
    assert ordinary[1] == BracketFill(
        0.12, 11_600, 47_150, 33_800.0, 1_750.0
    )
    assert ordinary[2] == BracketFill(
        0.22, 47_150, 100_525, 0.0, 53_375.0
    )
    assert ordinary[-1].upper == float("inf")
    assert ordinary[-1].unfilled == float("inf")

    capital = result.capital_gain_bracket_fills
    assert len(capital) == 3
    # 45,400 ordinary + 10,000 preferential = 55,400 total taxable income.
    assert capital[0] == BracketFill(0.0, 0, 47_025, 1_625.0, 0.0)
    assert capital[1] == BracketFill(
        0.15, 47_025, 518_900, 8_375.0, 463_500.0
    )
    assert capital[2] == BracketFill(
        0.20, 518_900, float("inf"), 0.0, float("inf")
    )
    assert sum(item.income for item in capital) == (
        result.preferential_taxable_income
    )
    assert result.ordinary_marginal_rate == 0.12
    assert result.capital_gain_marginal_rate == 0.15


def test_marginal_rates_at_boundaries() -> None:
    policy = build_policy("federal", "income", 2024)

    zero = compute_federal_income_tax(single_unit(), policy)
    assert zero.ordinary_marginal_rate == 0.10
    assert zero.capital_gain_marginal_rate == 0.0

    # Standard deduction 14,600 + ordinary taxable 11,600 = 26,200 wages,
    # exactly the top of the 10% bracket.
    ordinary_boundary = compute_federal_income_tax(
        single_unit(wages_w2=26_200), policy
    )
    assert ordinary_boundary.ordinary_taxable_income == 11_600.0
    assert ordinary_boundary.ordinary_marginal_rate == 0.12

    # Total taxable income exactly at the top of the 0% capital-gains band:
    # the next dollar of preferential income is stacked in the 15% band.
    gains_boundary = compute_federal_income_tax(
        single_unit(wages_w2=61_625), policy
    )
    assert gains_boundary.taxable_income == 47_025.0
    assert gains_boundary.capital_gain_marginal_rate == 0.15


def test_mn_income_bracket_fills() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
    )
    result = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 100_000
    )
    assert result.bracket_fills == (
        BracketFill(0.0535, 0, 31_690, 31_690.0, 0.0),
        BracketFill(0.0680, 31_690, 104_090, 53_735.0, 18_665.0),
        BracketFill(0.0785, 104_090, 193_240, 0.0, 89_150.0),
        BracketFill(0.0985, 193_240, float("inf"), 0.0, float("inf")),
    )
    assert result.marginal_rate == 0.068

    # Exactly at the top of the first MN bracket: next dollar moves to 6.8%.
    boundary = compute_mn_income(
        unit, build_policy("MN", "income", 2024), 31_690 + 14_575
    )
    assert boundary.mn_taxable_income == 31_690.0
    assert boundary.marginal_rate == 0.068


def test_ruleset_without_fills_stays_compatible() -> None:
    from taxcalc.rules import federal_income
    from taxcalc.rules.rulesets import RuleSet

    base = get_ruleset(build_policy("federal", "income", 2024))

    def old_style_pre_credit(unit, policy, taxable_income, capital):
        result = federal_income.compute_pre_credit_tax(
            unit, policy, taxable_income, capital
        )
        return PreCreditTax(
            ordinary_taxable_income=result.ordinary_taxable_income,
            preferential_taxable_income=result.preferential_taxable_income,
            ordinary_tax=result.ordinary_tax,
            preferential_tax=result.preferential_tax,
        )

    ruleset = RuleSet(
        effective=base.effective,
        compute_agi=base.compute_agi,
        compute_taxable_income=base.compute_taxable_income,
        compute_pre_credit_tax=old_style_pre_credit,
        compute_credits=base.compute_credits,
    )
    pack = LawPack(
        name="old-ruleset",
        authoritative=True,
        provenance="compatibility test pack",
        catalog=EXAMPLE_PACK.catalog,
        rule_sets={("federal", "income"): [ruleset]},
        addon_taxes={},
        combiners=EXAMPLE_PACK.combiners,
    )
    result = compute_return(
        single_unit(wages_w2=100_000),
        {"Fed": build_policy("federal", "income", 2024, pack=pack)},
        pack=pack,
    )
    assert result.detail["Fed"].ordinary_bracket_fills == ()
    assert result.detail["Fed"].capital_gain_bracket_fills == ()
    assert result.detail["Fed"].ordinary_marginal_rate is None
    assert result.detail["Fed"].capital_gain_marginal_rate is None


def test_bracket_fills_in_report() -> None:
    unit = single_unit(wages_w2=60_000, long_term_capital_gain_loss=10_000)
    result = compute_return(
        unit,
        {
            "Fed": build_policy("federal", "income", 2024),
            "niit": build_policy("federal", "niit", 2024),
            "MN": build_policy("MN", "income", 2024),
        },
    )
    report = format_return_report(result)
    assert "Ordinary bracket fills:" in report
    assert "Capital gain bracket fills:" in report
    assert "Bracket fills:" in report
    assert "Rate: 0.00%" in report
    assert "Rate: 3.80%" in report
    assert "Upper: unlimited" in report
    assert "Unfilled: unlimited" in report
    assert "Remaining before threshold:" in report
    assert "Remaining net investment income:" in report
    assert "Ordinary marginal rate: 12.00%" in report
    assert "Capital gain marginal rate: 15.00%" in report
    assert "Marginal rate: 6.80%" in report


def test_format_return_report_sections_and_totals() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
    )
    policies = {
        "Fed": build_policy("federal", "income", 2024),
        "niit": build_policy("federal", "niit", 2024),
        "MN": build_policy("MN", "income", 2024),
    }
    result = compute_return(unit, policies)
    report = format_return_report(result)

    assert "Tax return — 2024" in report
    assert "Fed:" in report
    assert "niit:" in report
    assert "MN:" in report
    assert "AGI:" in report
    assert "Total tax:" in report


def test_format_return_report_renders_nested_detail() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(
            wages_w2=100_000,
            ordinary_dividends=5_000,
            long_term_capital_gain_loss=50_000,
        ),
        dependents=[Person(age=18, relationship="child")],
    )
    result = compute_return(
        unit, {"Fed": build_policy("federal", "income", 2024)}
    )
    report = format_return_report(result)

    assert "Deductions:" in report
    assert "Capital gains:" in report
    assert "Credits:" in report


def test_format_return_report_includes_coverage() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000, other_sched_1=100),
    )
    result = compute_return(
        unit,
        {"Fed": build_policy("federal", "income", 2024)},
        coverage="warn",
    )
    report = format_return_report(result)

    assert "Coverage:" in report
    assert "other-sched-1-unmodeled" in report


def test_format_return_report_marks_non_authoritative_pack() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = compute_return(
            unit,
            {"Fed": build_policy("federal", "income", 2024)},
            coverage="off",
        )
    report = format_return_report(result)

    assert "(not authoritative)" in report


def test_format_return_report_include_zero() -> None:
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
    )
    result = compute_return(
        unit, {"Fed": build_policy("federal", "income", 2024)}
    )

    concise = format_return_report(result)
    full = format_return_report(result, include_zero=True)

    assert "Preferential taxable income:" not in concise
    assert "Preferential taxable income:" in full


def test_format_return_report_accepts_new_addon_without_changes() -> None:
    @dataclass
    class SurtaxDetail:
        base: float = 0.0
        rate: float = 0.0

    def compute_surtax(unit, policy, income_result):
        return AddonTaxResult(
            amount=100.0,
            detail=SurtaxDetail(base=income_result.agi, rate=0.01),
        )

    pack = LawPack(
        name="report-test",
        authoritative=True,
        provenance="report test pack",
        catalog=EXAMPLE_PACK.catalog,
        rule_sets=EXAMPLE_PACK.rule_sets,
        addon_taxes={"surtax": compute_surtax},
        combiners=EXAMPLE_PACK.combiners,
    )
    unit = TaxUnit(
        filing_status=FilingStatus.SINGLE,
        primary=Person(age=40),
        income=Income(wages_w2=100_000),
    )
    result = compute_return(
        unit,
        {
            "Fed": build_policy("federal", "income", 2024, pack=pack),
            "surtax": Policy(year=2024, jurisdiction="federal", tax="surtax"),
        },
        pack=pack,
    )
    report = format_return_report(result)

    assert "surtax:" in report
    assert "Base:" in report
    assert "Rate:" in report


def main() -> None:
    tests = [
        test_resolve_by_year,
        test_missing_year_raises,
        test_overlap_raises,
        test_build_policy,
        test_missing_parameter,
        test_unknown_override,
        test_later_parameter_is_absent_earlier,
        test_income_2023_regression,
        test_income_2024,
        test_niit,
        test_niit_detail_reports_both_limits,
        test_income_1040_lines,
        test_capital_gain_netting_and_preferential_rates,
        test_preferential_income_at_zero_rate,
        test_capital_loss_limit_and_carryforward,
        test_capital_loss_under_limit_is_fully_deducted,
        test_short_gain_offsets_long_loss,
        test_long_term_carryforward_reduces_preferential_gain,
        test_mfs_capital_loss_limit,
        test_qualified_dividends_survive_capital_loss,
        test_capital_loss_carryforward_round_trip,
        test_coverage_reports_partial_inputs,
        test_refundable_ctc_is_flagged,
        test_ctc_phaseout_reduces_the_family_credit,
        test_ctc_phaseout_rounds_up_partial_thousands,
        test_other_dependent_credit_matches_the_spreadsheet,
        test_mixed_child_and_other_dependent,
        test_other_dependent_credit_is_part_of_the_phaseout,
        test_section_199a_reit_deduction,
        test_section_199a_limit_uses_net_capital_gain,
        test_foreign_tax_credit_is_applied,
        test_foreign_tax_credit_is_limited_to_tax,
        test_credit_and_reit_parameters_resolve,
        test_reit_and_foreign_credit_input_validation,
        test_foreign_tax_credit_coverage,
        test_spreadsheet_like_return_with_odc_reit_and_ftc,
        test_coverage_mode_is_validated,
        test_income_input_validation,
        test_unsupported_input_error_message,
        test_age_65_stops_the_calculation,
        test_itemized_deductions_beat_the_standard_deduction,
        test_standard_deduction_wins_when_itemized_is_smaller,
        test_medical_expenses_use_the_agi_floor,
        test_salt_cap_phases_down_for_high_income,
        test_charitable_floor_and_section_68_limitation,
        test_itemized_parameters_resolve_from_the_catalog,
        test_itemized_deductions_reject_negative_amounts,
        test_itemized_coverage_checks,
        test_mn_tax_from_federal_agi,
        test_mn_subtracts_us_treasury_interest,
        test_mn_subtracts_us_treasury_dividends,
        test_mn_subtracts_both_treasury_sources,
        test_mn_limitation_uses_federal_agi_before_subtractions,
        test_mn_standard_deduction_limitation,
        test_mn_dependent_exemption_phaseout,
        test_mn_mfs_thresholds_are_halved,
        test_mn_tax_is_an_addon,
        test_mn_coverage_checks,
        test_mn_2025_and_later_fail_loudly,
        test_us_treasury_interest_cannot_exceed_taxable_interest,
        test_us_treasury_dividends_cannot_exceed_ordinary_dividends,
        test_us_treasury_dividends_do_not_change_federal_agi,
        test_bracket_fill_helper,
        test_marginal_rate_helper,
        test_federal_income_bracket_fills,
        test_marginal_rates_at_boundaries,
        test_mn_income_bracket_fills,
        test_ruleset_without_fills_stays_compatible,
        test_bracket_fills_in_report,
        test_format_return_report_sections_and_totals,
        test_format_return_report_renders_nested_detail,
        test_format_return_report_includes_coverage,
        test_format_return_report_marks_non_authoritative_pack,
        test_format_return_report_include_zero,
        test_format_return_report_accepts_new_addon_without_changes,
        test_ruleset_reuse,
        test_ruleset_no_fallback,
        test_override_changes_result,
        test_example_pack_is_not_authoritative,
        test_return_carries_pack_identity,
        test_authoritative_pack_does_not_warn,
        test_pack_replaces_example_catalog,
        test_addon_tax_is_pluggable,
        test_missing_addon_tax_raises,
        test_load_pack,
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for test in tests:
            test()
            print(f"PASSED  {test.__name__}")
    print(f"\nAll {len(tests)} proto2 tests passed.")


if __name__ == "__main__":
    main()
