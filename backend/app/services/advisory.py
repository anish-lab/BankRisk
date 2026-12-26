"""Preparation, pinning and deterministic dispatch for advisory executions."""

import re
from collections.abc import Callable
from decimal import Decimal

from sqlalchemy.orm import Session

from backend.app.analysis.corporate_financing import FinancingRequest, compare_financing
from backend.app.analysis.counterfactual_credit import (
    AdvisorRequest,
    advise_credit,
    validate_change_costs,
)
from backend.app.analysis.deal_structuring import DealSearch, search_deals
from backend.app.analysis.forecast import anniversary, valid_assumption
from backend.app.db.advisory_repository import (
    advisory_engine_version,
    load_advisory_inputs,
)
from backend.app.db.models import AdvisoryConfigVersion
from backend.app.schemas.advisory_api import (
    AdvisoryJobPin,
    AdvisoryReadiness,
    AdvisoryReadinessIssue,
)

ADVISORY_JOB_TYPE = "advisory_run"
DISCLOSURES = (
    "Advisory results are illustrative and non-autonomous. They do not constitute credit approval or a financing commitment.",
    "Configured lending thresholds are illustrative. Hypothetical credit and market inputs do not establish observed company or market facts.",
    "Annual cash modeling cannot establish intrayear liquidity. Borrower tax effects and financing overlays depend on the documented assumptions.",
    "Search results apply to the evaluated discrete space. Truncated searches leave alternatives untested.",
    "Corporate financing uses simplified issuance-cost accounting and carries residual obligations into common-horizon comparisons.",
)

_PRIVATE_KEYS = {
    "document_path",
    "export_path",
    "storage_path",
    "file_path",
    "absolute_path",
    "raw_text",
    "password",
    "password_hash",
    "secret",
    "access_token",
    "api_key",
}
_LOCAL_PATH = re.compile(
    r"""(?:\b[a-z]:[\\/]|file://|\\\\[^\s\\]|(?<![\w/])/(?![\s/])[\w.])""",
    re.IGNORECASE,
)


def public_advisory(value):
    """Return a public copy without private source fields or local paths in free text."""
    if isinstance(value, dict):
        return {
            public_advisory(key): public_advisory(item)
            for key, item in value.items()
            if key.casefold() not in _PRIVATE_KEYS
        }
    if isinstance(value, (tuple, list)):
        return [public_advisory(item) for item in value]
    if isinstance(value, str) and _LOCAL_PATH.search(value):
        return "[redacted local path]"
    return value


def validate_advisory_inputs(inputs):
    if isinstance(inputs, FinancingRequest) and inputs.loan_template is not None:
        template = inputs.loan_template
        if (
            template.origination_date != inputs.assessment.origination_date
            or template.monetary_quantum != inputs.assessment.monetary_quantum
        ):
            raise ValueError(
                "Loan terms must match the financing date and monetary quantum"
            )
    if not isinstance(inputs, AdvisorRequest):
        return
    if len(set(inputs.locked)) != len(inputs.locked):
        raise ValueError("Locked inputs must be distinct")
    validate_change_costs(inputs)
    periods = {
        scenario.scenario.name: {year.end for year in scenario.forecast.years}
        for scenario in inputs.assessment.scenarios
    }
    for case in inputs.operational_cases:
        for scenario, overrides in case.overrides.items():
            if scenario not in periods or not set(overrides) <= periods[scenario]:
                raise ValueError(
                    "Operational changes must reference an available scenario and forecast year"
                )
            if any(
                not valid_assumption(name, item.value)
                for year in overrides.values()
                for name, item in year.items()
            ):
                raise ValueError(
                    "Operational assumption is outside the supported bounds"
                )


def pin_advisory(version: AdvisoryConfigVersion) -> AdvisoryJobPin:
    return AdvisoryJobPin(
        config_id=version.config_id,
        config_version_id=version.id,
        version=version.version,
        config_sha256=version.config_sha256,
        advisory_type=version.config.advisory_type,
        engine_version=advisory_engine_version(version.config.advisory_type),
    )


def resolve_advisory_job(db: Session, pin: AdvisoryJobPin):
    version = db.get(AdvisoryConfigVersion, pin.config_version_id)
    if version is None or pin_advisory(version) != pin:
        raise ValueError("Advisory job does not match a supported immutable version")
    inputs = load_advisory_inputs(db, version)
    validate_advisory_inputs(inputs)
    return inputs


def run_advisory(inputs, *, progress: Callable[[int, int], None] | None = None):
    if isinstance(inputs, DealSearch):
        return search_deals(inputs, progress=progress)
    if isinstance(inputs, AdvisorRequest):
        return advise_credit(inputs, progress=progress)
    if isinstance(inputs, FinancingRequest):
        return compare_financing(inputs, progress=progress)
    raise TypeError("Unsupported advisory inputs")


def advisory_readiness(
    db: Session, version: AdvisoryConfigVersion
) -> AdvisoryReadiness:
    inputs = load_advisory_inputs(db, version)
    deal = inputs if isinstance(inputs, DealSearch) else inputs.assessment
    issues = []

    def issue(code, message, scenario=None, period_end=None):
        issues.append(
            AdvisoryReadinessIssue(
                code=code,
                message=message,
                scenario=scenario,
                period_end=period_end,
            )
        )

    max_months = deal.grid.tenure_months.stop or deal.grid.tenure_months.start
    loan_required = True
    if isinstance(inputs, AdvisorRequest):
        max_months = inputs.original_terms.tenure_months
        if inputs.permitted is not None and "tenure_months" not in inputs.locked:
            term = inputs.permitted.tenure_months
            max_months = max(max_months, term.stop or term.start)
    loan_months = max_months
    if isinstance(inputs, FinancingRequest):
        allocation = inputs.allocation
        enabled = {
            name
            for name in ("loan", "bond", "equity")
            if (getattr(allocation, name).stop or getattr(allocation, name).start) > 0
        }
        loan_required = "loan" in enabled
        loan_months = inputs.loan_template.tenure_months if inputs.loan_template else 0
        max_months = inputs.requirement.comparison_years * 12
        for name in sorted(enabled):
            if inputs.requirement.eligibility.get(name, "unconfirmed") == "unconfirmed":
                issue(
                    "instrument_access_unconfirmed",
                    f"Confirm {name} financing eligibility and evidence.",
                )
        if loan_required:
            if inputs.loan_template is None:
                issue("loan_terms", "Supply contractual loan terms.")
            else:
                max_months = max(max_months, loan_months)
        if "bond" in enabled:
            if inputs.bond_quote is None:
                issue(
                    "bond_terms", "Supply the issue price, coupon, costs and maturity."
                )
            else:
                max_months = max(max_months, inputs.bond_quote.maturity_months)
        if "equity" in enabled:
            quote = inputs.equity_quote
            if quote is None:
                issue("equity_terms", "Supply primary equity issuance assumptions.")
            elif quote.pre_money is None and (
                quote.existing_shares is None or quote.issue_price_per_share is None
            ):
                issue(
                    "equity_valuation",
                    "Supply pre-money valuation or a supported share count and issue price.",
                )
    horizon = (int(max_months) + 11) // 12
    for name in deal.unresolved_inputs:
        issue("unresolved_evidence", public_advisory(name))
    if deal.forecast_excludes_facility is not True:
        issue(
            "forecast_financing_basis",
            "Confirm that the baseline excludes the proposed financing.",
        )
    names = {item.scenario.name for item in deal.scenarios}
    if not any(item.scenario.kind == "base" for item in deal.scenarios):
        issue("base_forecast", "Supply a baseline forecast.")
    for name in sorted(set(deal.borrower.required_scenarios) - names):
        issue(
            "required_scenario", "Supply the required scenario.", public_advisory(name)
        )
    if deal.borrower.require_adverse and not any(
        item.scenario.kind == "pessimistic" for item in deal.scenarios
    ):
        issue("adverse_scenario", "Supply a pessimistic scenario.")
    if deal.existing_debt is None:
        issue(
            "existing_debt_schedule",
            "Supply existing principal, interest and lease payments, including explicit zero when supported.",
        )
    for item in deal.scenarios:
        name = public_advisory(item.scenario.name)
        if len(item.forecast.years) < horizon:
            issue(
                "forecast_horizon",
                "The forecast does not cover the longest permitted comparison or maturity.",
                name,
            )
        for index, year in enumerate(item.forecast.years[:horizon], 1):
            if year.status != "complete" or year.end != anniversary(
                deal.origination_date, index
            ):
                issue(
                    "forecast_year",
                    "Supply a complete, aligned forecast for this period.",
                    name,
                    year.end,
                )
            if not deal.borrower.allow_cfads_proxy:
                cfads = deal.explicit_cfads.get(item.scenario.name, {}).get(year.end)
                if cfads is None or cfads.status == "provisional":
                    issue(
                        "explicit_cfads",
                        "Supply supported scenario-specific CFADS.",
                        name,
                        year.end,
                    )
            debt = deal.existing_debt
            if debt is not None:
                schedules = [debt.principal_repayments, debt.interest_payments]
                if not debt.leases_already_in_principal_or_interest:
                    schedules.append(debt.lease_obligations)
                if any(
                    year.end not in schedule
                    or schedule[year.end].status == "provisional"
                    or schedule[year.end].value < Decimal(0)
                    for schedule in schedules
                ):
                    issue(
                        "debt_schedule_period",
                        "Complete principal, interest and applicable leases.",
                        name,
                        year.end,
                    )
    if loan_required:
        loan_years = (int(loan_months) + 11) // 12
        if deal.economics is None:
            issue(
                "bank_economics",
                "Supply funding cost, operating cost and capital assumptions.",
            )
        elif (
            deal.economics.economic_capital_ratio is None
            or deal.economics.cost_of_capital_rate is None
        ):
            issue(
                "bank_capital_inputs",
                "Supply economic capital allocation and cost of capital.",
            )
        if deal.risk is None or len(deal.risk.pd_values) < loan_years:
            issue(
                "pd",
                "Supply documented PD evidence or label a hypothetical curve for the loan horizon.",
            )
        if (
            deal.risk is None or len(deal.risk.lgd_values) < loan_years
        ) and deal.collateral is None:
            issue(
                "lgd",
                "Supply documented LGD or eligible collateral evidence for the loan horizon.",
            )
        if deal.bank.min_collateral_coverage is not None and deal.collateral is None:
            issue(
                "collateral",
                "Supply collateral valuation and recovery evidence for the coverage check.",
            )
    issues = tuple(
        dict.fromkeys(
            (row.code, row.message, row.scenario, row.period_end) for row in issues
        )
    )
    return AdvisoryReadiness(
        config_version_id=version.id,
        version=version.version,
        config_sha256=version.config_sha256,
        advisory_type=version.config.advisory_type,
        eligible_for_execution=True,
        material_inputs_complete=not issues,
        issues=tuple(
            AdvisoryReadinessIssue(
                code=code, message=message, scenario=name, period_end=end
            )
            for code, message, name, end in issues
        ),
    )
