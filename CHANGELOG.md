# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/), and this project uses semantic
versioning.

## [2.3.0] — 2026-12-07

Fixes a convention mismatch between the two halves of the engine: the accumulation phase
was taxing dividends, interest and rent and then **throwing the income away**.

### Fixed

- **Accumulation now credits investment income, so an account earns the Total Return the
  app advertises** — the return rate is *capital appreciation only*. The UI label says so
  ("Retirement Return Rate — capital appreciation"), the Accounts tab prints
  `Total Return = Return Rate + Qual. Div Yield + Ord. Income Yield` as "the full expected
  annual return for the account", and the spec repeats it
  (`docs/research/prompt.md:828,835`). The dividend and interest yields are therefore real
  cash the account distributes. `simulate_retirement` has always read this correctly — the
  yield funds spending and anything not needed is reinvested via `_reinvest_surplus` — but
  `project_accumulation` computed the income, taxed it, recorded it in `passive_income`,
  and then never credited it to the balance or the basis. The saver paid tax on money they
  never received, and the account compounded at the bare price rate. **A taxable account
  set to 6.5% with the app's own default 1.5% / 0.5% brokerage yields realized 6.50%
  instead of the advertised 8.50%, every year, compounding.** Measured on a no-contribution
  $1M sleeve: 30 years understated it by **66%**. Across the saved scenarios the
  retirement-date portfolio rises 0.35%–9.11%; because that balance sheet seeds every
  downstream retirement, Monte Carlo and optimizer run, the leverage is larger at the far
  end — `Josh and Connie 2` gains **+$196,825 at retirement from a two-year accumulation
  window, which compounds into +$1,492,756 (+5.5%) of tax-adjusted legacy**;
  `test_large_roth_heavy` +29.3%, `test_rental_income` +24.1%. Fix: the distribution is
  credited to the account after that year's growth (matching how contributions are handled
  — the income is paid out across the year, so giving it a full year of appreciation would
  overstate it) and steps the **basis** up by the same amount, since it is after-tax money
  going back in. Leaving basis flat had been charging LTCG in retirement on dollars already
  taxed as a dividend during accumulation — **$1,629,928** of double-taxed basis on the
  30-year case, ~$388k of phantom future tax at CA+federal rates. New per-year column
  `income_reinvested`.
- **`deduct_accumulation_tax_drag` now takes the tax out of the income, not out of
  principal** — with the flag on, the account previously lost the distribution *and* had
  the tax on it subtracted from the balance, so it was charged twice over. It now reinvests
  the distribution net of its own tax, which is what the flag was always meant to express.
  With the flag off, the gross distribution is reinvested and the tax is paid from salary
  (the documented default). Realized return is then bounded strictly between the price rate
  and the advertised total return.
- **Rent is no longer reinvested into the property that produced it** — net rental income
  is cash and cannot buy more of the same house, so compounding it at the property's
  appreciation rate would be wrong. It is routed through `_reinvest_surplus`, the project's
  single source of truth for where loose cash goes (highest-*effective*-return taxable
  account, else bank), which also steps basis up and already guarantees the money is never
  silently destroyed. Pooled across the year and placed *after* the per-account pass: a
  mid-pass deposit would land in an account whose start-of-year snapshot had already been
  taken, reintroducing the account-order dependence fixed in 2.1.0. A plan with no taxable
  or bank account reports the rent as not reinvested and the app warns, rather than leaving
  the row claiming cash that went nowhere.
- **Accumulation income display no longer counts a year it never applied** — the
  `retirement_age` row is a hand-off snapshot whose income the retirement engine computes
  itself, but the lifetime tax-drag total summed it anyway. The Accumulation tab now
  reports income, tax and reinvested amounts over the simulated years only, and states
  which of the two tax conventions is in force.

### Changed

- **Retirement Return Rate caption now states the convention plainly** — it already told
  users to net the yield out of the rate, but softly, and the 6.5% default is itself
  derived from a *total* return (Shiller real equity ~7.1–7.3% less a blend haircut). With
  the yields now actually compounding, leaving the default at 6.5% alongside the default
  brokerage yields models an 8.5% total return on that sleeve. The caption says so and
  gives the arithmetic.

### Notes

- **Correction to the 2.1.0 entry below.** It states the undeducted accumulation tax drag
  "compounds to ~13% of the retirement-date portfolio" for a 30-year California
  accumulator. Re-measured: that is the **taxable sleeve** figure (12.6%); the
  portfolio-level cost for a saver holding half in a brokerage is **6.6%**. It only reaches
  ~13% of the *total* for someone saving essentially everything in taxable.
  `docs/research/prompt.md` has been corrected in place; the 2.1.0 entry is left as
  written, since it is the record of what was claimed at the time.
- **Not changed: the CMA presets inject total returns into a price-only slot.** The
  Monte Carlo presets (Vanguard 2026 VCMM, BlackRock, JPMorgan LTCMA, 2022 consensus) are
  published **total**-return figures, and `_build_market_returns` feeds them straight in as
  `eq_mean_override` / `bd_mean_override` while `simulate_retirement` separately adds each
  account's yield on top — so a taxable account under a preset earns CMA total return plus
  its yield. The preset selector defaults to "User-defined" (`index=0`), so the default
  path is unaffected and this is a trap rather than a live defect; a correct fix nets each
  preset's assumed yield out of its mean, which the published figures do not break out.
  Logged in `CONSIDERATIONS.md`.
- Suite: **528 passed, 69 skipped** (415 test functions, up from 404). `ruff` clean, app
  boots. New class `TestAccumulationTotalReturn` (10 cases) pins the convention: the
  realized CAGR equals rate + yields to **0.00 bp** over 30 years, a zero-yield control
  still equals the price rate exactly, basis rises by exactly what was reinvested, rent
  does not compound inside the property, placement is independent of account order, and
  unplaceable rent is reported rather than credited. All 7 mutants authored against the fix
  were caught — including crediting the income before growth instead of after, which moves
  the result by one year of return. Worth knowing: the pre-existing suite stayed **fully
  green** against this bug, because nothing had ever asserted what the accumulation phase
  compounds at.

## [2.2.0] — 2026-12-06

Reframes what the optimizer maximizes. The objective is now, optionally, **maximum
accumulation of wealth given spending needs**: spending is treated as a requirement to
be funded rather than a reward to be traded against the estate. The need itself is
calculated and displayed alongside the recommended strategy, because a wealth figure
means nothing without the constraint it respected.

### Added — needs-constrained objective

- **New optimizer objective `max_wealth`.** `optimizer._score` takes an `objective`
  argument: `"balanced"` (the previous and still the library default) scores
  `lifetime_spending + legacy_weight × final_wealth`; `"max_wealth"` scores terminal
  tax-adjusted wealth and prices unmet spending need at `SHORTFALL_AVERSION = 25` per
  dollar. Threaded through `run_optimizer`, `run_optimizer_v2`, `_evaluate_across_band`,
  `_run_tax_smoothing` and `compute_fill_rate_curve`, so the suggested conversion
  fill-to rate agrees with the objective being optimized. An unrecognized value falls
  back to `"balanced"` rather than silently changing what is optimized.
  - Why a steep price rather than a hard constraint: a hard feasibility cut-off makes
    every infeasible plan score identically, leaving the random search no gradient
    telling it which direction is less infeasible. At 25:1 any solvent plan outranks any
    starved one at realistic plan sizes, while the search still prefers a smaller miss.
  - What makes it a genuine constraint and not just a price is the interaction with the
    depletion penalty, which is scaled to the plan's **own** magnitude (from v2.1.0):
    inflating the estate inflates the penalty with it, so a starved plan can never
    out-bid a funded one by simply being bigger. Guarded at estates from $2M to $1B by
    `test_wealth_cannot_be_bought_with_shortfall_at_any_scale`.
  - In this mode `legacy_weight` is **inert** — terminal wealth *is* the objective, and
    scaling an objective by a constant cannot change which plan wins. The UI stops
    offering the slider rather than implying it still does something.
- **`optimizer.compute_spending_needs(ret_df, summary)`** — the "needs" half of the
  answer: annual need in the first and final year (nominal and real), lifetime need,
  how much of it was funded, coverage ratio, where and how badly the plan first falls
  short, the wealth accumulated on top, and that wealth expressed as a multiple of the
  final year's need. Attached as `needs` to the baseline, best and top-10 results of
  every optimizer run (v1, v2 and the tax-smoothing path) via `_attach_needs`.
  - The need is reported in whichever basis the engine states it — after-tax pocket
    money in fixed-net/override years, gross portfolio draw in SWR years (the 4%-rule
    convention is gross of tax). A plan mixing both (SWR with per-year overrides) is
    labelled `basis="mixed"` and the UI says so, rather than quietly adding pre-tax
    dollars to after-tax ones.
  - The lifetime funding breakdown reconciles exactly: inflows (SS, rental, dividends,
    RMDs, and each withdrawal type) less taxes, healthcare and reinvested surplus equals
    the need actually funded, to the cent. Guarded on a real simulation by
    `test_funding_breakdown_reconciles_exactly_on_a_real_simulation`.

### Added — engine reporting

- **Per-year `spending_shortfall` (dollars).** The engine already detected shortfall as
  a boolean; it now reports the dollar gap, so a plan missing $2k/yr is distinguishable
  from one missing $80k/yr even though both set `portfolio_depleted_age`. Aggregated
  into `summary["lifetime_spending_shortfall"]` and `summary["years_with_shortfall"]`.
- **Per-year `cum_inflation`.** The realized cumulative inflation factor for that year
  (1.0 in the first simulated year), so nominal figures can be deflated to
  start-of-plan dollars along the path **actually** realized. This is why it is reported
  rather than recomputed as `(1 + inflation) ** years`, which is wrong under the
  stochastic inflation sequence the v2 Monte Carlo injects.

### Changed

- **One definition of "short".** The engine defines a year as short only above the
  fixed-net binary search's own $1 convergence tolerance. The shortfall column and the
  lifetime aggregate now apply that same tolerance before accumulating, so a fully
  solved plan reports exactly zero instead of a trail of sub-dollar solver residue — which
  would otherwise have made a solved plan look marginally infeasible and charged the
  needs-constrained objective its 25× price on solver noise (measured: $18 of phantom
  penalty on a $1.8M score).
- **UI: "What should the optimizer maximize?"** radio on the Optimizer tab, defaulting
  to *Maximum wealth, spending needs met*. The library default stays `"balanced"` so
  existing programmatic callers are unaffected.
- **UI: "Spending Needs vs. Funding"** table under the baseline-vs-optimized comparison,
  with an explicit success or failure verdict, and a "Where the money comes from"
  expander showing the reconciling lifetime funding breakdown.

### Fixed

- **Two UI captions still described the removed tax term.** The score explanation under
  the strategy-distribution histogram, and the comment above it, both described the
  objective as "lifetime after-tax income − 30% of taxes + legacy weight × legacy". That
  triple-counted tax term was removed in 2.1.0; the text was not updated with it, so the
  app was explaining an objective it no longer used. Both now describe the objective
  actually in force, read off the stored result rather than the live radio (which the
  user may have changed since the run).

### Notes

- In **fixed-net mode with the need fully funded, the two objectives rank identically** —
  lifetime spending is then a constant across trials, so the balanced score differs from
  the max-wealth score only by an affine transform. The practical gain in that case is
  interpretability: at the 20% default legacy weight the balanced score reported a
  $397,651 wealth improvement as "$79,531 of value", understating it 5×. The objectives
  genuinely diverge in SWR and guardrails modes (where the draw floats above the need)
  and whenever the need cannot be fully funded.
- Measured on an over-spent plan (median couple, $170k target): the balanced objective
  picked a plan with $386,495 of Roth conversions and a $5,710,575 lifetime shortfall;
  the needs-constrained objective declined the conversion and delivered $61,398 more of
  the retiree's own spending for the same terminal wealth.
- Suite: 518 passed, 69 skipped (404 test functions). `ruff` clean. The 11 mutants
  authored against this change were all caught; two needed sharper tests first — the
  v2 objective test asserted only that the echoed key and attached needs came back,
  which stayed green with `objective` never reaching `_score`.

## [2.1.0] — 2026-12-06

Correctness audit of the simulation engine, the optimizer objective and the Monte
Carlo calibration. Several of these change recommendations the tool previously made,
so re-run any saved analysis. Full suite green (431 passed) and `ruff` clean.

### Fixed — engine

- **Social Security provisional income omitted capital gains.** `simulate_retirement`
  Step 2 built provisional ("combined") income from ordinary income alone, although the
  IRS worksheet uses AGI — which includes capital gains and qualified dividends. A MFJ
  retiree with $60k of benefits and $70k of qualified dividends was shown $0 of taxable
  SS instead of $51,000. Replaced by `_taxable_ss`, which takes the full AGI.
- **Roth conversions and withdrawals escaped the SS tax torpedo.** Taxable SS was frozen
  in Step 2, before conversions (Step 3), harvested/rebalanced gains (Step 4) and
  discretionary withdrawals (Step 5) were added to income, so none of them could push the
  benefit into the 50%/85% tiers. `ordinary_income` is now held exclusive of taxable SS
  until Step 6 and the taxable share is re-derived from the complete year's AGI. A $150k
  conversion against a $60k benefit had been understating federal tax by ~$11,200/yr.
  Conversion headroom now solves the resulting fixed point (converting makes more SS
  taxable, which consumes the very bracket room being filled), and the fixed-net binary
  search recomputes taxable SS per trial so it feels the torpedo.
- **Surplus reinvestment destroyed cash and depended on account ordering.** The loop
  deposited into whichever taxable-or-bank account appeared *first* in the account list —
  a bank listed ahead of a brokerage parked decades of RMD surplus at the bank's rate (a
  36% swing in final legacy on an otherwise identical plan) — and a plan with neither
  account type matched nothing, deleting the money while still reporting it as reinvested
  ($446k on a trad+Roth-only plan). `_reinvest_surplus` now picks the highest-returning
  taxable account, else the highest-returning bank, and warns (`surplus_unplaceable`)
  when there is no destination rather than losing the cash. Money now conserves exactly.
- **IRMAA used the current year's MAGI.** Medicare sets each year's Part B/D surcharge
  from the return filed two years earlier, so conversions in the pre-Medicare gap years —
  precisely the window the optimizers exploit — carried no IRMAA cost at all. Added
  `IRMAA_LOOKBACK_YEARS` and a rolling MAGI history; `calculate_year_taxes` takes an
  `irmaa_magi` override. The first two simulated years fall back to the current year
  rather than inventing a pre-retirement salary.
- **No age-65+ standard deduction.** Neither the permanent IRC Sec. 63(f) addition nor
  the temporary OBBB senior deduction was modeled, overstating federal tax in every
  post-65 year for the tool's entire user base. Added `standard_deduction_for`, which
  layers the per-senior addition and the $6,000 senior bonus (2025–2028 only, phasing out
  at 6% of MAGI above $75k/$150k) onto the base deduction, and wired it through the tax
  calculation, conversion headroom and withdrawal ceilings.
- **NIIT thresholds were inflation-indexed.** IRC Sec. 1411(b) fixes them at
  $200k/$250k with no indexing, but they were scaled by `bracket_factor`, reaching
  $524k by year 30 and silently flattering every long-horizon plan. No longer scaled.
- **0%-bracket gain harvesting ignored state tax and basis step-up at death.** The
  harvest deliberately reserved 0%-bracket room for withdrawal gains first and then
  harvested the *remainder* — i.e. precisely the slice most likely to be bequeathed and
  stepped up tax-free — so a California resident paid ~9.3% state tax for a federal
  benefit that may never arrive. New `gain_harvest_mode` assumption: `state_aware`
  (default) harvests only while `f × (fed + s) > s`, where `s` is the measured state
  marginal rate on LTCG and `f` the fraction of the taxable sleeve projected to be sold
  during life; `always` restores the previous behaviour and `never` disables it.

### Fixed — optimizer

- **The objective double-counted taxes and inverted recommendations.** `_score`
  subtracted `lifetime_taxes * 0.30` on top of taxes already reflected in both
  `actual_after_tax_net` and the terminal portfolio, which redefined the objective as tax
  minimization. On `test_trad_heavy_conversions` it recommended a fill-to-10% conversion
  that delivered identical lifetime spending and **$54,675 less** after-tax legacy, purely
  because it cut lifetime tax by $107k. The term is gone.
- **The depletion penalty was a flat $1,000,000** — catastrophic for a $500k plan,
  rounding error for a $30M one, and it scored running dry at 85 the same as at 94. Now
  scaled to the plan's own magnitude and weighted by how early the failure arrives.
- **v2 IRMAA headroom counted gross Social Security.** IRMAA MAGI is AGI plus tax-exempt
  interest, so only the *taxable* portion of the benefit belongs in it; counting the gross
  benefit overstated MAGI and made conversions needlessly timid. `_estimate_nonconv_income`
  now takes `ss_in_magi` ("taxable" for IRMAA, "full" for ACA, which does count the gross
  benefit). The IRMAA and ACA ceilings are also now bracket-indexed to the representative
  year, matching the inflated income they are compared against.

### Fixed — Monte Carlo calibration

- **The same return input meant two different things.** `simulate_retirement` compounds
  `retirement_return_rate` directly (a CAGR), while both MC engines calibrated it as an
  *arithmetic* mean, so the median trial compounded about half the variance lower — the
  median path sat ~17% below the deterministic baseline drawn on the same fan chart over
  30 years, before any sequence-of-returns effect. New `return_rate_convention`
  assumption defaults to `geometric`, converting the target at **portfolio** level (a
  per-sleeve shift overshoots by the diversification benefit) via `_geo_to_arith` and
  `_portfolio_vol`; CMA presets, whose figures are published per sleeve, convert per
  sleeve. v1 applies the equivalent correction to its normal draws. Set to `arithmetic`
  for the previous behaviour. The real `equity_bond_corr` is now threaded into the
  portfolio-volatility calculation instead of defaulting.

### Changed

- Accumulation-phase tax drag remains displayed-but-not-deducted by default (the
  documented spec decision), but the note no longer implies otherwise and a new
  `deduct_accumulation_tax_drag` assumption takes it out of the balances. For a 30-year
  California accumulator the undeducted drag compounds to ~13% of the retirement-date
  portfolio, which then seeds every downstream run.
- Sidebar gains a **Capital Gains Harvesting** control and an **Advanced modelling
  conventions** expander (return convention, accumulation drag).
- Summary dict adds `harvest_skipped_years`; the tax dict adds `irmaa_magi` and
  `std_deduction`.

### Testing

- 27 new regressions across `TestSocialSecurityProvisionalIncome`,
  `TestSurplusReinvestment`, `TestAge65Deductions`, `TestNiitThresholdNotIndexed`,
  `TestIrmaaLookback`, `TestHarvestStateAwareness`, `TestOptimizerObjective` and
  `TestMonteCarloReturnConvention`, including exact money-conservation checks.
- Three existing tests asserted the old, incorrect behaviour and were re-pointed at the
  corrected behaviour: the LTCG-harvest test now states its zero-state-tax precondition,
  the RMD-excess test gives the surplus a destination, and the effective-rate invariant
  excludes IRMAA (a flat premium surcharge, not a rate on income — with the two-year
  lookback a retiree really can owe four figures on near-zero current income).

## [2.0.1] — 2026-09-23

Bug-fix release focused on required minimum distributions, plus a small scenario-
comparison enhancement.

### Fixed
- **Owner-aware RMDs** — `simulate_retirement` computed every traditional
  account's RMD off the primary's age, ignoring the per-account `owner` flag. A
  spouse-owned traditional account is now driven by the spouse's own age
  (reverting to the primary after a survivor rollover), so couples with an age
  gap are no longer forced onto a single schedule. Each spouse's account uses
  its own balance and age (the Uniform Lifetime Table per-owner rule; balances
  are never combined).
- **SECURE 2.0 birth-year RMD start age** — the Required Beginning Age was
  hardcoded at 73 for everyone. It now follows the SECURE 2.0 schedule (73 for
  those born 1951–1959, **75 for born 1960+**), derived per person from their
  birth year via the new `PLAN_BASE_YEAR` anchor and
  `rmd_start_age_for_birth_year()`. The default Roth-conversion window end tracks
  the primary's actual start age. Both fixes flow through the Monte Carlo
  engines and all optimizers automatically (they delegate to
  `simulate_retirement`).

### Added
- **Tax-adjusted portfolio in scenario comparison** — the "Compare with another
  scenario" table gained a **Tax-Adjusted at End of Plan** row so two scenarios'
  legacies compare apples-to-apples.

### Notes
- Not modeled (unchanged): the Joint Life and Last Survivor table for a
  sole-beneficiary spouse more than 10 years younger, and RMD divisors for ages
  101–120 (fall back to the age-100 value).

## [2.0.0] — 2026-07-18

Major release. The headline change is **tax-adjusted portfolio valuation**
threaded through every engine, plus a substantially smarter Roth-conversion
optimizer that reasons about tax arbitrage and robustness rather than a single
mean-return path, and an actuarially correct Social Security claiming model.

### Added
- **Tax-adjusted portfolio valuation** across the deterministic simulation,
  both Monte Carlo engines, the optimizer, and the UI — pre-tax balances are
  discounted for embedded tax liability so legacy/comparison figures are
  apples-to-apples.
- **ACA premium subsidy modeled as a real cost** (opt-in) — the pre-65
  marketplace Premium Tax Credit and its 400%-FPL cliff are now priced into the
  simulation and the fixed-net binary search, closing the asymmetry with IRMAA
  (crossing the cliff was previously free). Surfaced with per-year subsidy /
  cliff columns and a lifetime-subsidy summary.
- **Actuarial Social Security re-pricing in the optimizer** — when the optimizer
  moves the claiming age (62–70) it now rescales the benefit by the correct
  early-claim reduction / delayed-retirement credit (FRA 67) instead of paying
  the same dollar benefit regardless of age.
- **Robust optimizer mode** — scores each Roth-conversion candidate across a
  band of Roth-return assumptions and ranks on a blend of mean and worst-case
  (λ slider), so the recommendation no longer flips on a 0.1pp return nudge.
  Surfaced with a "Robustness to the Return Guess" table.
- **Tax-smoothing conversion objective** — an opt-in alternative to the
  wealth-maximizing objective that decides the conversion amount on tax-rate
  grounds only (Kitces marginal-rate equivalency), reporting a decomposition of
  genuine tax arbitrage vs. asset-location return premium.
- **Suggested conversion fill-to-rate curve** — sweeps the fill-to marginal-rate
  ceiling and scores each on the full after-tax simulation, flagging all-or-
  nothing corners.
- **Separate healthcare inflation rate** — optional override decoupling
  healthcare cost growth from general CPI (preserved through MC variation).
- **First-year market-crash stress test** — a deterministic −20% equity shock in
  the first retirement year, targeting sequence-of-returns risk.
- Version marker surfaced in the page title and sidebar.

### Changed
- Optimizer converts earlier and drains pre-tax accounts more reliably.
- Montana capital gains now taxed at preferential HB337 (2026) LTCG rates rather
  than lumped into ordinary income.
- Accumulation phase now honors the per-account `use_global_return_rate` flag.
- Research/scratch documentation moved under `docs/research/`.

### Fixed
- `bracket_ceiling_for_rate` returned 0 for any marginal rate outside
  {10, 12, 22, 24}% (32%/35% "fill-to-bracket" conversions filled only to the
  standard deduction) — now derived from the authoritative `ORDINARY_BRACKETS`
  table, fixing the suggested-fill-to-rate curve.
- 401(k) contribution-limit handling and mega-backdoor-Roth validation.
- Already-retired Monte Carlo horizon alignment.
- SWR tax treatment aligned between the deterministic and Monte Carlo engines.
- Scenario name preserved when adding/removing accounts.

### Internal
- Monte Carlo engines now delegate the full plan to `simulate_retirement`
  (strategy parity between the Retirement tab, Optimizer, and MC).
- A pre-retirement cash-reserve optimizer dimension was trialed and **reverted**
  before release — it created cash with no offsetting sale/LTCG (phantom cash),
  overstating legacy. Guarded by `TestOptimizerConservesOpeningBalances`.
- New MC-aware receding-horizon optimizer (`optimizer_v3`) — engine and tests
  complete; **not yet wired into the app UI** (experimental).
- Full lint pass (ruff clean); test suite at 400 passing.

## [1.4.0]
- Optimizer v2 (SS timing, IRMAA/ACA-aware conversions), Guyton-Klinger spending
  floor, Montana state tax, optimizer rebalancing, already-retired simulation
  fix, five committed test scenarios, MC research notes and CMA presets.

## [1.3.0]
- Release-notes and README refresh.

## [1.1.0]
- Removed stale CAPE adjustment infrastructure; removed unused wizard module.
