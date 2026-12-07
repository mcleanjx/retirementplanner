 # Monte Carlo for Retirement — Research Notes

*Round 1: 2026-09 (sections 1–10). Round 2: 2026-12-06 refresh (R1–R5), below.*

Synthesis of current best practice for retirement Monte Carlo (Kitces, Pfau, Vanguard / JPM / BlackRock CMAs, Morningstar, Retirement Researcher). Companion to `retirement_monte_carlo.md` (the original v1 spec) and to the engines in `montecarlo.py` / `montecarlo_v2.py`.

The single biggest takeaway: **the most-cited "MC weakness" — fat tails — turns out to be a smaller problem than the silent assumption that annual returns are independent**. Everything below sits downstream of that.

---

## 2026-12-06 refresh — what changed since the September round

Re-checked against the current published CMAs and market data. **No new modeling
research has appeared** (no 2026 Kitces/academic MC work surfaced; §1's independence
problem and the block-bootstrap fix are unchanged and still the top engine item).
What *has* changed is the market, and the engine's hardcoded numbers are now wrong
in a measurable way. Four findings, measured on this repo's own scenarios.

### R1. The shipped CMA presets are a full round stale, and the direction reversed

`CMA_PRESETS` was written off the late-2025 / 2026 round, when every house was
*cutting* forward returns. The 2027 round went the other way:

| Asset | shipped preset | current published |
|---|---|---|
| JPM US large-cap | 6.5% (`jpm_2026`) | **7.5%** (2027 LTCMA, 19 Oct 2026; was 6.7%) |
| JPM bonds | 4.5% | **5.3%** global agg — highest in two decades; US int. Treasuries 4.6%, US IG credit 6.1% |
| JPM 60/40 | — | **7.0%** (was 6.4%) |
| Vanguard US equity | 4.5% (`vanguard_2026`) | **5–8%** over 3–5 yrs (2027 outlook, 1 Dec 2026) |
| BlackRock US equity | 5.0% (`blackrock_2026`) | **9.0%** (Aug-2026 CMA, data as of 30 Jun 2026) |
| BlackRock US agg | 4.1% | **4.9%** |

Measured — `Josh and Connie 2 defaults` (97% of balances preset-governed), 200 trials,
seed 7:

| Preset | eq/bd | success | median legacy |
|---|---|---|---|
| `vanguard_2026` (shipped) | 4.5 / 4.5 | 74.5% | $13.5M |
| `blackrock_2026` (shipped) | 5.0 / 4.1 | 76.5% | $14.9M |
| `jpm_2026` (shipped) | 6.5 / 4.5 | 86.5% | $31.9M |
| JPM **2027** | 7.5 / 5.0 | **91.5%** | $50.0M |
| BlackRock **Aug-2026** | 9.0 / 4.9 | **96.5%** | $77.5M |

So the staleness is worth ~17pp of headline success rate and ~5.8× of median legacy,
under a label carrying the asset manager's name. This is the same failure mode
CONSIDERATIONS.md already caught with the hardcoded CAPE: a trusted third-party number
baked into the source with nothing to make it go stale loudly. Minimum fix: put the
as-of date in the preset `label` (not just the description), and add a preset refresh
to the release checklist.

### R2. A preset can govern none of the portfolio, silently

Presets only override accounts with `use_global_return_rate=True`. On
`test_large_roth_heavy` all three investment accounts carry their own rates, so sweeping
the preset from 4.5% to 9.0% equity moved success **22.8% → 22.5%** — it repriced only
the bank account. The behaviour is documented in the docstring but invisible in the UI,
and a user who sees the headline not move concludes the engine ignores return
assumptions. Fix: compute the preset-governed share of balances and show it next to the
selector; warn when it is low.

### R3. Inflation risk has effectively been averaged out of the model — and it is now the live risk

Market state (early Dec 2026): CPI **+4.1% y/y** (Oct 2026), nominal 10y **~5.02%**,
10y TIPS real **~2.95%**, 10y breakeven **~2.11%**. Realized inflation is running
~2pp above what the market prices for the next decade, and the real risk-free rate is
at its highest since before the GFC.

The engine draws inflation **iid** `Normal(inflation_rate, 1.5%)` each year
(`INFLATION_VOL`), so independence shrinks the long-run uncertainty by `1/sqrt(T)`.
Measured at the 3% default over 30 years (200k paths):

| | iid (current) | AR(1) ρ=0.75, uncond. sd 3% |
|---|---|---|
| 30y average CPI p10–p90 | **2.65% – 3.35%** | 1.57% – 4.72% |
| sd of the 30y average | 0.27pp | 1.22pp |
| 30y price level p10–p90 | 2.19× – 2.68× | 1.58× – 3.95× |
| P(30y avg ≥ 4.1%, today's rate) | **0.001%** (1 in 100,000) | 20.8% |

US 30-year average CPI has historically ranged roughly 1.5%–5.6% depending on the
window, so the model's long-run inflation band is about a sixth of the historical one.
For a retiree whose spending, healthcare and SS COLA all ride on CPI — and whose plan
runs 30+ years — this is the dominant non-market risk, and it has been averaged away.
`INFLATION_VOL` is also a module constant with no UI exposure, unlike every other
risk knob.

Fix: AR(1) inflation with a `ρ` knob (one line of state), defaulting to ~0.7–0.75.
The stronger version adds inflation as a third Cholesky factor so it co-moves with
nominal returns — §4 of the original notes, still open, and 2022 is the case for it.

### R4. Tax brackets do not index with the trial's realized inflation

`bracket_factor = (1 + bracket_inflation_rate)**t` uses a fixed rate (2.5% default) in
**every** trial, while spending, SS COLA, healthcare and the spending floor all use
`inflation_sequence[t]`. In reality brackets, the standard deduction, IRMAA tiers and
the FPL behind the ACA cliff are all CPI-indexed, so they move with the same draw.

Measured (`simulate_retirement`, inflation pinned, brackets at the scenario rate vs
indexed with realized CPI):

| Scenario | realized CPI | lifetime tax, brackets fixed | brackets indexed | error |
|---|---|---|---|---|
| `test_median_couple` | 4.1% | $23,793 | $13,684 | **+74%** |
| `test_median_couple` | 5.0% | $27,691 | $14,598 | **+90%** |
| `test_trad_heavy_conversions` | 4.1% | $314,251 | $300,963 | +4.4% |
| `test_trad_heavy_conversions` | 5.0% | $315,984 | $300,982 | +5.0% |

Today this is largely masked by R3 — the engine cannot generate sustained 4%+ inflation
— which is exactly why the two must be fixed **together**. Adding inflation persistence
without tying `bracket_factor` to the realized path would manufacture phantom real
bracket creep in precisely the high-inflation trials that newly matter. The right target
is realized CPI minus a small deliberate haircut (chained CPI-U runs ~0.25pp under
CPI-U), not a fixed 2.5%.

### R5. Non-finding: the hardcoded 3pp equity risk premium barely matters

Recorded so it is not re-litigated. `EQUITY_RISK_PREMIUM = 0.030` looks stale — the
shipped presets imply 0–3pp and the 2027 round implies ~2.2–4.1pp — and at a 5% global
rate with 60% stocks it assigns bonds **3.2%** while a 10-year Treasury yields 5.0%.
But `_equity_bond_means` is **mean-preserving**: the blend still averages the user's
target. Measured over 400k draws at 5% / 60-40, moving the ERP from 0 to 6pp changes
the implied CAGR only **4.949% → 4.930%** (2bp), with sd ~10.33% throughout. It is a
documentation defect, not a calibration one. Sleeve means bite only on the preset path,
which sets them directly — i.e. R1.

### Benchmarks for the headline number (unchanged)

Morningstar's current base case is a **3.9%** starting SWR for a 30-year horizon at 90%
success with 30–50% equity (up from 3.7%), **5.7%** with flexible spending, and 3.5% if
the horizon stretches to 35 years. Bengen's 2025 revision is **4.7%** worst-case
historical. No 2027 edition of either as of 2026-12-06.

One further note for §10 (per-account allocation): Vanguard now puts its "AI complex"
at roughly **half the US equity market and ~70% of its risk**. A single equity factor
at 16% vol is a long-run average that does not reflect that concentration.

---

## 1. The independence assumption is the dominant modeling error

Independent annual draws are the convenient default (it's what both engines and the original spec do). But Kitces / Tharp's analysis is the clearest counter:

- Annual real-asset returns are reasonably close to normal — they pass Shapiro-Wilk. Daily / monthly returns are fat-tailed; annual returns largely aren't. So fat-tail fixes (Student-t, etc.) operate at the wrong timescale for an annual-step planner.
- Real markets exhibit **negative serial correlation** at multi-year horizons: bad stretches tend to be followed by recoveries, and valuation contracts and expands. Independent draws strip this out.
- The empirical consequence: independent-draw MC strings together long unbroken bear runs that have never happened, **overstating** left-tail failure. Tharp shows a 93.5% MC success rate corresponding to 100% survival across every rolling historical 30-year period at 4% — and 6.5% of MC trials failed *faster than any sequence in US history*.
- Lowering CMA inputs (e.g. to a 2% real return) compounds the error, pushing 50% of trials *worse than the Great Depression*. Using lowered CMAs and "shoot for 95%+" together is a known trap.

Practical implication for this app: the v2 engine already feels "honest" because the tails look severe, but the severity comes partly from a modeling artifact, not realism. Adding mean reversion / block-bootstrap is more valuable than adding Student-t.

## 2. Fat-tail fixes — overrated at annual horizon, still useful as an option

- Student-t (df 5–7) widens both tails by the same amount, so it doesn't preferentially capture downside; it just inflates variance. Not a substitute for mean reversion or serial correlation.
- **Bootstrap from historical annual returns** preserves whatever skew/kurtosis is in the historical record without parametrizing it. Cheap to implement; biases results to the specific sample used.
- **Block bootstrap** (3–10 year blocks) is the cleanest single fix because it captures fat tails, serial correlation, mean reversion, and stock–bond co-movement *simultaneously*. Pralana, Retirement Researcher, and a growing share of academic work use it. Block length is the only knob; longer blocks ≈ historical sequencing, shorter blocks ≈ parametric MC.
- **Regime-switching / Markov models** (high-vol vs. low-vol regimes) capture volatility clustering. Heavier to calibrate; more useful for sub-annual horizons.

## 3. Capital market assumptions are time-varying — current consensus is below the original spec

The numbers in `retirement_monte_carlo.md` (US Large 7.5% / 15.5%, US Bonds 4.5% / 5.5%) match the 2022-era consensus. As of the 2026 CMA round:

| Asset | Vanguard 2026 (10y nominal) | BlackRock late-2025 | Original spec |
|---|---|---|---|
| US equity | 3.5–5.5% | ~5.0% | 7.5% |
| US value | 5.8–7.8% | — | — |
| US growth | 2.3–4.3% | — | — |
| Non-US developed | 4.9–6.9% | 7.1% | 7.5% |
| US agg bonds | — | 4.1% | 4.5% |

JPM 2026 LTCMA follows the same direction (lower equity, higher bonds vs. 2022).

Two implications:
1. A hardcoded 5% global retirement return is now plausibly *too high* for US-large-tilted portfolios — but plausibly *too low* if the user is value-tilted. The CMA-vs-user-assumption decoupling matters more than it used to.
2. Forward CMAs are a calibration choice the user (or app) makes once a year. Burying them at 5% and 5.5/15.5% volatility hides that choice.

## 4. Inflation correlation matters more in the 2020s than it did in the 2010s

Independent inflation and returns understate sequence risk. Stocks tend to deliver worse real returns when inflation surprises upward; nominal bonds get crushed. This was a footnote in 1995-era SWR research; 2022 made it material. v2 already draws stochastic inflation, but the equity/bond Cholesky doesn't include inflation as a third factor, so the comovement isn't modeled.

## 5. Dynamic withdrawal rules dominate engine tweaks

Across every published comparison, switching from constant-real ("4% rule") to guardrails / floor-and-ceiling raises starting safe withdrawal more than any engine refinement. Morningstar's 2024 review: guardrails gave the highest starting SWR (5.2%); Kitces / Guyton showed 5.0–5.5% with comparable success rates. The cost is income variability; the benefit is that the model now reflects actual retiree behavior.

The Kitces critique: when interpreting success rate, "failure" usually means "spending got reduced," not "ran out of cash at 78." Reporting *only* a success number is misleading; advisors increasingly report:
- **Probability of adjustment** — how often spending changes
- **Magnitude of adjustment** — how big the cut
- **Floor probability** — how often the user hits the spending floor

These are richer outputs than a single % survival.

## 6. Reporting: percentile *bands* aren't percentile *paths*

The fan chart most planners draw — including this app's — takes the p10 / p25 / p50 / p75 / p90 of portfolio value *at each age*. That's a legitimate marginal distribution, but the band at age 85 doesn't correspond to a trajectory that ever happened in any single trial. The p10 path is not "the 10th-worst trial"; it's the 10th-percentile balance at each age, often crossing many trials.

Two ways to address:
1. Show the band *and* overlay 5–10 actual worst-case trajectories (terminal-balance-ranked).
2. Report "depletion age" distribution explicitly (already done) — that's a per-trial outcome.

## 7. Sample size and variance reduction

- 1,000 trials gives a standard error of ~1.6 percentage points on a 90% success rate. Fine for headline reporting, noisy for percentile bands.
- 10,000 trials reduces SE to ~0.5pp. Common professional default.
- Sobol / Halton sequences (quasi-MC) hit the same accuracy in ~10× fewer trials by avoiding pseudo-random clumping. Easy to implement: replace `rng.standard_normal` with `scipy.stats.qmc.Sobol(...).random_base2(...)` → normal via inverse-CDF.
- Antithetic variates (pair each draw with its negation) halve variance for free.

For this app, where each trial is expensive (full `simulate_retirement` with binary-search fixed-net), variance reduction is high-leverage.

## 8. Sequence-of-returns stress test as a deterministic supplement

Pure MC under-weights the *specific* failure mode that matters: bad returns in years 1–10 of retirement. A deterministic "early-bear" overlay (e.g. −20%, −10%, then average) communicates this risk in a way the success-rate number doesn't. Several commercial tools run this in parallel with MC.

## 9. CAPE-adjusted near-term returns

A near-consensus refinement (Research Affiliates, GMO, Vanguard): start equity returns lower than the long-run CMA based on current CAPE, then revert over 10 years. The original spec describes this; the app removed it (correctly) when the hardcoded CAPE went stale. The right fix is to expose CAPE as an annually updated user input, not to bake it in.

## 10. Per-account allocation realism

Both engines currently treat *all* investment accounts as having the same stock/bond mix. Real portfolios are often quite different: Roth accounts skewed to equity (longest horizon), bond funds concentrated in traditional / taxable, REIT carving its own factor exposure. With shared equity/bond factors, the *correlation structure* is right, but the per-account *exposure* isn't. This silently underestimates the location-allocation benefit some users plan around.

---

## Sources

### 2026-12 refresh round

- [J.P. Morgan 2027 Long-Term Capital Market Assumptions — press release (19 Oct 2026)](https://am.jpmorgan.com/us/en/asset-management/adv/about-us/media/press-releases/jp-morgan-releases-2027-long-term-capital-market-assumptions/)
- [J.P. Morgan 2027 LTCMA full report (PDF)](https://am.jpmorgan.com/content/dam/jpm-am-aem/global/en/insights/portfolio-insights/ltcma/noindex/ltcma-2027-report.pdf)
- [Vanguard 2027 outlook — "The AI boom's critical next phase"](https://corporate.vanguard.com/content/corporatesite/us/en/corp/vemo/ai-booms-critical-next-phase.html)
- [Vanguard economists see 5–8% US equity returns over 3–5 years (4 Dec 2026)](https://www.fool.com/investing/2026/12/04/vanguard-economists-see-modest-returns-only-5-8-for-u-s-stocks-in-3-5-years/)
- [BlackRock capital market assumptions (updated quarterly)](https://www.blackrock.com/institutions/en-us/insights/thought-leadership/capital-market-assumptions)
- [Portfolio Lab — BlackRock CMA tracker (Aug-2026 round: US equity 9.0%, US agg 4.9%)](https://www.portfoliolab.app/capital-market-assumptions/blackrock)
- [Portfolio Lab — 2026 CMA consensus across 18 firms](https://www.portfoliolab.app/blog/capital-market-assumptions-consensus)
- [10-year TIPS real yield ~2.95% (3 Dec 2026)](https://247wallst.com/investing/2026/12/06/10-year-tips-now-yield-2-95-above-inflation-raising-the-bar-for-dividend-growth-stocks/)
- [US 10y Treasury yield composition / breakeven inflation](https://en.macromicro.me/collections/51/us-treasury-bond/86836/us-10y-treasury-yield-composition)
- [Shiller CAPE ~37.8 (1 Dec 2026)](https://www.gurufocus.com/economic_indicators/56/sp-500-shiller-cape-ratio)
- [Morningstar — The State of Retirement Income (3.9% base case)](https://www.morningstar.com/business/insights/research/the-state-of-retirement-income)
- [Morningstar safe withdrawal rate for 2026 is 3.9%](https://www.fa-mag.com/news/morningstar-safe-retirement-withdrawal-rate-for-2026-is-3-9-85940.html)
- [Fidelity / Morningstar / Bengen split on withdrawal rates](https://www.thestreet.com/retirement/fidelity-morningstar-bengen-safe-withdrawal-rate-2026)

### 2026-09 round

- [Kitces — Fat Tails In Monte Carlo Analysis vs Safe Withdrawal Rates](https://www.kitces.com/blog/monte-carlo-analysis-risk-fat-tails-vs-safe-withdrawal-rates-rolling-historical-returns/)
- [Kitces — A 50% Probability Of Success Can Work (success-rate reframing)](https://www.kitces.com/blog/monte-carlo-retirement-projection-probability-success-adjustment-minimum-odds/)
- [Kitces — Reframing Retirement Risk As Over/Under-Spending](https://www.kitces.com/blog/retirement-income-risk-monte-carlo-probability-sucess-over-under-spend/)
- [Kitces — Renaming the Outcomes of an MC Projection](https://www.kitces.com/blog/renaming-the-outcomes-of-a-monte-carlo-retirement-projection/)
- [Kitces — Assessing MC Model Predictiveness (Brier scores)](https://www.kitces.com/blog/monte-carlo-models-simulation-forecast-error-brier-score-retirement-planning/)
- [Kitces — Why Guyton-Klinger Guardrails Are Too Risky (risk-based variant)](https://www.kitces.com/blog/guyton-klinger-guardrails-retirement-income-rules-risk-based/)
- [Pralana wish list — block bootstrap discussion](https://pralanaretirementcalculator.com/community/pralana-wish-list-forum/bootstrap-monte-carlo/)
- [Retirement Researcher — Advantages of MC vs historical](https://retirementresearcher.com/advantages-monte-carlo-simulations/)
- [McLean Asset Management — Monte Carlo vs Historical Simulations](https://www.mcleanam.com/monte-carlo-simulations-vs-historical-simulations/)
- [Vanguard Capital Markets Model forecasts (2026)](https://corporate.vanguard.com/content/corporatesite/us/en/corp/vemo/vemo-return-forecasts.html)
- [BlackRock Capital Market Assumptions](https://www.blackrock.com/institutions/en-global/institutional-insights/thought-leadership/capital-market-assumptions)
- [JPMorgan 2026 Long-Term Capital Market Assumptions](https://am.jpmorgan.com/content/dam/jpm-am-aem/americas/us/en/institutional/insights/portfolio-insights/ltcma-full-report.pdf)
- [Morningstar — Experts Forecast Stock and Bond Returns: 2026 Edition](https://www.morningstar.com/markets/experts-forecast-stock-bond-returns-2026-edition)
- [Quant Decoded — When Monte Carlo Fails](https://quantdecoded.com/en/when-monte-carlo-fails-retirement-planning-pitfalls)
- [Retirement Lab — How It Works (fat-tail / historical stress)](https://retirement-lab.com/how-it-works/)
- [Retirement Lab — Guyton-Klinger Glossary](https://retirement-lab.com/learn/glossary/guyton-klinger-rules/)
- [Income Laboratory — Retirement Income Guardrails](https://incomelaboratory.com/retirement-income-guardrails-complete-guide/)
- [Wealthvieu — Guardrails spending](https://wealthvieu.com/guardrails-spending/)
- [Portfolio Optimizer — Bootstrap Simulation for Financial Planning](https://portfoliooptimizer.io/blog/bootstrap-simulation-with-portfolio-optimizer-usage-for-financial-planning/)
- [Wikipedia — Quasi-Monte Carlo](https://en.wikipedia.org/wiki/Quasi-Monte_Carlo_method)
