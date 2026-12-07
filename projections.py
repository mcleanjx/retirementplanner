import pandas as pd
from taxes import marginal_rate, calculate_ltcg_tax
from constants import STANDARD_DEDUCTION, CA_ORDINARY_BRACKETS, CA_STANDARD_DEDUCTION
# Rent cannot be reinvested in the property that produced it, so it needs a destination
# account. _reinvest_surplus is the project's single source of truth for that choice
# (highest-effective-return taxable account, else bank) and already guarantees the cash is
# never silently destroyed; duplicating the selection here would let the two phases drift.
from withdrawals import _reinvest_surplus


def _ca_marginal_rate(income: float, filing_status: str) -> float:
    """CA marginal rate on ordinary income at a given AGI (used for accumulation tax drag)."""
    ca_taxable = max(0.0, income - CA_STANDARD_DEDUCTION[filing_status])
    for upper, rate in CA_ORDINARY_BRACKETS[filing_status]:
        if upper is None or ca_taxable <= upper:
            return rate
    return CA_ORDINARY_BRACKETS[filing_status][-1][1]


TAXABLE_TYPES = {"taxable", "reit"}
TRADITIONAL_TYPES = {"traditional_401k", "traditional_ira"}
ROTH_TYPES = {"roth_401k", "roth_ira"}
PRETAX_MATCH_TYPES = {"traditional_401k", "roth_401k"}


def _default_tax_rates(filing_status: str, current_income: float | None):
    """Estimate accumulation-phase marginal rates for tax drag calculation."""
    if current_income and current_income > 0:
        # Rough: salary minus std deduction
        from constants import STANDARD_DEDUCTION
        taxable = max(0, current_income - STANDARD_DEDUCTION[filing_status])
        fed_rate = marginal_rate(taxable, filing_status)
    else:
        fed_rate = 0.22  # default assumption
    ltcg_rate = 0.15  # default assumption
    return fed_rate, ltcg_rate


def project_accumulation(accounts: list[dict], profile: dict, assumptions: dict) -> tuple[pd.DataFrame, list[dict]]:
    """
    Project account balances year-by-year from current_age to retirement_age.

    Returns:
        df: DataFrame with columns [age, account_name, balance, basis, annual_passive_income, tax_drag]
        final_accounts: list of account dicts with updated balance/basis at retirement
    """
    current_age = profile["current_age"]
    retirement_age = profile["retirement_age"]
    filing_status = profile["filing_status"]
    current_income = profile.get("current_income")
    state = profile.get("state", "california")
    state_rate = profile.get("state_tax_rate", 0.0)
    fed_rate, ltcg_rate = _default_tax_rates(filing_status, current_income)
    # The return rate is CAPITAL APPRECIATION ONLY — it excludes the dividend and interest
    # yields, which the Accounts tab adds to it to advertise an account's "Total Return"
    # (docs/research/prompt.md:828,835). So the yield is real cash the account distributes,
    # and during accumulation a saver reinvests it: it must be credited to the balance and
    # step the basis up, or the account cannot earn the total return the app promises.
    #
    # The annual tax on that income is DISPLAYED but not deducted by default: the spec
    # assumes a still-working saver pays it out of salary. That holds only while there is
    # salary to pay it from. Measured on a 30-year California accumulator saving half in a
    # brokerage, deducting it costs ~6.6% of the retirement-date portfolio (~12.6% of the
    # taxable sleeve) — and that balance sheet seeds every downstream retirement, Monte
    # Carlo and optimizer run. Opt in to deduct it, in which case the tax comes out of the
    # distribution it is levied on rather than out of principal.
    deduct_drag = bool(assumptions.get("deduct_accumulation_tax_drag", False))

    # Deep copy accounts so we mutate local state
    import copy
    accts = copy.deepcopy(accounts)

    rows = []

    for age in range(current_age, retirement_age + 1):
        # Rent is pooled and placed AFTER the per-account pass: depositing it mid-loop would
        # land in an account whose start-of-year snapshot had already been taken (or not yet),
        # making the projection depend on account order in the scenario file.
        pending_cash = 0.0
        pending_rows: list[int] = []
        for a in accts:
            atype = a["type"]
            # Record start-of-year balance so age == current_age shows initial balances
            bal = a["balance"]
            basis = a.get("basis", bal)

            passive_income = 0.0
            tax_drag = 0.0

            if atype == "rental_property":
                passive_income = a.get("net_annual_rental_income", 0.0)
                eff_state = _ca_marginal_rate((current_income or 0) + passive_income, filing_status) if state == "california" else state_rate
                tax_drag = passive_income * (fed_rate + eff_state)

            elif atype in TAXABLE_TYPES:
                qual_div = bal * a.get("qualified_dividend_yield", 0.0)
                ord_inc = bal * a.get("ordinary_income_yield", 0.0)
                passive_income = qual_div + ord_inc
                # CA marginal rate on ordinary income (CA taxes LTCGs as ordinary income too)
                eff_state = _ca_marginal_rate(current_income or 0, filing_status) if state == "california" else state_rate
                tax_drag = (
                    ord_inc * (fed_rate + eff_state)
                    + calculate_ltcg_tax(qual_div, max(0, (current_income or 0) - STANDARD_DEDUCTION[filing_status]), filing_status)
                    + (qual_div * eff_state if state == "california" else 0)
                )

            # Cash the account distributes this year. With the drag deducted, the tax comes
            # out of the income it is levied on rather than out of principal; otherwise the
            # gross distribution is reinvested and the tax is paid from salary.
            net_income = max(0.0, passive_income - tax_drag) if deduct_drag else passive_income

            reinvested = 0.0
            if age < retirement_age and net_income > 0:
                if atype in TAXABLE_TYPES:
                    reinvested = net_income          # DRIP back into the fund that paid it
                elif atype == "rental_property":
                    pending_cash += net_income       # provisional; zeroed below if unplaceable
                    reinvested = net_income

            rows.append({
                "age": age,
                "account_id": a["id"],
                "account_name": a["name"],
                "account_type": atype,
                "balance": bal,
                "basis": basis,
                "unrealized_gain": max(0.0, bal - basis),
                "passive_income": passive_income,
                "tax_drag": tax_drag,
                "income_reinvested": reinvested,
            })
            if atype == "rental_property" and reinvested > 0:
                pending_rows.append(len(rows) - 1)

            # Grow balance only during accumulation years; retirement_age row shows
            # start-of-retirement balances and accts retains those values for simulate_retirement.
            if age < retirement_age:
                # Honor the per-account "use global rate" flag during accumulation too,
                # matching the retirement engine (withdrawals.py Step 7). Bank and rental
                # always use their own rate. Previously accumulation always used the
                # account's own return_rate (default 7%), silently diverging from the
                # retirement phase whenever an account's own rate differed from the global.
                if atype in {"rental_property", "bank"} or not a.get("use_global_return_rate", True):
                    rate = a.get("return_rate", 0.07)
                else:
                    rate = assumptions.get("retirement_return_rate", 0.07)
                bal *= (1 + rate)

                # Credited after growth, like contributions below: the distribution is paid
                # out across the year, so giving it a full year of appreciation would
                # overstate it. Steps basis up, since it is after-tax money going back in.
                if atype in TAXABLE_TYPES and reinvested > 0:
                    bal += reinvested
                    basis += reinvested

                if atype not in {"rental_property", "reit"}:
                    contrib = a.get("annual_contribution", 0.0)
                    match = 0.0
                    if atype in PRETAX_MATCH_TYPES:
                        match_pct = a.get("employer_match_percent", 0.0)
                        match_limit = a.get("employer_match_limit", 0.0)
                        match = min(contrib * match_pct, match_limit)
                    bal += contrib + match
                    if atype in TAXABLE_TYPES:
                        basis += contrib
                    a["annual_contribution"] = contrib * (1 + a.get("contribution_growth_rate", 0.0))

                a["balance"] = bal
                a["basis"] = basis

        if pending_cash > 0:
            _dest, _placed = _reinvest_surplus(
                accts, pending_cash, assumptions.get("retirement_return_rate", 0.07)
            )
            if _placed <= 0:
                # No taxable or bank account to hold it. Report it as not reinvested rather
                # than leaving the row claiming cash that went nowhere.
                for _i in pending_rows:
                    rows[_i]["income_reinvested"] = 0.0

    df = pd.DataFrame(rows)

    if df.empty:
        return df, accts

    # Summary columns for stacked charts
    df["tax_bucket"] = df["account_type"].map({
        "traditional_401k": "pre_tax",
        "traditional_ira": "pre_tax",
        "roth_401k": "roth",
        "roth_ira": "roth",
        "taxable": "taxable",
        "hsa": "roth",
        "reit": "taxable",
        "rental_property": "real_estate",
        "bank": "cash",
    })

    return df, accts
