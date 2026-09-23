# Retirement Planner

A personal retirement planning app built with Python and Streamlit. Model your retirement projections, run Monte Carlo simulations, compare withdrawal strategies, and track your progress over time.

> **Warning:** This app is a work in progress and may contain errors. Use results for informational purposes only and verify any financial figures independently.

---

## Features

- **Retirement Projections** — Year-by-year accumulation and drawdown modeling across multiple account types (401k, Roth IRA, taxable brokerage, real estate, etc.)
- **Tax Calculations** — Federal, California, and Montana state tax, RMDs, Social Security taxability, IRMAA, LTCG, NIIT, and the ACA pre-65 premium subsidy (with its 400%-FPL cliff)
- **Tax-Adjusted Valuation** — legacy and comparison figures discount pre-tax balances for embedded tax liability, so cross-strategy comparisons are apples-to-apples
- **Withdrawal Strategies** — Tax-efficient, Roth-preservation, and traditional-first strategies with binary search solver for net-spending accuracy
- **Monte Carlo Simulation** — Probability of success across up to 10,000 simulated market scenarios; CMA Log-Normal (v2) and standard normal (v1) engines, both running the full plan (strategy parity)
- **Strategy Optimizer** — Random-search optimizer (v1: withdrawal + Roth conversions, robust/tax-smoothing objectives; v2: adds actuarially re-priced Social Security start age and IRMAA/ACA cliff-aware conversion amounts) to maximize after-tax lifetime wealth
- **Scenario Management** — Save, load, and compare multiple planning scenarios with name validation
- **Account Management** — Track balances, contributions, employer match, and per-account return rates
- **Progress Tracking** — Check-in system to compare actual vs. projected balances over time

---

## Getting Started

**Quick start:**
```
git clone https://github.com/mcleanjx/retirementplanner.git
cd retirementplanner
pip install -r requirements.txt
streamlit run app.py
```

---

## Requirements

| Package | Version |
| ------- | ------- |
| Python | >= 3.10 |
| streamlit | >= 1.45.0 |
| plotly | >= 5.22.0 |
| pandas | >= 2.2.0 |
| numpy | >= 1.26.0 |

---

## Project Structure

| File | Purpose |
| ---- | ------- |
| `app.py` | Main Streamlit UI |
| `projections.py` | Accumulation phase calculations |
| `withdrawals.py` | Retirement drawdown simulation |
| `taxes.py` | Federal and state tax engine |
| `montecarlo.py` / `montecarlo_v2.py` | Monte Carlo simulation (v1 normal, v2 log-normal) |
| `optimizer.py` | Strategy optimizer v1 (withdrawal order + Roth conversions) |
| `optimizer_v2.py` | Strategy optimizer v2 (+ SS timing, IRMAA/ACA cliff-aware conversions) |
| `scenarios.py` | Scenario save/load/delete |
| `charts.py` | Plotly chart helpers |
| `constants.py` | Tax brackets, RMD tables, and other constants |

Scenario data is stored in `scenarios/` and tracking data in `scenarios/tracking/`. Both folders are created automatically on first run.

---

## Releases

### v2.0.1 — September 2026
- **RMD fixes** — required minimum distributions now (1) use each account **owner's own age** rather than the primary's, so a spouse-owned traditional account follows the spouse's schedule instead of being forced onto the primary's, and (2) apply the **SECURE 2.0 birth-year start age** (73 for those born 1951–1959, **75 for born 1960+**) instead of a hardcoded 73. Both flow through the Monte Carlo engines and optimizers automatically
- **Scenario comparison** — the "Compare with another scenario" table gained a **Tax-Adjusted at End of Plan** row so two scenarios' legacies compare apples-to-apples

### v2.0 — July 2026
- **Tax-adjusted portfolio valuation** threaded through the deterministic sim, both Monte Carlo engines, the optimizer, and the UI — legacy figures are discounted for embedded tax so strategies compare apples-to-apples
- **ACA premium subsidy modeled as a real cost** (opt-in) — the pre-65 marketplace Premium Tax Credit and its 400%-FPL cliff are now priced into the simulation and the fixed-net solver, matching how IRMAA is already handled
- **Actuarial Social Security re-pricing** — when the optimizer moves the claiming age it rescales the benefit by the correct early-claim reduction / delayed-retirement credit (FRA 67) instead of paying the same dollar benefit at every age
- **Robust optimizer mode** and an opt-in **tax-smoothing conversion objective** (Kitces marginal-rate equivalency) so the Roth-conversion recommendation no longer flips on a fractional return-rate nudge, plus a **suggested fill-to-rate curve**
- **Montana LTCG preferential rates** (HB337 2026), **separate healthcare inflation rate**, and a **first-year market-crash stress test**
- Fixed `bracket_ceiling_for_rate` returning 0 for 32%/35% brackets; Monte Carlo now delegates the full plan to the deterministic engine (strategy parity). Test suite at 400 passing, ruff clean
- See [CHANGELOG.md](CHANGELOG.md) for the full list

### v1.4 — May 2026
- **Optimizer v2** — new `optimizer_v2.py` extends the random-search optimizer with two additional decision variables:
  - Social Security start age (62–70) for primary and spouse — the 8%/yr delay credit is fully evaluated across all trial scenarios
  - IRMAA-aware and ACA cliff-aware Roth conversion amounts — the optimizer now explicitly targets the $218K IRMAA Tier-0 ceiling (avoiding $1,148–$6,936/person/yr in Medicare surcharges) and the ~$84.6K ACA 400%-FPL cliff (preserving $10–20K/yr in marketplace subsidies for pre-65 retirees)
- Optimizer tab now has a v1/v2 radio selector; v2 shows SS start ages and cliff management detail in the Recommended Strategy Settings table
- Fixed stale UI text that incorrectly described v2 as including a "cash buffer" and "spending smile" (those were removed before release)

### v1.3 — May 2026
- Added comprehensive user guide covering all features, data inputs, and model assumptions
- Fixed Streamlit session-state conflict on scenario name widget
- Corrected stale test expectation (invalid scenario names are rejected, not silently sanitized)
- README and documentation cleanup

### v1.2 — May 2026
- Removed stale CAPE adjustment infrastructure from Monte Carlo v2 (hardcoded value would have silently gone stale)
- Removed simplified wizard mode (`simplified.py`) — superseded by the full UI
- Added `CLAUDE.md` and `CONSIDERATIONS.md` to document open questions and design tradeoffs

### v1.1 — May 2026
- Binary search solver for fixed-net spending accuracy (replaces effective-rate gross-up)
- Per-account return rate override (`use_global_return_rate` flag)
- LTCG harvesting in retirement simulation
- Scenario name validation with clear error messaging
- Comprehensive test suite (300+ tests across all modules)

### v1.0 — Initial release
- Full retirement accumulation and drawdown simulation
- Federal + California state tax engine (RMDs, SS taxability, IRMAA, LTCG, NIIT)
- Monte Carlo v1 (normal returns) and v2 (log-normal, correlated equity/bond, stochastic inflation)
- Strategy optimizer
- Scenario save/load/compare
- Progress tracking with check-in system

---

## License

Personal use only.
