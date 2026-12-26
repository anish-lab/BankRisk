"""Independent exposure, credit-loss and loan-economics benchmarks."""

from datetime import date
from decimal import Decimal, localcontext

import pytest
from pydantic import ValidationError

from backend.app.analysis.credit_risk import CollateralInput
from backend.app.analysis.forecast import Input
from backend.app.analysis.loan_pricing import BankEconomicsInput
from backend.app.analysis.loan_structuring import LoanTerms, build_amortization_schedule
from backend.app.analysis.portfolio_risk import (
    Conversion,
    ExchangeRate,
    Facility,
    FacilityRisk,
    MaturityBucket,
    MonetaryBasis,
    PolicyLimit,
    PortfolioRequest,
    RiskHorizon,
    analyze_portfolio,
)

D = Decimal
AS_OF = date(2025, 3, 31)
YEAR_END = date(2026, 3, 31)
USD = MonetaryBasis(currency="USD", scale="units")


def assumption(value):
    return Input(
        value=value,
        source="manual",
        status="user_supplied",
        methodology="Test assumption",
    )


def credit(pd, lgd, horizon=None, future_ead=()):
    return FacilityRisk(
        horizon=horizon or RiskHorizon(),
        pd=tuple(map(assumption, pd)),
        lgd=tuple(map(assumption, lgd)),
        future_ead=future_ead,
    )


def loan(key, value, **changes):
    return Facility(
        **(
            {
                "facility_id": key,
                "borrower_id": key,
                "kind": "hypothetical",
                "money": USD,
                "committed": value,
                "outstanding": value,
                "ead": value,
                "undrawn": 0,
                "group_id": key,
                "sector": "Technology",
                "geography": "US",
                "security": "unsecured",
                "provenance": "Independent synthetic case",
            }
            | changes
        )
    )


def request(*facilities, **changes):
    return PortfolioRequest(valuation_date=AS_OF, facilities=facilities, **changes)


def limit(name, target, threshold, **changes):
    return PolicyLimit(
        **(
            {
                "limit_id": name,
                "target": target,
                "threshold": threshold,
                "measure": "share",
                "provenance": "Illustrative test policy",
            }
            | changes
        )
    )


def test_four_borrowers_exact_hhi_and_facility_losses():
    facilities = (
        loan("A", 400, risk=credit([".01"], [".50"])),
        loan("B", 300, risk=credit([".02"], [".40"])),
        loan("C", 200, risk=credit([".03"], [".30"])),
        loan("D", 100, risk=credit([".04"], [".20"])),
    )
    output = analyze_portfolio(
        request(*facilities, limits=(limit("single", "borrower", ".35"),))
    ).native[0]
    assert output.exposure.ead == 1000
    assert [row.share for row in output.groups["borrower"]] == list(
        map(D, [".4", ".3", ".2", ".1"])
    )
    assert output.concentration.top_n_borrowers == ("A", "B")
    assert output.concentration.top_n_share == D(".70")
    assert output.concentration.hhi_0_to_1 == D(".30")
    assert output.concentration.hhi_0_to_10000 == 3000
    with localcontext() as ctx:
        ctx.prec = 60
        assert output.concentration.effective_borrower_count == D(100) / 30
    assert output.groups["sector"][0].share == 1
    assert output.risk.expected_loss == 7
    assert [row.expected_loss for row in output.facilities] == list(
        map(D, ["2", "2.4", "1.8", ".8"])
    )
    assert output.risk.weighted_pd == D(".02")
    assert output.risk.weighted_lgd == D(".4")
    assert output.risk.loss_to_ead == D(".007")
    assert output.risk.coverage == 1
    assert output.policies[0].status == "breached"
    assert output.policies[0].headroom == D("-.05")
    assert output.policies[0].affected_exposure == 400
    assert output.policies[0].facility_ids == ("A",)
    assert (
        analyze_portfolio(request(*reversed(facilities))).native[0].concentration
        == output.concentration
    )


def test_group_and_borrower_rollups_include_unknown_in_denominator():
    output = analyze_portfolio(
        request(
            loan("A1", 120, borrower_id="A", group_id="G", undrawn=20, committed=140),
            loan("A2", 80, borrower_id="A", group_id="G"),
            loan("B1", 100, borrower_id="B", group_id="G"),
            loan("C1", 100, group_id=None, sector=None, geography=None, security=None),
            limits=(
                limit("group", "group", ".70"),
                limit("unknown", "sector", ".90"),
                limit("geo", "geography", ".80"),
            ),
        )
    ).native[0]
    assert (
        output.exposure.committed,
        output.exposure.outstanding,
        output.exposure.undrawn,
    ) == (420, 400, 20)
    assert output.groups["borrower"][0].exposure.ead == 200
    assert output.groups["group"][0].facility_ids == ("A1", "A2", "B1")
    assert output.groups["group"][0].share == D(".75")
    assert output.groups["group"][1].category is None
    assert output.groups["sector"][1].share == D(".25")
    assert [policy.status for policy in output.policies] == [
        "breached",
        "incomplete",
        "incomplete",
    ]
    assert output.policies[0].reason == "missing_classification"


def test_risk_missing_inputs_and_incompatible_conventions_have_separate_exposure():
    output = analyze_portfolio(
        request(
            loan("good", 400, risk=credit([".02"], [".5"])),
            loan("no-lgd", 100, risk=credit([".04"], [])),
            loan("no-pd", 150, risk=credit([], [".2"])),
            loan(
                "two-years",
                200,
                risk=credit([".02", ".03"], [".5", ".5"], RiskHorizon(years=2), (100,)),
            ),
            loan(
                "other-basis",
                150,
                risk=credit([".01"], [".5"], RiskHorizon(pd_basis="cumulative")),
            ),
            limits=(limit("el", "expected_loss", ".05"),),
        )
    ).native[0]
    assert output.risk.expected_loss is None
    assert (
        output.risk.known_loss,
        output.risk.known_exposure,
        output.risk.missing_risk_exposure,
    ) == (4, 400, 600)
    assert output.risk.coverage == D(".4")
    assert (output.risk.pd_covered_ead, output.risk.lgd_covered_ead) == (500, 550)
    assert output.risk.weighted_pd == D(".024")
    assert output.policies[0].status == "incomplete"
    assert next(
        row for row in output.facilities if row.facility.facility_id == "two-years"
    ).expected_loss == D("3.470")
    assert output.borrower_risk["two-years"].expected_loss is None


def test_lifetime_ecl_uses_explicit_future_exposure_and_survival():
    horizon = RiskHorizon(years=2)
    portfolio = request(
        loan("A", 200, risk=credit([".1", ".2"], [".4", ".5"], horizon, (100,))),
        risk_horizon=horizon,
    )
    result = analyze_portfolio(portfolio).native[0].risk
    assert result.expected_loss == 17  # 200*.1*.4 + 100*.9*.2*.5
    assert result.weighted_pd == D(".28")
    assert result.weighted_lgd is None
    assert result.loss_to_ead == D(".085")


def test_missing_ead_is_not_an_implied_zero_or_a_complete_denominator():
    result = analyze_portfolio(
        request(
            loan("A", 200, risk=credit([".1"], [".2"])),
            loan("B", 100, ead=None),
            limits=(limit("single", "borrower", ".95"),),
        )
    ).native[0]
    assert result.exposure.ead is None
    assert result.exposure.known_ead == 200
    assert result.exposure.missing_ead_committed == 100
    assert result.risk.coverage is None
    assert result.risk.expected_loss is None
    assert result.risk.known_loss == 4
    assert result.risk.missing_ead_committed == 100
    assert result.concentration.hhi_0_to_1 is None
    assert result.policies[0].status == "incomplete"


def test_collateral_recovery_reuses_phase4_without_double_counting():
    collateral = CollateralInput(
        market_value=assumption(100),
        haircut=assumption(".2"),
        recovery_costs=assumption(10),
    )
    row = loan(
        "A",
        100,
        security="secured",
        collateral_ref="allocated-1",
        collateral=collateral,
        risk=credit([".1"], []),
    )
    result = analyze_portfolio(request(row)).native[0]
    assert result.known_collateral_recovery == 70
    assert result.collateral_coverage == D(".7")
    assert result.risk.expected_loss == 3  # 100*.10*[(100-70)/100]
    with pytest.raises(ValidationError, match="Choose manual LGD"):
        loan(
            "B",
            100,
            security="secured",
            collateral_ref="allocated-2",
            collateral=collateral,
            risk=credit([".1"], [".1"]),
        )
    with pytest.raises(ValidationError, match="Duplicate"):
        request(row, row.model_copy(update={"facility_id": "other"}))


def priced(key, principal, rate, fee, funding, opex, pd, lgd, cap, **changes):
    schedule = build_amortization_schedule(
        LoanTerms(
            principal=principal,
            annual_interest_rate=rate,
            origination_date=AS_OF,
            tenure_months=12,
            upfront_fee=fee,
            structure="interest_only_bullet",
        )
    )
    economics = BankEconomicsInput(
        cost_of_funds_rate=assumption(funding),
        annual_operating_cost=assumption(opex),
        pd_values=(pd,),
        lgd_values=(lgd,),
        economic_capital_ratio=assumption(cap),
        cost_of_capital_rate=assumption(".10"),
    )
    return loan(
        key,
        principal,
        **(
            {
                "schedule": schedule,
                "maturity": YEAR_END,
                "economics": economics,
                "risk": credit([pd], [lgd]),
            }
            | changes
        ),
    )


def test_raroc_uses_aggregate_profit_and_capital_years_and_only_subtracts_loss_once():
    a = priced("A", 100, ".10", 2, ".02", 1, ".02", ".5", ".1", economic_capital=10)
    b = priced("B", 300, ".08", 0, ".03", 2, ".04", ".25", ".2", economic_capital=60)
    result = analyze_portfolio(
        request(a, b, limits=(limit("return", "raroc", ".27", measure="rate"),))
    ).native[0]
    p = result.profitability
    assert (p.interest, p.fees, p.funding_cost, p.operating_cost) == (34, 2, 11, 3)
    assert p.pricing_expected_loss == 4
    assert p.risk_adjusted_profit == 18
    assert p.allocated_capital_years == 70
    assert p.economic_capital == 70
    assert p.economic_profit == 11
    with localcontext() as ctx:
        ctx.prec = 60
        assert p.raroc == D(18) / 70
    assert result.policies[0].status == "breached"


def test_tax_basis_mismatch_leaves_compatible_contractual_cash_metrics():
    a = priced("A", 100, ".10", 2, ".02", 1, ".02", ".5", ".1")
    b = priced("B", 300, ".08", 0, ".03", 2, ".04", ".25", ".2")
    b = b.model_copy(
        update={
            "economics": b.economics.model_copy(update={"tax_rate": assumption(".25")})
        }
    )
    p = analyze_portfolio(request(a, b)).native[0].profitability
    assert p.interest == 34
    assert p.risk_adjusted_profit is None
    assert p.raroc is None
    assert not p.compatible


def test_seasoned_contract_reports_remaining_cash_flows_without_repricing():
    schedule = build_amortization_schedule(
        LoanTerms(
            principal=100,
            annual_interest_rate=".10",
            origination_date=date(2024, 3, 31),
            tenure_months=24,
            structure="equal_principal",
        )
    )
    row = loan(
        "A",
        50,
        schedule=schedule,
        maturity=YEAR_END,
        kind="contractual",
        contract_ref="test-contract",
        economics=BankEconomicsInput(
            cost_of_funds_rate=assumption(".01"),
            annual_operating_cost=assumption(1),
            pd_values=(".01", ".01"),
            lgd_values=(".5", ".5"),
        ),
    )
    result = analyze_portfolio(request(row)).native[0]
    assert [
        (payment.date, payment.principal, payment.interest)
        for payment in result.maturity.scheduled_repayments
    ] == [(YEAR_END, 50, 5)]
    assert result.profitability.raroc is None
    assert result.profitability.missing_facility_ids == ("A",)


def test_two_year_profit_uses_capital_years_instead_of_average_or_current_capital():
    schedule = build_amortization_schedule(
        LoanTerms(
            principal=100,
            annual_interest_rate=".10",
            origination_date=AS_OF,
            tenure_months=24,
            structure="interest_only_bullet",
        )
    )
    economics = BankEconomicsInput(
        cost_of_funds_rate=assumption(".02"),
        annual_operating_cost=assumption(1),
        pd_values=(".02", 0),
        lgd_values=(".5", ".5"),
        economic_capital_ratio=assumption(".1"),
    )
    row = loan(
        "A", 100, schedule=schedule, maturity=date(2027, 3, 31), economics=economics
    )
    result = analyze_portfolio(request(row)).native[0].profitability
    assert result.risk_adjusted_profit == 13  # Year 1: 10-2-1-1; year 2: 10-2-1.
    assert result.allocated_capital_years == 20
    assert result.average_allocated_capital == 10
    assert result.raroc == D(".65")


def test_borrower_loss_sums_facilities_and_limits_keep_threshold_units():
    a = loan("A1", 120, borrower_id="A", group_id="G", risk=credit([".1"], [".5"]))
    b = loan("A2", 80, borrower_id="A", group_id="G", risk=credit([".05"], [".5"]))
    result = analyze_portfolio(
        request(
            a,
            b,
            limits=(
                limit(
                    "EL",
                    "expected_loss",
                    5,
                    measure="amount",
                    money=USD,
                    severity="critical",
                ),
                limit("unsecured", "unsecured", ".90"),
                limit("maturity", "maturity", ".5"),
            ),
        )
    ).native[0]
    assert result.borrower_risk["A"].expected_loss == 8
    assert result.policies[0].status == "breached"
    assert result.policies[0].limit.severity == "critical"
    assert result.policies[0].headroom == -3
    assert result.policies[0].relative_headroom == D("-.6")
    assert result.policies[1].status == "breached"
    assert result.policies[2].status == "incomplete"


def test_maturity_buckets_are_right_inclusive_and_amortization_is_separate():
    schedule = build_amortization_schedule(
        LoanTerms(
            principal=120,
            annual_interest_rate=".12",
            origination_date=AS_OF,
            tenure_months=12,
            frequency="semi_annual",
            structure="equal_principal",
        )
    )
    a = loan("A", 120, maturity=YEAR_END, schedule=schedule)
    b = loan("B", 30, maturity=AS_OF, repayment_structure="interest_only_bullet")
    result = analyze_portfolio(
        request(
            a,
            b,
            maturity_buckets=(
                MaturityBucket(label="H1", through=date(2025, 9, 30)),
                MaturityBucket(label="Year", through=YEAR_END),
            ),
            large_repayment_threshold=60,
            large_repayment_basis=USD,
        )
    ).native[0]
    assert {g.category: g.exposure.outstanding for g in result.maturity.groups} == {
        "Year": 120,
        "due_or_past": 30,
    }
    assert result.maturity.principal_by_bucket == {"H1": 60, "Year": 60}
    assert result.maturity.interest_by_bucket == {"H1": D("7.20"), "Year": D("3.60")}
    assert result.maturity.bullet_share == D(".2")
    assert result.maturity.bullet_outstanding_by_bucket == {"due_or_past": 30}
    assert result.maturity.schedule_missing_outstanding == 30
    assert len(result.maturity.large_repayments) == 2


def test_fx_preserves_source_currency_and_requires_exact_dated_quotes():
    eur_m = MonetaryBasis(currency="EUR", scale="millions")
    usd_k = MonetaryBasis(currency="USD", scale="thousands")
    one = loan("A", 2, money=eur_m, risk=credit([".02"], [".5"]))
    two = loan("B", 500, money=usd_k, risk=credit([".04"], [".25"]))
    policy = limit("FX", "currency", ".80")
    isolated = analyze_portfolio(request(one, two, limits=(policy,)))
    assert [view.exposure.ead for view in isolated.native] == [2, 500]
    assert all(view.groups["currency"][0].share is None for view in isolated.native)
    assert all(view.policies[0].status == "incomplete" for view in isolated.native)
    quote = ExchangeRate(
        source_currency="EUR",
        target_currency="USD",
        rate="1.25",
        valuation_date=AS_OF,
        provenance="Analyst quote reference",
    )
    converted_request = request(
        one, two, conversion=Conversion(target=usd_k, quotes=(quote,)), limits=(policy,)
    )
    view = analyze_portfolio(converted_request).converted[0]
    assert view.exposure.ead == 3000
    assert view.risk.expected_loss == 30
    assert view.groups["currency"][0].category == "EUR"
    assert view.groups["currency"][0].exposure.ead == 2500
    assert view.policies[0].status == "breached"
    assert view.facilities[0].facility.money == eur_m
    with pytest.raises(ValidationError, match="quote date"):
        request(
            one,
            conversion=Conversion(
                target=usd_k,
                quotes=(quote.model_copy(update={"valuation_date": YEAR_END}),),
            ),
        )


def test_unknown_monetary_scale_and_missing_quote_prevent_combined_totals():
    target = MonetaryBasis(currency="USD", scale="thousands")
    unknown = loan("A", 2, money=MonetaryBasis(currency="USD", scale="unspecified"))
    no_quote = loan("B", 100, money=MonetaryBasis(currency="INR", scale="crores"))
    result = analyze_portfolio(
        request(unknown, no_quote, conversion=Conversion(target=target))
    )
    assert len(result.native) == 2
    assert result.converted == ()
    assert result.conversion_unavailable == ("A", "B")


def test_zero_empty_and_contractual_views_do_not_mix_with_proposals():
    policy = limit("share", "borrower", ".5")
    empty = analyze_portfolio(request(limits=(policy,)))
    assert empty.native == ()
    assert empty.empty_policies[0].status == "not_applicable"
    zero = analyze_portfolio(request(loan("A", 0), limits=(policy,))).native[0]
    assert zero.exposure.ead == 0
    assert zero.concentration.hhi_0_to_10000 is None
    assert zero.risk.expected_loss == 0
    assert zero.policies[0].status == "not_applicable"
    actual = loan(
        "bank", 100, kind="contractual", contract_ref="authorized-actual-contract"
    )
    proposal = loan("advisor", 150, advisory_ref="proposal-only")
    result = analyze_portfolio(request(actual, proposal))
    assert [(view.kind, view.exposure.ead) for view in result.native] == [
        ("contractual", 100),
        ("hypothetical", 150),
    ]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"committed": -1}, "greater than or equal"),
        ({"ead": -1}, "greater than or equal"),
        ({"undrawn": 1}, "cannot exceed committed"),
        ({"kind": "contractual", "advisory_ref": "advice"}, "requires a contract"),
        ({"ead": 1.2}, "exact decimal"),
    ],
)
def test_invalid_exposure_fails_validation(changes, message):
    with pytest.raises(ValidationError, match=message):
        loan("A", 100, **changes)


def test_duplicate_facility_identifier_and_inconsistent_borrower_group_are_rejected():
    first = loan("A", 100)
    with pytest.raises(ValidationError, match="Duplicate"):
        request(first, first)
    with pytest.raises(ValidationError, match="consistent group"):
        request(first, loan("B", 100, borrower_id="A"))
