import copy
import pandas as pd
from constants import (
    RMD_TABLE, RMD_START_AGE, PLAN_BASE_YEAR, rmd_start_age_for_birth_year,
    BRACKET_CEILINGS, IRMAA_TIERS,
    ACA_FPL_CLIFF_RATIO, IRMAA_LOOKBACK_YEARS,
)
from taxes import (
    calculate_year_taxes,
    calculate_ss_taxable_amount,
    calculate_aca_ptc,
    aca_fpl,
    bracket_ceiling_for_rate,
    standard_deduction_for,
    calculate_ca_state_tax,
    calculate_mt_state_tax,
)

TRADITIONAL_TYPES = {"traditional_401k", "traditional_ira"}
ROTH_TYPES = {"roth_401k", "roth_ira"}
TAXABLE_TYPES = {"taxable", "reit"}
BANK_TYPES = {"bank"}


def _rmd_divisor(age: int, start_age: int = RMD_START_AGE) -> float:
    """Uniform Lifetime Table divisor for `age`, or 0 before the owner's RMD start age.

    The divisor for a given age is independent of when RMDs began; only the
    subject-to-RMD gate depends on the owner's SECURE 2.0 start age.
    """
    if age < start_age:
        return 0.0
    return RMD_TABLE.get(age, RMD_TABLE.get(min(age, max(RMD_TABLE.keys())), 6.4))


def _taxable_ss(
    ordinary_ex_ss: float,
    ltcg_income: float,
    total_ss: float,
    filing_status: str,
) -> float:
    """Taxable portion of Social Security, from the FULL year's AGI.

    Provisional ("combined") income per the IRS worksheet is AGI *excluding* SS, plus
    tax-exempt interest, plus 50% of benefits — and AGI includes capital gains and
    qualified dividends, not merely ordinary income.

    Two defects this replaces:
      * `ltcg_income` was omitted from provisional income entirely, so a retiree living on
        qualified dividends was shown as owing no tax on their SS. ($60k SS + $70k of
        qualified dividends understated taxable SS by $51,000 in a single year.)
      * it was evaluated BEFORE Roth conversions and discretionary traditional withdrawals
        were added to income, so those could not push SS into the 50%/85% tiers. That is
        the "tax torpedo", and it is one of the main costs of a gap-year conversion.
    """
    if total_ss <= 0:
        return 0.0
    provisional = ordinary_ex_ss + ltcg_income + 0.5 * total_ss
    return calculate_ss_taxable_amount(provisional, total_ss, filing_status)


def _effective_return_rate(account: dict, global_rate: float) -> float:
    """The growth rate Step 7 will actually apply to this account."""
    if account["type"] in {"rental_property", "bank"} or not account.get("use_global_return_rate", True):
        return account.get("return_rate", 0.05)
    return global_rate


def _reinvest_surplus(accts: list, amount: float, global_rate: float) -> tuple[str | None, float]:
    """Deposit surplus cash into a deliberately chosen destination.

    Preference: the highest-returning taxable account (surplus is after-tax cash, so a
    brokerage is its correct home and the deposit steps basis up by the same amount), then
    the highest-returning bank account. Returns (destination_name, amount_placed); a None
    name means the plan holds no account that can take cash, and the caller must surface
    that rather than let the money disappear.

    Replaces a loop that deposited into whichever taxable-or-bank account came FIRST in
    the account list. Two failures: with a bank listed ahead of a brokerage, decades of RMD
    surplus were parked at the bank's rate (a 36% swing in final legacy on an otherwise
    identical plan, driven purely by JSON ordering), and a plan with neither account type
    matched nothing and destroyed the cash outright while still reporting it as reinvested.
    """
    if amount <= 0:
        return None, 0.0
    for types, set_basis in ((TAXABLE_TYPES, True), (BANK_TYPES, False)):
        candidates = [a for a in accts if a["type"] in types]
        if not candidates:
            continue
        dest = max(candidates, key=lambda a: _effective_return_rate(a, global_rate))
        dest["balance"] += amount
        if set_basis:
            dest["basis"] = dest.get("basis", 0.0) + amount
        return dest["name"], amount
    return None, 0.0


def _state_ltcg_marginal_rate(
    state: str,
    state_rate: float,
    ordinary_income: float,
    ltcg_income: float,
    filing_status: str,
    bracket_factor: float,
) -> float:
    """Marginal STATE tax on one more dollar of realized long-term capital gain.

    Measured by finite difference against the real state bracket tables, so CA (which taxes
    gains as ordinary income), MT (preferential 3.0%/4.1%) and flat-rate states are all
    handled without duplicating their schedules.
    """
    step = 1000.0
    if state == "california":
        from constants import CA_STANDARD_DEDUCTION, CA_ORDINARY_BRACKETS
        std = CA_STANDARD_DEDUCTION[filing_status] * bracket_factor
        brk = [(u * bracket_factor if u is not None else None, r)
               for u, r in CA_ORDINARY_BRACKETS[filing_status]]
        f = lambda lg: calculate_ca_state_tax(ordinary_income, lg, 0.0, filing_status, std, brk)  # noqa: E731
    elif state == "montana":
        from constants import MT_STANDARD_DEDUCTION, MT_ORDINARY_BRACKETS, MT_LTCG_BRACKETS
        std = MT_STANDARD_DEDUCTION[filing_status] * bracket_factor
        brk = [(u * bracket_factor if u is not None else None, r)
               for u, r in MT_ORDINARY_BRACKETS[filing_status]]
        lbr = [(u * bracket_factor if u is not None else None, r)
               for u, r in MT_LTCG_BRACKETS[filing_status]]
        f = lambda lg: calculate_mt_state_tax(ordinary_income, lg, filing_status, std, brk, lbr)  # noqa: E731
    else:
        return max(0.0, state_rate)
    return max(0.0, (f(ltcg_income + step) - f(ltcg_income)) / step)


def _gain_ratio(account: dict) -> float:
    bal = account["balance"]
    basis = account.get("basis", bal)
    if bal <= 0:
        return 0.0
    return max(0.0, min(1.0, (bal - basis) / bal))


def _withdraw_from(account: dict, amount: float) -> tuple[float, float, float]:
    """
    Withdraw `amount` from account. Returns (withdrawn, ordinary_income, ltcg_income).
    Adjusts account balance and basis in place.
    """
    amount = min(amount, account["balance"])
    if amount <= 0:
        return 0.0, 0.0, 0.0
    atype = account["type"]
    # Gain ratio MUST be computed before reducing balance — _gain_ratio divides
    # by account["balance"], so post-withdrawal it would give a wrong (too low) ratio.
    pre_balance = account["balance"]
    gr = _gain_ratio(account) if atype in TAXABLE_TYPES | {"rental_property"} else 0.0
    account["balance"] -= amount
    if atype in TRADITIONAL_TYPES:
        return amount, amount, 0.0
    elif atype in ROTH_TYPES:
        return amount, 0.0, 0.0
    elif atype in BANK_TYPES:
        return amount, 0.0, 0.0
    elif atype == "hsa":
        return amount, 0.0, 0.0
    elif atype in TAXABLE_TYPES:
        ltcg = amount * gr
        basis_return = amount * (1 - gr)
        account["basis"] = max(0.0, account.get("basis", pre_balance) - basis_return)
        return amount, 0.0, ltcg
    elif atype == "rental_property":
        account["basis"] = max(0.0, account.get("basis", pre_balance) - amount * (1 - gr))
        return amount, 0.0, amount * gr
    return amount, 0.0, 0.0


def _discretionary_after_tax_net(
    trial_need: float,
    accts_snapshot: list,
    withdrawal_strategy: str,
    ord_income_pre: float,
    ltcg_pre: float,
    rmd_total: float,
    total_ss: float,
    inv_ordinary: float,
    inv_ltcg: float,
    rental_income: float,
    hc_cost: float,
    current_fs: str,
    state: str,
    age: int,
    spouse_age,
    num_medicare: int,
    state_rate: float,
    bracket_factor: float,
    aca_enabled: bool = False,
    aca_household: int = 1,
    irmaa_magi: float | None = None,
    plan_year: int | None = None,
) -> float:
    """Dry-run: compute after_tax_net for a given gross discretionary withdrawal.

    `ord_income_pre` EXCLUDES taxable Social Security; the taxable share is recomputed from
    each trial's own AGI so the search feels the SS tax torpedo (a larger withdrawal raises
    provisional income, which makes more of the benefit taxable, which requires a larger
    withdrawal still). Likewise, when aca_enabled and the year is pre-65, healthcare cost is
    netted by the ACA premium tax credit computed from this trial's MAGI, so the search
    feels the ACA cliff."""
    # Shallow per-dict copy is sufficient and ~10x faster than deepcopy here: account
    # dicts hold only scalar values, and _withdraw_from only reassigns balance/basis
    # (never mutates a nested object), so the originals are not affected. This dry run
    # runs ~21x per year inside the binary search, so the speedup is material — it also
    # accelerates the optimizer (hundreds of fixed-net simulations).
    accts = [dict(a) for a in accts_snapshot]
    oi = ord_income_pre
    li = ltcg_pre
    need = trial_need
    total_disc = 0.0

    # Bank first (tax-free, respect bank_buffer)
    for a in sorted([a for a in accts if a["type"] in BANK_TYPES], key=lambda x: -x["balance"]):
        if need <= 0:
            break
        avail = max(0.0, a["balance"] - a.get("bank_buffer", 0.0))
        w, _, _ = _withdraw_from(a, min(need, avail))
        need -= w
        total_disc += w

    # Taxable normal (proportional)
    txn = [a for a in accts if a["type"] in TAXABLE_TYPES and a.get("withdraw_priority", "normal") != "last"]
    active_txn = [a for a in txn if a["balance"] > 0]
    if active_txn and need > 0:
        total_bal = sum(a["balance"] for a in active_txn)
        to_w = min(need, total_bal)
        for a in active_txn:
            w, _, lg = _withdraw_from(a, to_w * (a["balance"] / total_bal))
            li += lg
            total_disc += w
        need -= to_w

    if withdrawal_strategy == "roth_preservation":
        for a in sorted([a for a in accts if a["type"] in TRADITIONAL_TYPES], key=lambda x: -x["balance"]):
            if need <= 0:
                break
            w, wi, _ = _withdraw_from(a, need)
            oi += wi
            need -= w
            total_disc += w
        for a in sorted([a for a in accts if a["type"] in ROTH_TYPES], key=lambda x: -x["balance"]):
            if need <= 0:
                break
            w, _, _ = _withdraw_from(a, need)
            need -= w
            total_disc += w
    else:  # tax_efficient
        std_ded = standard_deduction_for(current_fs, age, spouse_age, bracket_factor)
        traditional_ceiling = BRACKET_CEILINGS[current_fs].get(0.22, 1e9) * bracket_factor + std_ded
        for a in sorted([a for a in accts if a["type"] in TRADITIONAL_TYPES], key=lambda x: -x["balance"]):
            if need <= 0:
                break
            # Taxable SS consumes the same bracket room, so it belongs in the headroom test.
            headroom = max(0.0, traditional_ceiling - oi
                           - _taxable_ss(oi, li, total_ss, current_fs))
            w, wi, _ = _withdraw_from(a, min(need, headroom))
            oi += wi
            need -= w
            total_disc += w
        for a in sorted([a for a in accts if a["type"] in ROTH_TYPES], key=lambda x: -x["balance"]):
            if need <= 0:
                break
            w, _, _ = _withdraw_from(a, need)
            need -= w
            total_disc += w
        if need > 0:
            for a in sorted([a for a in accts if a["type"] in TRADITIONAL_TYPES], key=lambda x: -x["balance"]):
                if need <= 0:
                    break
                w, wi, _ = _withdraw_from(a, need)
                oi += wi
                need -= w
                total_disc += w

    # Taxable last (proportional)
    txl = [a for a in accts if a["type"] in TAXABLE_TYPES and a.get("withdraw_priority", "normal") == "last"]
    active_txl = [a for a in txl if a["balance"] > 0]
    if active_txl and need > 0:
        total_bal = sum(a["balance"] for a in active_txl)
        to_w = min(need, total_bal)
        for a in active_txl:
            w, _, lg = _withdraw_from(a, to_w * (a["balance"] / total_bal))
            li += lg
            total_disc += w
        need -= to_w

    total_cash = rmd_total + total_disc + total_ss + rental_income + inv_ordinary + inv_ltcg
    nii = inv_ordinary + li + rental_income
    ss_taxable = _taxable_ss(oi, li, total_ss, current_fs)
    taxes = calculate_year_taxes(
        ordinary_income=oi + ss_taxable,
        ltcg_income=li,
        filing_status=current_fs,
        state=state,
        age=age,
        spouse_age=spouse_age,
        num_medicare_eligible=num_medicare,
        ss_income=total_ss,
        state_tax_rate=state_rate,
        net_investment_income=nii,
        ss_taxable_amount=ss_taxable,
        bracket_factor=bracket_factor,
        irmaa_magi=irmaa_magi,
        plan_year=plan_year,
    )
    net_hc = hc_cost
    if aca_enabled and age < 65:
        net_hc = max(0.0, hc_cost - calculate_aca_ptc(
            taxes["magi"], hc_cost, aca_household, bracket_factor))
    return total_cash - taxes["total"] - net_hc


def _solve_discretionary_need(
    net_target: float,
    accts: list,
    withdrawal_strategy: str,
    ord_income_pre: float,
    ltcg_pre: float,
    rmd_total: float,
    total_ss: float,
    inv_ordinary: float,
    inv_ltcg: float,
    rental_income: float,
    hc_cost: float,
    current_fs: str,
    state: str,
    age: int,
    spouse_age,
    num_medicare: int,
    state_rate: float,
    bracket_factor: float,
    aca_enabled: bool = False,
    aca_household: int = 1,
    irmaa_magi: float | None = None,
    plan_year: int | None = None,
) -> float:
    """Bisect to find gross discretionary withdrawal yielding net_target after-tax net."""
    kw = dict(
        accts_snapshot=accts,
        withdrawal_strategy=withdrawal_strategy,
        ord_income_pre=ord_income_pre,
        ltcg_pre=ltcg_pre,
        rmd_total=rmd_total,
        total_ss=total_ss,
        inv_ordinary=inv_ordinary,
        inv_ltcg=inv_ltcg,
        rental_income=rental_income,
        hc_cost=hc_cost,
        current_fs=current_fs,
        state=state,
        age=age,
        spouse_age=spouse_age,
        num_medicare=num_medicare,
        state_rate=state_rate,
        bracket_factor=bracket_factor,
        aca_enabled=aca_enabled,
        aca_household=aca_household,
        irmaa_magi=irmaa_magi,
        plan_year=plan_year,
    )
    if _discretionary_after_tax_net(0.0, **kw) >= net_target:
        return 0.0
    total_avail = sum(
        a["balance"] for a in accts
        if a["type"] in BANK_TYPES | TAXABLE_TYPES | TRADITIONAL_TYPES | ROTH_TYPES
    )
    if _discretionary_after_tax_net(total_avail, **kw) < net_target:
        return total_avail
    lo, hi = 0.0, total_avail
    for _ in range(50):
        if hi - lo < 1.0:
            break
        mid = (lo + hi) / 2.0
        if _discretionary_after_tax_net(mid, **kw) < net_target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def simulate_retirement(
    accounts: list[dict],
    profile: dict,
    assumptions: dict,
    roth_conversion: dict | None = None,
    spending_overrides: dict | None = None,
    *,
    market_returns: list[dict] | None = None,
    inflation_sequence: list[float] | None = None,
) -> tuple[pd.DataFrame, dict]:
    """
    Simulate retirement year-by-year.

    Returns:
        df: one row per retirement year with income, taxes, balances
        summary: dict of lifetime aggregates

    Monte Carlo hooks (both default to None → deterministic path is unchanged):
        market_returns: list indexed by simulation year (0 = first simulated year),
            each entry a dict {account_id: return_rate} applied in Step 7 instead of the
            deterministic global/own rate. Crash shocks should be baked into these rates.
        inflation_sequence: list indexed by simulation year of the general inflation
            realized during that year (drives spending growth, SS COLA, and healthcare).
    Dynamic spending: assumptions["withdrawal_mode"] == "guardrails" enables Guyton-Klinger
    spending adjustments, with an optional assumptions["spending_floor"] (today's dollars).
    """
    accts = copy.deepcopy(accounts)
    retirement_age = profile["retirement_age"]
    life_expectancy = profile["life_expectancy"]
    filing_status = profile["filing_status"]
    state = profile.get("state", "california")
    state_rate = profile.get("state_tax_rate", 0.0)
    inflation = assumptions.get("inflation_rate", 0.03)
    # Inflate SS from today's dollars to retirement-year nominal dollars.
    # SSA's "my Social Security" shows benefits in today's purchasing power;
    # the simulation runs in nominal dollars so we must convert before the loop.
    _years_to_ret = max(0, profile.get("retirement_age", 65) - profile.get("current_age", 0))
    _ss_inflate = (1 + inflation) ** _years_to_ret
    ss_benefit = profile.get("social_security_benefit", 0.0) * _ss_inflate
    ss_start = profile.get("social_security_start_age", 67)
    spouse_ss = profile.get("spouse_ss_benefit", 0.0) * _ss_inflate
    spouse_ss_start = profile.get("spouse_ss_start_age", 67)
    spouse_age_offset = (profile.get("spouse_age", profile.get("current_age", 0))
                         - profile.get("current_age", 0))
    survivor_reduction = profile.get("survivor_spending_reduction", 0.25)
    bracket_inflation = assumptions.get("bracket_inflation_rate", 0.025)
    swr = assumptions.get("safe_withdrawal_rate", 0.04)
    ret_return = assumptions.get("retirement_return_rate", 0.05)
    withdrawal_strategy = assumptions.get("withdrawal_strategy", "tax_efficient")
    current_age = profile["current_age"]

    # Per-person SECURE 2.0 RMD start age, derived from birth year (PLAN_BASE_YEAR − age
    # today). Each spouse's traditional accounts are subject to RMDs on their OWN age and
    # OWN start age; combining balances or using one partner's age is not how RMDs work.
    primary_rmd_start = rmd_start_age_for_birth_year(PLAN_BASE_YEAR - current_age)
    _spouse_age_today = profile.get("spouse_age", current_age)
    spouse_rmd_start = rmd_start_age_for_birth_year(PLAN_BASE_YEAR - _spouse_age_today)

    # Initial spending target (nominal at retirement)
    total_portfolio = sum(a["balance"] for a in accts)
    spending_mode = assumptions.get("spending_mode", "swr")
    if spending_mode == "fixed":
        years_to_retirement = max(0, profile["retirement_age"] - profile["current_age"])
        base_spending = assumptions.get("annual_spending_target", total_portfolio * swr) * (1 + inflation) ** years_to_retirement
    else:
        base_spending = total_portfolio * swr
    spending_target = base_spending
    spending_overrides = spending_overrides or {}
    fixed_net_mode = (spending_mode == "fixed")

    # Healthcare costs (in retirement-year nominal dollars)
    pre_medicare_hc = profile.get("pre_medicare_healthcare", 0.0)
    post_medicare_hc = profile.get("post_medicare_healthcare", 0.0)
    # Separate healthcare inflation rate; None / unset falls back to general inflation.
    hc_inflation = profile.get("healthcare_inflation") or inflation

    # ACA premium tax credit (opt-in). When enabled, the pre-Medicare healthcare cost is
    # treated as the full unsubsidized premium and reduced by the year's PTC (which vanishes
    # above the 400%-FPL cliff). Household size defaults to 2 for MFJ, else 1.
    aca_enabled = bool(profile.get("model_aca_subsidy", False))
    aca_household = int(profile.get("aca_household_size")
                        or (2 if filing_status == "married_filing_jointly" else 1))
    lifetime_aca_subsidy = 0.0

    # Roth conversion vintages for 5-year rule
    conversion_vintages: dict[int, float] = {}

    # Tracks previous year effective rate for gross-up in fixed_net mode.
    # We track taxes / total_cash_received (not taxes / ordinary_income) so that
    # tax-free Roth withdrawals are included in the denominator — this prevents
    # the gross-up from overshooting when Roth accounts cover part of spending.
    # LTCG rate is tracked separately because qualified dividends are often taxed
    # at 0% for retirees — lumping them with ordinary income grossly overstates
    # the tax provision on passive income.
    prev_eff_rate = 0.15 if fixed_net_mode else 0.22
    prev_ltcg_rate = 0.0  # LTCG on qualified dividends is 0% for most retirees at moderate income

    rows = []
    warnings = []

    survivor_triggered = False
    current_fs = filing_status

    harvest_skipped_years = 0
    # Rolling MAGI history for the IRMAA two-year lookback (index = simulation year).
    magi_history: list[float] = []
    lifetime_taxes = 0.0
    lifetime_healthcare = 0.0
    lifetime_passive_income = 0.0
    portfolio_depleted_age = None

    # Dynamic-spending / MC state (no-ops in the default deterministic constant-real path)
    sim_start_age = max(retirement_age, current_age)
    withdrawal_mode = assumptions.get("withdrawal_mode", "constant_real")
    _gk_base_rate = None  # Guyton-Klinger baseline withdrawal rate, locked in year 0
    _spending_floor_real = assumptions.get("spending_floor", 0.0) * (1 + inflation) ** _years_to_ret
    # Running healthcare inflation multiplier (used only when inflation_sequence is supplied;
    # initialized to the elapsed deterministic factor for already-retired starts).
    _hc_infl_factor = (1 + hc_inflation) ** (sim_start_age - retirement_age)

    # Adjustment tracking: surfaces "probability of adjustment" / floor-clamp counts so MC
    # callers can report what really happens to retiree spending under guardrails — Kitces'
    # reframing of success rate. Tracked in all modes (counts stay 0 in constant_real).
    # real_ratio = post-adjustment spending_target / (baseline_nominal * cum_infl_factor),
    # so 1.0 = constant-real baseline, <1 = cut below baseline. Baseline tracks survivor
    # reduction so post-widowhood years aren't counted as guardrail cuts.
    _gk_cuts = 0
    _gk_raises = 0
    _gk_floor_clamps = 0
    _gk_baseline_nominal = base_spending
    _gk_cum_infl_factor = 1.0
    _gk_min_real_ratio = 1.0

    # Unmet spending need, in dollars, aggregated over the plan (see Step 6 detection).
    lifetime_spending_shortfall = 0.0
    years_with_shortfall = 0

    for year_idx, age in enumerate(range(sim_start_age, life_expectancy + 1)):
        spouse_age = age + spouse_age_offset if filing_status == "married_filing_jointly" else None
        bracket_factor = (1 + bracket_inflation) ** (age - current_age)
        plan_year = PLAN_BASE_YEAR + (age - current_age)
        # IRMAA is set by the tax return filed two years earlier. Until the simulation has
        # two years of its own history the lagged MAGI is genuinely unknown (it would be
        # pre-retirement salary, which this model does not track), so fall back to the
        # current year rather than fabricate one.
        _irmaa_magi = (magi_history[year_idx - IRMAA_LOOKBACK_YEARS]
                       if year_idx >= IRMAA_LOOKBACK_YEARS else None)
        start_portfolio = sum(a["balance"] for a in accts)
        infl_this_year = inflation_sequence[year_idx] if inflation_sequence is not None else inflation

        # --- Step 0: Survivor transition ---
        if (not survivor_triggered
                and filing_status == "married_filing_jointly"
                and spouse_age is not None
                and spouse_age >= profile.get("life_expectancy", 90)):
            survivor_triggered = True
            current_fs = "single"
            ss_benefit = max(ss_benefit, spouse_ss)
            spouse_ss = 0.0
            spending_target *= (1 - survivor_reduction)
            _gk_baseline_nominal *= (1 - survivor_reduction)
            warnings.append({
                "age": age,
                "type": "survivor_transition",
                "message": f"Survivor transition at age {age}: filing status → Single, SS → ${ss_benefit:,.0f}/yr, spending reduced {survivor_reduction:.0%}.",
            })

        # Healthcare costs this year (inflation-adjusted from retirement)
        years_in = age - retirement_age
        inflation_factor = _hc_infl_factor if inflation_sequence is not None else (1 + hc_inflation) ** years_in
        if age < 65:
            hc_cost = pre_medicare_hc * inflation_factor
        else:
            hc_cost = post_medicare_hc * inflation_factor
        # gross hc_cost is accumulated into lifetime_healthcare (net of ACA subsidy) in Step 6

        # --- Guyton-Klinger guardrails (dynamic-spending MC mode; no-op otherwise) ---
        # Adjust the discretionary spending_target based on the realized portfolio before
        # this year's spending need is computed. Healthcare and SS are outside the
        # retiree's control and are excluded from the comparison.
        if withdrawal_mode == "guardrails":
            _gk_ss = 0.0
            if age >= ss_start:
                _gk_ss += ss_benefit
            if spouse_age is not None and spouse_age >= spouse_ss_start:
                _gk_ss += spouse_ss
            _gk_rental = sum(a.get("net_annual_rental_income", 0.0)
                             for a in accts if a["type"] == "rental_property")
            _gk_planned_net = max(0.0, spending_target + hc_cost - _gk_ss - _gk_rental)
            if start_portfolio > 0:
                _gk_rate = _gk_planned_net / start_portfolio
                if _gk_base_rate is None:
                    _gk_base_rate = _gk_rate                 # lock baseline in year 0
                elif _gk_base_rate > 0:
                    if _gk_rate > _gk_base_rate * 1.20:
                        spending_target *= 0.90              # capital preservation rule
                        _gk_cuts += 1
                    elif _gk_rate < _gk_base_rate * 0.80:
                        spending_target *= 1.10              # prosperity rule
                        _gk_raises += 1
                if _spending_floor_real > 0 and spending_target < _spending_floor_real:
                    spending_target = _spending_floor_real
                    _gk_floor_clamps += 1

        # Real-spending ratio: 1.0 = constant-real baseline. Compared at this point
        # because spending_target has been GK-adjusted but not yet grown for next year.
        if _gk_baseline_nominal > 0:
            _gk_real_ratio = spending_target / (_gk_baseline_nominal * _gk_cum_infl_factor)
            if _gk_real_ratio < _gk_min_real_ratio:
                _gk_min_real_ratio = _gk_real_ratio

        base_this_year = spending_overrides.get(age, spending_target)
        has_override = age in spending_overrides
        # Gross up for taxes when in fixed_net mode OR when a spending override is active
        # (overrides always represent after-tax amounts the user wants in pocket).
        use_net_gross_up = fixed_net_mode or has_override
        net_target_this_year = base_this_year if use_net_gross_up else None
        if use_net_gross_up:
            # Conservative first estimate; refined in Step 5 once passive income is known
            total_spending_need = base_this_year / max(0.05, 1 - prev_eff_rate) + hc_cost
        else:
            total_spending_need = base_this_year + hc_cost

        # --- Step 1: Mandatory / passive income ---
        ordinary_income = 0.0
        ltcg_income = 0.0
        # RMDs — each traditional account's RMD is driven by ITS OWNER's own age and own
        # SECURE 2.0 start age (spouse-owned accounts use the spouse's age). After a survivor
        # transition the survivor rolls the deceased's accounts into their own, so everything
        # reverts to the primary's age.
        rmd_total = 0.0
        rmd_detail: dict[str, float] = {}
        for a in accts:
            if a["type"] not in TRADITIONAL_TYPES:
                continue
            is_spouse_acct = (a.get("owner", "self") == "spouse"
                              and spouse_age is not None
                              and not survivor_triggered)
            owner_age = spouse_age if is_spouse_acct else age
            owner_start = spouse_rmd_start if is_spouse_acct else primary_rmd_start
            if owner_age is None or owner_age < owner_start:
                continue
            divisor = _rmd_divisor(owner_age, owner_start)
            rmd = a["balance"] / divisor if divisor > 0 else 0.0
            actual, oi, lg = _withdraw_from(a, rmd)
            ordinary_income += oi
            rmd_total += actual
            rmd_detail[a["name"]] = rmd_detail.get(a["name"], 0.0) + actual

        # Social Security
        total_ss = 0.0
        if age >= ss_start:
            total_ss += ss_benefit
        if spouse_age is not None and spouse_age >= spouse_ss_start:
            total_ss += spouse_ss

        # Rental income
        rental_income = 0.0
        for a in accts:
            if a["type"] == "rental_property":
                ri = a.get("net_annual_rental_income", 0.0)
                rental_income += ri
                ordinary_income += ri

        # Recurring investment income (dividends/interest) — does not reduce balance
        inv_ordinary = 0.0
        inv_ltcg = 0.0
        for a in accts:
            if a["type"] in TAXABLE_TYPES:
                inv_ordinary += a["balance"] * a.get("ordinary_income_yield", 0.0)
                inv_ltcg += a["balance"] * a.get("qualified_dividend_yield", 0.0)
        ordinary_income += inv_ordinary
        ltcg_income += inv_ltcg

        passive_income_total = total_ss + rental_income + inv_ordinary + inv_ltcg
        lifetime_passive_income += passive_income_total

        # --- Step 2: SS taxability (first pass) ---
        # `ordinary_income` is held EXCLUSIVE of taxable SS all the way through Step 5, and
        # the taxable share is re-derived at each decision point and finally in Step 6 from
        # the complete year's AGI. The taxable portion depends on total AGI, which is not
        # known until conversions (Step 3), harvested/rebalanced gains (Step 4) and
        # discretionary withdrawals (Step 5) have been decided.
        ss_taxable = _taxable_ss(ordinary_income, ltcg_income, total_ss, current_fs)

        # --- Step 3: Roth conversions ---
        roth_conversion_amount = 0.0
        conv_from_detail: dict[str, float] = {}
        conv_to_detail: dict[str, float] = {}
        if roth_conversion and roth_conversion.get("enabled"):
            conv_start = roth_conversion.get("start_age", retirement_age)
            conv_end = roth_conversion.get("end_age", min(ss_start - 1, primary_rmd_start - 1))
            if conv_start <= age <= conv_end:
                # Age-aware deduction; the temporary senior bonus is deliberately omitted
                # here (no plan_year) because it phases out on MAGI, which the conversion
                # itself moves — a conservative headroom rather than a second fixed point.
                std_ded = standard_deduction_for(current_fs, age, spouse_age, bracket_factor)
                strategy = roth_conversion.get("strategy", "fill_to_bracket")
                if strategy == "fill_to_bracket":
                    target_rate = roth_conversion.get("target_bracket", 0.12)
                    ceiling = bracket_ceiling_for_rate(target_rate, current_fs, bracket_factor) + std_ded
                    # Converting raises AGI, which makes more SS taxable, which consumes the
                    # very bracket room being filled. Solve that fixed point so the
                    # conversion fills to the ceiling INCLUDING the taxable SS it creates.
                    headroom = max(0.0, ceiling - ordinary_income - ss_taxable)
                    for _ in range(6):
                        _next = max(0.0, ceiling - ordinary_income - _taxable_ss(
                            ordinary_income + headroom, ltcg_income, total_ss, current_fs))
                        if abs(_next - headroom) < 1.0:
                            headroom = _next
                            break
                        headroom = _next
                elif strategy == "fixed_amount":
                    headroom = roth_conversion.get("fixed_amount", 0.0)
                else:
                    headroom = 0.0

                if headroom > 0:
                    # Support both new multi-source format and old single-source format
                    src_ids = set(roth_conversion.get("source_account_ids") or [])
                    if not src_ids and "source_account_id" in roth_conversion:
                        old = roth_conversion["source_account_id"]
                        if old:
                            src_ids = {old}
                    dst_id = roth_conversion.get("destination_account_id")
                    dst = next((a for a in accts if a["id"] == dst_id), None)
                    src_accts = [
                        a for a in accts
                        if a["id"] in src_ids
                        and a["type"] in TRADITIONAL_TYPES
                        and a["balance"] > 0
                    ]
                    if src_accts and dst:
                        total_src = sum(a["balance"] for a in src_accts)
                        convert = min(headroom, total_src)
                        # Draw proportionally from each source account
                        for a in src_accts:
                            portion = (a["balance"] / total_src) * convert
                            a["balance"] -= portion
                            conv_from_detail[a["name"]] = conv_from_detail.get(a["name"], 0.0) + portion
                        dst["balance"] += convert
                        conv_to_detail[dst["name"]] = conv_to_detail.get(dst["name"], 0.0) + convert
                        ordinary_income += convert
                        roth_conversion_amount = convert
                        conversion_vintages[age] = conversion_vintages.get(age, 0) + convert

        # Conversion decided: refresh taxable SS before the Step 4 harvest headroom uses it.
        ss_taxable = _taxable_ss(ordinary_income, ltcg_income, total_ss, current_fs)

        # Conversion taxes must be paid in cash from the portfolio — not just silently reduce
        # after_tax_spending. Estimate using target bracket rate (or prev_eff_rate for fixed_amount)
        # and add to total_spending_need so the surplus-reinvestment check stays accurate.
        conv_tax_estimate = 0.0
        if roth_conversion_amount > 0:
            rc = roth_conversion or {}
            # Use the higher of the target bracket and last year's effective rate so that
            # rising rates (e.g. first year conversions start) don't under-fund the tax bill.
            _rc_bracket = rc.get("target_bracket", 0.22) if rc.get("strategy", "fill_to_bracket") == "fill_to_bracket" else prev_eff_rate
            conv_rate = max(_rc_bracket, prev_eff_rate)
            conv_tax_estimate = roth_conversion_amount * conv_rate
            total_spending_need += conv_tax_estimate

        # --- Step 4: Tax-free capital gains harvesting ---
        # Headroom = how much more LTCG can fit in the 0% federal bracket above what
        # withdrawals will already consume.  We estimate withdrawal LTCG first so we
        # don't harvest gains that would have been at 0% via withdrawals anyway — doing
        # so just shifts those gains into the 15% bucket and adds California state tax
        # on the harvest with no offsetting federal benefit.
        from constants import LTCG_BRACKETS
        std_ded_now = standard_deduction_for(current_fs, age, spouse_age, bracket_factor)
        ltcg_zero_limit = LTCG_BRACKETS[current_fs][0][0] * bracket_factor

        # Estimate the LTCG the upcoming withdrawals will generate so we can reserve
        # that slice of the 0% bucket for them.
        harvest_candidates = [
            a for a in accts
            if a["type"] in TAXABLE_TYPES
            and a["balance"] > 0
            and a.get("withdraw_priority", "normal") != "last"
            and _gain_ratio(a) > 0
        ]
        _taxable_bal = sum(a["balance"] for a in harvest_candidates)
        _taxable_gain = sum(a["balance"] * _gain_ratio(a) for a in harvest_candidates)
        _weighted_gr = _taxable_gain / _taxable_bal if _taxable_bal > 0 else 0.0
        if fixed_net_mode:
            _passive_net_est = inv_ltcg * (1 - prev_ltcg_rate)
            _net_needed_est = max(0.0, base_this_year + hc_cost - _passive_net_est)
            _withdrawal_est = max(0.0, _net_needed_est / max(0.05, 1 - prev_eff_rate) - rmd_total)
        else:
            _withdrawal_est = max(0.0, total_spending_need - passive_income_total - rmd_total)
        # Bank/cash covers withdrawals first with zero LTCG — only the portion that
        # spills into taxable accounts actually generates capital gains.
        _bank_available = sum(a["balance"] for a in accts if a["type"] in BANK_TYPES)
        _from_taxable_est = max(0.0, _withdrawal_est - _bank_available)
        estimated_withdrawal_ltcg = _from_taxable_est * _weighted_gr

        # True headroom = 0%-bracket space above dividends AND estimated withdrawal LTCG.
        ltcg_headroom = max(0.0,
            ltcg_zero_limit
            - (ordinary_income + ss_taxable - std_ded_now)   # taxable SS uses this room too
            - ltcg_income                    # dividends already realized
            - estimated_withdrawal_ltcg      # reserve space for withdrawal gains
        )

        # --- Harvest economics: state tax now vs. federal benefit later ---
        # Realizing a gain inside the 0% federal bracket is not free. Where the state taxes
        # capital gains it costs state tax immediately, while the offsetting federal saving
        # only materializes on gains actually SOLD during life: anything still held at death
        # takes a stepped-up basis and is never taxed. Note that the headroom above
        # deliberately reserves 0%-bracket room for withdrawal gains FIRST, so this harvest
        # targets precisely the slice most likely to be bequeathed and stepped up — for a CA
        # resident the original unconditional harvest paid ~9.3% state tax for a federal
        # benefit that may never arrive.
        #
        #   harvest $1 of gain now -> cost = s          (state marginal rate on LTCG)
        #   do nothing             -> a fraction f is sold during life at (fed + s)
        # so harvesting pays only while  f * (fed + s) > s.
        # Anything other than the two explicit opt-outs falls back to the state-aware
        # default: a typo in a saved scenario must not silently restore the unconditional
        # harvest (the behaviour this mode exists to correct).
        _harvest_mode = assumptions.get("gain_harvest_mode", "state_aware")
        if _harvest_mode not in {"always", "never", "state_aware"}:
            _harvest_mode = "state_aware"
        if _harvest_mode == "never":
            ltcg_headroom = 0.0
        elif _harvest_mode == "state_aware" and ltcg_headroom > 0 and _taxable_bal > 0:
            _s_rate = _state_ltcg_marginal_rate(
                state, state_rate, ordinary_income + ss_taxable, ltcg_income,
                current_fs, bracket_factor)
            if _s_rate > 0:
                _fed_future = assumptions.get("future_ltcg_rate", 0.15)
                _years_left = max(1, life_expectancy - age)
                # Fraction of the taxable sleeve expected to be liquidated during life:
                # this year's draw on taxable accounts, run out over the remaining horizon.
                _life_frac = min(1.0, (_from_taxable_est * _years_left) / max(1.0, _taxable_bal))
                if _life_frac * (_fed_future + _s_rate) <= _s_rate:
                    ltcg_headroom = 0.0
                    harvest_skipped_years += 1
                    if harvest_skipped_years == 1:
                        warnings.append({
                            "age": age,
                            "type": "harvest_skipped",
                            "message": (
                                f"Age {age}: skipped 0%-bracket gain harvesting — state tax on the "
                                f"harvest ({_s_rate:.1%}) exceeds the expected federal benefit "
                                f"(only ~{_life_frac:.0%} of this taxable sleeve is projected to be "
                                f"sold during life; the rest receives a stepped-up basis at death). "
                                f"Set gain_harvest_mode='always' to harvest regardless."
                            ),
                        })

        harvest_total = 0.0
        harvest_ltcg = 0.0
        total_harvestable = sum(a["balance"] * _gain_ratio(a) for a in harvest_candidates)
        for a in harvest_candidates:
            if ltcg_headroom <= 0:
                break
            harvestable = a["balance"] * _gain_ratio(a)
            share = ltcg_headroom * (harvestable / total_harvestable) if total_harvestable > 0 else 0.0
            harvest = min(harvestable, share)
            if harvest > 0:
                # Sell and rebuy: net basis increase = harvest amount; no cash generated.
                a["basis"] = a.get("basis", 0.0) + harvest
                harvest_total += harvest
        # Harvested gains are realized LTCG and must appear in MAGI
        # so IRMAA and NIIT thresholds are correctly triggered.
        harvest_ltcg = harvest_total
        ltcg_income += harvest_ltcg

        # --- Step 4b: Planned rebalancing (sell-and-rebuy beyond 0%-bracket headroom) ---
        # Realizes gains up to a target amount even if it pushes into the 15% bracket.
        # Like the harvest above, this is sell-and-rebuy: no cash is generated, but basis
        # steps up, permanently reducing the future taxable gain embedded in the portfolio.
        rebalance_ltcg = 0.0
        _annual_rebalance = assumptions.get("annual_rebalance_gain", 0.0)
        if _annual_rebalance > 0:
            _rebalance_needed = max(0.0, _annual_rebalance - harvest_ltcg)
            for a in accts:
                if _rebalance_needed <= 0:
                    break
                if a["type"] not in TAXABLE_TYPES:
                    continue
                gr = _gain_ratio(a)
                if gr <= 0:
                    continue
                _avail = a["balance"] * gr
                _realize = min(_rebalance_needed, _avail)
                a["basis"] = a.get("basis", a["balance"]) + _realize
                ltcg_income += _realize
                rebalance_ltcg += _realize
                _rebalance_needed -= _realize

        # num_medicare needed here for binary search tax calls (also used in Step 6)
        num_medicare = 0
        if age >= 65:
            num_medicare += 1
        if current_fs == "married_filing_jointly" and spouse_age is not None and spouse_age >= 65:
            num_medicare += 1

        # --- Step 5: Discretionary withdrawals ---
        if use_net_gross_up:
            # Binary search: find exact gross withdrawal yielding net_target_this_year after tax.
            # Replaces the prev_eff_rate gross-up; converges to $1 precision in ≤50 iterations.
            remaining_need = _solve_discretionary_need(
                net_target=net_target_this_year,
                accts=accts,
                withdrawal_strategy=withdrawal_strategy,
                ord_income_pre=ordinary_income,
                ltcg_pre=ltcg_income,
                rmd_total=rmd_total,
                total_ss=total_ss,
                inv_ordinary=inv_ordinary,
                inv_ltcg=inv_ltcg,
                rental_income=rental_income,
                hc_cost=hc_cost,
                current_fs=current_fs,
                state=state,
                age=age,
                spouse_age=spouse_age,
                num_medicare=num_medicare,
                state_rate=state_rate,
                bracket_factor=bracket_factor,
                aca_enabled=aca_enabled,
                aca_household=aca_household,
                irmaa_magi=_irmaa_magi,
                plan_year=plan_year,
            )
        else:
            # total_spending_need already includes conv_tax_estimate (added after Step 3).
            remaining_need = max(0.0, total_spending_need - passive_income_total - rmd_total)
        withdrawal_detail = {}
        total_discretionary_withdrawn = 0.0
        bank_withdrawn = 0.0
        taxable_withdrawn = 0.0
        traditional_withdrawn = 0.0
        roth_withdrawn = 0.0
        withdrawal_ltcg = 0.0

        # 5_bank. Bank/cash accounts first (no tax cost, low return — drain first).
        # Respect per-account bank_buffer: leave that amount as a cash reserve.
        for a in sorted([a for a in accts if a["type"] in BANK_TYPES], key=lambda x: -x["balance"]):
            if remaining_need <= 0:
                break
            _buf = a.get("bank_buffer", 0.0)
            _avail = max(0.0, a["balance"] - _buf)
            w, oi, lg = _withdraw_from(a, min(remaining_need, _avail))
            remaining_need -= w
            total_discretionary_withdrawn += w
            bank_withdrawn += w
            withdrawal_detail[a["name"]] = withdrawal_detail.get(a["name"], 0) + w

        # 5a. Taxable / REIT — proportional across "normal" priority accounts.
        # Accounts flagged withdraw_priority="last" are held until everything else is exhausted.
        def _withdraw_taxable_proportional(candidates, need):
            nonlocal ordinary_income, ltcg_income, withdrawal_ltcg
            nonlocal total_discretionary_withdrawn, taxable_withdrawn
            active = [a for a in candidates if a["balance"] > 0]
            if not active or need <= 0:
                return need
            total_bal = sum(a["balance"] for a in active)
            to_withdraw = min(need, total_bal)
            for a in active:
                share = to_withdraw * (a["balance"] / total_bal)
                w, oi, lg = _withdraw_from(a, share)
                ordinary_income += oi
                ltcg_income += lg
                withdrawal_ltcg += lg
                total_discretionary_withdrawn += w
                taxable_withdrawn += w
                withdrawal_detail[a["name"]] = withdrawal_detail.get(a["name"], 0) + w
            return max(0.0, need - to_withdraw)

        taxable_normal = [a for a in accts if a["type"] in TAXABLE_TYPES
                          and a.get("withdraw_priority", "normal") != "last"]
        taxable_last   = [a for a in accts if a["type"] in TAXABLE_TYPES
                          and a.get("withdraw_priority", "normal") == "last"]
        remaining_need = _withdraw_taxable_proportional(taxable_normal, remaining_need)

        if withdrawal_strategy == "roth_preservation":
            # 5b. Drain traditional accounts fully before touching Roth.
            # Accepts higher brackets now to let Roth grow tax-free longer.
            for a in sorted([a for a in accts if a["type"] in TRADITIONAL_TYPES], key=lambda x: -x["balance"]):
                if remaining_need <= 0:
                    break
                w, oi, lg = _withdraw_from(a, remaining_need)
                ordinary_income += oi
                remaining_need -= w
                total_discretionary_withdrawn += w
                traditional_withdrawn += w
                withdrawal_detail[a["name"]] = withdrawal_detail.get(a["name"], 0) + w

            # 5c. Roth — only once traditional is exhausted
            for a in sorted([a for a in accts if a["type"] in ROTH_TYPES], key=lambda x: -x["balance"]):
                if remaining_need <= 0:
                    break
                w, oi, lg = _withdraw_from(a, remaining_need)
                remaining_need -= w
                total_discretionary_withdrawn += w
                roth_withdrawn += w
                withdrawal_detail[a["name"]] = withdrawal_detail.get(a["name"], 0) + w

        else:
            # tax_efficient (default): fill traditional to top of 22% bracket, then Roth,
            # then overflow back to traditional if still short.
            std_ded = standard_deduction_for(current_fs, age, spouse_age, bracket_factor)
            traditional_ceiling = BRACKET_CEILINGS[current_fs].get(0.22, 1e9) * bracket_factor + std_ded

            # 5b. Traditional up to 22% ceiling
            for a in sorted([a for a in accts if a["type"] in TRADITIONAL_TYPES], key=lambda x: -x["balance"]):
                if remaining_need <= 0:
                    break
                # Taxable SS occupies the same bracket room, so it belongs in the headroom.
                trad_headroom = max(0.0, traditional_ceiling - ordinary_income
                                    - _taxable_ss(ordinary_income, ltcg_income, total_ss, current_fs))
                w_amount = min(remaining_need, trad_headroom)
                w, oi, lg = _withdraw_from(a, w_amount)
                ordinary_income += oi
                ltcg_income += lg
                remaining_need -= w
                total_discretionary_withdrawn += w
                traditional_withdrawn += w
                withdrawal_detail[a["name"]] = withdrawal_detail.get(a["name"], 0) + w

            # 5c. Roth
            for a in sorted([a for a in accts if a["type"] in ROTH_TYPES], key=lambda x: -x["balance"]):
                if remaining_need <= 0:
                    break
                w, oi, lg = _withdraw_from(a, remaining_need)
                remaining_need -= w
                total_discretionary_withdrawn += w
                roth_withdrawn += w
                withdrawal_detail[a["name"]] = withdrawal_detail.get(a["name"], 0) + w

            # 5d. Fall back to remaining Traditional if still short
            if remaining_need > 0:
                for a in sorted([a for a in accts if a["type"] in TRADITIONAL_TYPES], key=lambda x: -x["balance"]):
                    if remaining_need <= 0:
                        break
                    w, oi, lg = _withdraw_from(a, remaining_need)
                    ordinary_income += oi
                    remaining_need -= w
                    total_discretionary_withdrawn += w
                    traditional_withdrawn += w
                    withdrawal_detail[a["name"]] = withdrawal_detail.get(a["name"], 0) + w

        # 5e. Last-resort taxable accounts (e.g. bond funds held as buffer)
        remaining_need = _withdraw_taxable_proportional(taxable_last, remaining_need)

        # Total cash received from all sources this year.
        # Uses total_ss directly (not ss_taxable) to avoid double-counting.
        # Includes Roth withdrawals and taxable basis returns via total_discretionary_withdrawn.
        total_cash_received = (
            rmd_total + total_discretionary_withdrawn
            + total_ss + rental_income + inv_ordinary + inv_ltcg
        )

        # Reinvest surplus cash above the spending target.
        # Non-fixed mode: computed now (before taxes) using gross spending estimate.
        # Fixed mode: computed after Step 6 taxes for exactness.
        if not fixed_net_mode:
            surplus_reinvested = max(0.0, total_cash_received - total_spending_need)
            if surplus_reinvested > 0:
                _dest, _placed = _reinvest_surplus(accts, surplus_reinvested, ret_return)
                if _dest is None:
                    # Nothing in the plan can hold cash. Treat the excess as consumed rather
                    # than silently deleting it, so the cash-flow identity still balances.
                    warnings.append({
                        "age": age,
                        "type": "surplus_unplaceable",
                        "message": (
                            f"Age {age}: ${surplus_reinvested:,.0f} of surplus income could not be "
                            f"reinvested — this plan has no taxable brokerage or bank account to "
                            f"hold it. Add one to model the excess being saved."
                        ),
                    })
                    surplus_reinvested = 0.0
                if surplus_reinvested > total_spending_need * 0.1:
                    warnings.append({
                        "age": age,
                        "type": "rmd_excess",
                        "message": f"Age {age}: Income (${total_cash_received:,.0f}) exceeded spending target by ${surplus_reinvested:,.0f} — excess reinvested.",
                    })
        else:
            surplus_reinvested = 0.0  # computed after Step 6 taxes

        # --- Step 6: IRMAA + NIIT ---
        # Final SS taxability, now that the complete year's AGI is known — conversions,
        # harvested and rebalanced gains, and every withdrawal included. Only now is the
        # taxable portion folded into ordinary income.
        ss_taxable = _taxable_ss(ordinary_income, ltcg_income, total_ss, current_fs)
        ordinary_income += ss_taxable

        # NII = ordinary dividends + LTCG income (qualified divs + gains) + passive rental.
        # Excludes: RMDs, traditional withdrawals, SS — those are ordinary income but not NII.
        nii = inv_ordinary + ltcg_income + rental_income

        taxes = calculate_year_taxes(
            ordinary_income=ordinary_income,
            ltcg_income=ltcg_income,
            filing_status=current_fs,
            state=state,
            age=age,
            spouse_age=spouse_age,
            num_medicare_eligible=num_medicare,
            ss_income=total_ss,
            state_tax_rate=state_rate,
            net_investment_income=nii,
            ss_taxable_amount=ss_taxable,
            bracket_factor=bracket_factor,
            irmaa_magi=_irmaa_magi,
            plan_year=plan_year,
        )
        lifetime_taxes += taxes["total"]
        magi_history.append(taxes["magi"])

        # --- ACA premium tax credit (pre-65 marketplace coverage) ---
        # hc_cost is the gross premium; the subsidy reduces the retiree's net cost. Whether
        # the ACA cliff constraint is "active" is reported for every pre-65 year so the user
        # can see when income has pushed them over the 400%-FPL cliff (subsidy → $0).
        aca_gross_premium = hc_cost if (aca_enabled and age < 65) else 0.0
        aca_subsidy = 0.0
        aca_cliff_active = False
        if aca_enabled and age < 65:
            aca_subsidy = calculate_aca_ptc(
                taxes["magi"], hc_cost, aca_household, bracket_factor)
            _aca_cliff_magi = aca_fpl(aca_household, bracket_factor) * ACA_FPL_CLIFF_RATIO
            aca_cliff_active = taxes["magi"] > _aca_cliff_magi
            if aca_cliff_active and hc_cost > 0:
                warnings.append({
                    "age": age,
                    "type": "aca_cliff",
                    "message": (
                        f"Age {age}: MAGI ${taxes['magi']:,.0f} exceeds the ACA 400%-FPL cliff "
                        f"(${_aca_cliff_magi:,.0f}) — no premium subsidy, paying the full "
                        f"${hc_cost:,.0f} premium."
                    ),
                })
            elif aca_subsidy > 0:
                # Proactive alert when MAGI is within $10k of the cliff and losing the subsidy hurts.
                _gap = _aca_cliff_magi - taxes["magi"]
                if 0 < _gap <= 10_000:
                    warnings.append({
                        "age": age,
                        "type": "aca_approaching",
                        "message": (
                            f"Age {age}: MAGI ${taxes['magi']:,.0f} is ${_gap:,.0f} below the ACA "
                            f"400%-FPL cliff (${_aca_cliff_magi:,.0f}). Staying below preserves "
                            f"~${aca_subsidy:,.0f}/yr in premium subsidy."
                        ),
                    })
        # Net healthcare cost the retiree actually bears this year.
        hc_cost_net = max(0.0, hc_cost - aca_subsidy)
        lifetime_healthcare += hc_cost_net
        lifetime_aca_subsidy += aca_subsidy

        if taxes["irmaa_tier_crossed"]:
            warnings.append({
                "age": age,
                "type": "irmaa",
                "message": f"Age {age}: IRMAA surcharge of ${taxes['federal_irmaa']:,.0f} applies (MAGI ${taxes['magi']:,.0f}).",
            })
        # Proactive IRMAA cliff alert — fires when MAGI is within $10,000 of the next tier.
        if age >= 65 and num_medicare > 0:
            _magi = taxes["magi"]
            for _i, (_mfj_u, _sing_u, _pb, _pd) in enumerate(IRMAA_TIERS[:-1]):
                _tier_upper = _mfj_u if current_fs == "married_filing_jointly" else _sing_u
                if _tier_upper is None:
                    continue
                _scaled = _tier_upper * bracket_factor
                if _magi < _scaled and _magi >= _scaled - 10000:
                    _nx = IRMAA_TIERS[_i + 1]
                    _add = (_nx[2] + _nx[3] - _pb - _pd) * 12 * num_medicare
                    if _add > 0:
                        warnings.append({
                            "age": age,
                            "type": "irmaa_approaching",
                            "message": (
                                f"Age {age}: MAGI ${_magi:,.0f} is ${_scaled - _magi:,.0f} below "
                                f"the next IRMAA tier (${_scaled:,.0f}). "
                                f"Staying below saves ${_add:,.0f}/yr in Medicare surcharges."
                            ),
                        })
                    break

        # Fixed-net mode: compute exact surplus now that actual taxes are known.
        # Binary search makes total_cash - taxes - hc_cost ≈ net_target, so surplus
        # is typically ~$0. In RMD-heavy years where passive income alone exceeds
        # the target, surplus captures and reinvests the excess.
        if fixed_net_mode:
            surplus_reinvested = max(0.0, total_cash_received - taxes["total"] - hc_cost_net - net_target_this_year)
            if surplus_reinvested > 0:
                _dest, _placed = _reinvest_surplus(accts, surplus_reinvested, ret_return)
                if _dest is None:
                    warnings.append({
                        "age": age,
                        "type": "surplus_unplaceable",
                        "message": (
                            f"Age {age}: ${surplus_reinvested:,.0f} of surplus income could not be "
                            f"reinvested — this plan has no taxable brokerage or bank account to "
                            f"hold it. Add one to model the excess being saved."
                        ),
                    })
                    surplus_reinvested = 0.0
                if surplus_reinvested > net_target_this_year * 0.1:
                    warnings.append({
                        "age": age,
                        "type": "rmd_excess",
                        "message": f"Age {age}: Income (${total_cash_received:,.0f}) exceeded spending target by ${surplus_reinvested:,.0f} — excess reinvested.",
                    })
            total_spending_need = net_target_this_year + taxes["total"] + hc_cost_net

        # --- Step 7: Apply returns, inflate, advance ---
        for a in accts:
            if market_returns is not None:
                # Stochastic per-account return for this year (crash shocks already baked in).
                a["balance"] *= (1 + market_returns[year_idx].get(a["id"], 0.0))
            else:
                always_own = a["type"] in {"rental_property", "bank"}
                if always_own or not a.get("use_global_return_rate", True):
                    a["balance"] *= (1 + a.get("return_rate", 0.05))
                else:
                    a["balance"] *= (1 + ret_return)

        # Cumulative inflation factor FOR THE YEAR JUST SIMULATED (1.0 in the first
        # simulated year), captured before the advance below. Reported so callers can
        # deflate nominal figures to start-of-plan dollars using the path actually
        # realized — which matters under a stochastic inflation sequence, where
        # (1 + inflation) ** years is wrong.
        cum_inflation = _gk_cum_infl_factor

        spending_target *= (1 + infl_this_year)
        # SS COLA — benefits grow roughly with CPI each year, matching the inflation assumption.
        ss_benefit *= (1 + infl_this_year)
        spouse_ss *= (1 + infl_this_year)   # 0 after survivor transition; harmless
        _spending_floor_real *= (1 + infl_this_year)
        _hc_infl_factor *= (1 + infl_this_year + (hc_inflation - inflation))
        _gk_cum_infl_factor *= (1 + infl_this_year)
        total_balance = sum(a["balance"] for a in accts)

        # After-tax spending = what was actually consumed (cash received minus
        # surplus reinvested minus taxes). Excludes reinvested surplus so that
        # RMD excess and passive income windfalls don't inflate this figure.
        spendable_cash = total_cash_received - surplus_reinvested
        after_tax_spending = spendable_cash - taxes["total"]
        actual_after_tax_net = after_tax_spending - hc_cost_net

        # --- Plan-failure detection ---
        # "Depleted" means the portfolio could no longer fund the planned spending — not
        # merely that total_balance reached $0. A frozen bank_buffer (or any reserve the
        # withdrawal cascade refuses to cross) keeps total_balance permanently above zero,
        # so the old `total_balance <= 0` test silently scored starved plans as successes:
        # a Monte Carlo trial coming to rest on an untouchable $50k cash buffer reported
        # success even though it could not pay a $240k spend. Detect the real shortfall
        # instead. (This also avoids the inverse error of flagging an income-sustained plan
        # — SS/rental covering spending at a $0 balance — as failed.)
        # Measured in DOLLARS, not just as a flag: the optimizer's needs-constrained
        # objective ranks infeasible plans by how badly they miss, and a plan that falls
        # $2k/yr short is categorically different from one that falls $80k/yr short even
        # though both set portfolio_depleted_age.
        if use_net_gross_up:
            shortfall_amount = max(0.0, net_target_this_year - actual_after_tax_net)
        else:
            shortfall_amount = max(0.0, remaining_need)
        # ONE definition of "short", used by the column, the summary aggregate, the
        # optimizer's needs test and its shortfall price alike: above the fixed-net binary
        # search's own $1 convergence tolerance. Reporting the sub-dollar residual as a
        # shortfall would make a fully solved plan look marginally infeasible and charge
        # the needs-constrained objective its 25x shortfall price on pure solver noise.
        spending_shortfall = shortfall_amount > 1.0
        if spending_shortfall:
            lifetime_spending_shortfall += shortfall_amount
            years_with_shortfall += 1
        else:
            shortfall_amount = 0.0
        if spending_shortfall and portfolio_depleted_age is None:
            portfolio_depleted_age = age
            warnings.append({
                "age": age,
                "type": "depletion",
                "message": f"Portfolio depleted at age {age}.",
            })

        # Update prev_eff_rate — used only for Step 4 LTCG harvest estimation.
        # (Fixed-net spending uses binary search; this rate is no longer used for gross-up.)
        _basis_return = max(0.0, taxable_withdrawn - withdrawal_ltcg)
        _non_taxable = bank_withdrawn + _basis_return + roth_withdrawn
        _taxable_spendable = max(1.0, spendable_cash - _non_taxable)
        _withdrawal_taxes = max(0.0, taxes["total"] - conv_tax_estimate)
        _computed_rate = min(0.45, max(0.05, _withdrawal_taxes / _taxable_spendable))
        prev_eff_rate = max(_computed_rate, prev_eff_rate * 0.80)
        # Update LTCG rate separately so dividend-heavy portfolios aren't over-grossed.
        if ltcg_income > 0:
            prev_ltcg_rate = min(0.25, taxes["federal_ltcg"] / max(1.0, ltcg_income))

        # Stable discount rate for tax-adjusted portfolio valuation.
        # Uses income accounting (not cash flows) so conversion-tax-payment cash doesn't
        # inflate the denominator and suppress the rate. Also won't collapse to the 5% floor
        # when conv_tax_estimate overshoots actual taxes (a risk with max(target, prev_eff_rate)).
        # Floor of 12%: minimum meaningful pre-tax discount for a retiree with traditional income.
        _nc_income = max(1.0, ordinary_income + ltcg_income - roth_conversion_amount)
        _nc_taxes = max(0.0, taxes["total"] - conv_tax_estimate)
        _trad_adj_rate = min(0.45, max(0.12, _nc_taxes / _nc_income))

        rows.append({
            "age": age,
            "spending_target": total_spending_need,
            "net_spending_target": net_target_this_year,
            "actual_after_tax_net": actual_after_tax_net,
            "spending_shortfall": shortfall_amount,
            "cum_inflation": cum_inflation,
            "spending_override_active": age in spending_overrides,
            "ss_income": total_ss,
            "rental_income": rental_income,
            "investment_income": inv_ordinary + inv_ltcg,
            "rmd_amount": rmd_total,
            "taxable_withdrawal": taxable_withdrawn,
            "traditional_withdrawal": traditional_withdrawn,
            "roth_withdrawal": roth_withdrawn,
            "bank_withdrawal": bank_withdrawn,
            "roth_conversion": roth_conversion_amount,
            "qual_dividends": inv_ltcg,
            "harvest_ltcg": harvest_ltcg,
            "withdrawal_ltcg": withdrawal_ltcg,
            "ordinary_income": ordinary_income,
            "ltcg_income": ltcg_income,
            "rebalance_ltcg": rebalance_ltcg,
            "magi": taxes["magi"],
            "irmaa_magi": taxes["irmaa_magi"],
            "std_deduction": taxes["std_deduction"],
            "federal_ordinary_tax": taxes["federal_ordinary"],
            "federal_ltcg_tax": taxes["federal_ltcg"],
            "federal_niit": taxes["federal_niit"],
            "federal_irmaa": taxes["federal_irmaa"],
            "state_tax": taxes["state_tax"],
            "total_tax": taxes["total"],
            "effective_tax_rate": taxes["effective_rate"],
            "surplus_reinvested": surplus_reinvested,
            "healthcare_cost": hc_cost_net,
            "aca_gross_premium": aca_gross_premium,
            "aca_subsidy": aca_subsidy,
            "aca_cliff_active": aca_cliff_active,
            "after_tax_spending": after_tax_spending,
            "start_portfolio": start_portfolio,
            "total_portfolio": total_balance,
            "tax_adj_total_portfolio": max(0.0, total_balance - sum(
                a["balance"] for a in accts if a["type"] in TRADITIONAL_TYPES
            ) * _trad_adj_rate),
            **{f"bal_{a['name'].replace(' ','_')}": a["balance"] for a in accts},
            **{f"wd_{a['name'].replace(' ','_')}": rmd_detail.get(a["name"], 0.0) + withdrawal_detail.get(a["name"], 0.0) for a in accts},
            **{f"conv_from_{a['name'].replace(' ','_')}": conv_from_detail.get(a["name"], 0.0) for a in accts},
            **{f"conv_to_{a['name'].replace(' ','_')}": conv_to_detail.get(a["name"], 0.0) for a in accts},
        })

    df = pd.DataFrame(rows)

    summary = {
        "lifetime_taxes": lifetime_taxes,
        "lifetime_healthcare": lifetime_healthcare,
        "lifetime_aca_subsidy": lifetime_aca_subsidy,
        "lifetime_passive_income": lifetime_passive_income,
        "portfolio_depleted_age": portfolio_depleted_age,
        "warnings": warnings,
        "conversion_vintages": conversion_vintages,
        "final_accounts": accts,
        "gk_cuts": _gk_cuts,
        "gk_raises": _gk_raises,
        "gk_floor_clamps": _gk_floor_clamps,
        "gk_min_real_ratio": _gk_min_real_ratio,
        "harvest_skipped_years": harvest_skipped_years,
        "lifetime_spending_shortfall": lifetime_spending_shortfall,
        "years_with_shortfall": years_with_shortfall,
    }

    return df, summary
