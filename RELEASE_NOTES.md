# Release Notes — v2.3.0 (December 7, 2026)

This release is about **getting the numbers right**. It bundles three rounds of work: a
nine-item tax-correctness audit, a new optimizer goal ("maximum accumulation of wealth
given spending needs"), and a fix to how the accumulation phase handles dividends and
interest.

**Your projections will change when you upgrade, and not always in your favour.** Lifetime
tax rises in every scenario we tested, because several taxes that were being under-charged
are now charged correctly — including the one that matters most to anyone considering a
Roth conversion. See *What your numbers will do* below before comparing against an older
screenshot.

## Highlights

### A new optimizer goal: maximum wealth, with spending as a requirement
The optimizer previously had one objective: lifetime spending plus a *fraction* of final
wealth, with the fraction defaulting to 0.20 — which encodes "a dollar left to your heirs
is worth 20 cents of a dollar you spend." If your spending target is a **requirement** and
your goal is accumulation, that is backwards in both directions: it would trade away
spending you said you needed, and it reported wealth gains at a fifth of their size.

There is now a radio at the top of the Optimizer tab:

- **Maximum wealth, spending needs met** (new default) — ranks plans on terminal
  tax-adjusted wealth, with any unmet spending priced steeply enough that no plan can buy a
  bigger estate by starving you. The score is a directly readable dollar figure.
- **Balanced — trade spending against legacy** — the previous behaviour, still available.

### The spending need is now calculated and shown next to the strategy
A new **Spending Needs vs. Funding** table accompanies every optimizer run: your need in
the first and last year and over the whole plan, in both today's dollars and nominal
dollars, how much of it the recommended plan actually funds, the first year it would fall
short and by how much, and the wealth accumulated on top. An expandable breakdown shows
where every dollar of funding came from — Social Security, rent, dividends, RMDs, and each
account type — and reconciles to the cent.

### The Social Security "tax torpedo" is now modeled
How much of your Social Security is taxable depends on your whole year's income, including
capital gains. The app was leaving capital gains out of that test *and* applying it before
Roth conversions and withdrawals were decided — so neither could ever push your benefit
into the taxable tiers. That is the single largest hidden cost of a gap-year Roth
conversion, which means the optimizer was systematically underpricing the strategy it was
recommending. A $150k conversion against a $60k benefit was understating federal tax by
roughly $11,200 that year.

### IRMAA now uses the real two-year lookback
Medicare sets your Part B/D surcharge from the income you reported **two years earlier**.
The app was applying it to the current year, which meant a conversion in the pre-Medicare
gap years (63–64) carried *no* IRMAA cost at all in the model — even though in reality it
sets your age-65/66 premiums. That is exactly the window every conversion strategy
exploits.

### The age-65+ standard deduction exists now
Neither the permanent additional standard deduction for being 65+ nor the temporary
"senior bonus" ($6,000 per person 65+, 2025–2028, phased out at higher incomes) was modeled
anywhere — a sizeable omission in a tool built for retirees. It overstated federal tax in
**every** post-65 year. For a married couple both 65+ in 2026, the standard deduction goes
from $32,200 to $47,500.

### Accumulation now reinvests your dividends and interest
The return rate you enter is **capital appreciation only** — your per-account dividend and
interest yields are added on top of it (the Accounts tab shows the sum as *Total Return*).
The retirement phase always honoured that. The accumulation phase did not: it calculated
your investment income, charged tax on it, and then never credited the money to the
account. You paid tax on income you never received, and the account grew at the bare price
rate.

A taxable account set to 6.5% with the app's default 1.5% / 0.5% yields was growing at
6.50% instead of the advertised 8.50%, every year. Over a 30-year accumulation that
understated the balance by about 66%. Dividends are now reinvested and raise your cost
basis, which also stops the app charging capital-gains tax in retirement on money already
taxed as dividends on the way in.

**Check your Retirement Return Rate after upgrading.** Because the yields now genuinely
compound, the rate needs to be entered *net* of yield. The 6.5% default is itself derived
from a total return, so leaving it there alongside the default brokerage yields models an
8.5% total return on that sleeve. The caption now spells out the arithmetic.

## Other fixes

- **Net Investment Income Tax thresholds are no longer inflation-indexed.** The $200k/$250k
  thresholds are fixed in statute with no indexing. The app was growing them, reaching
  $524,392 for a couple by year 30 instead of staying at $250,000 — which quietly flattered
  every long-horizon plan and made conversions look cheaper than they are.
- **0%-bracket capital-gain harvesting now asks whether it is worth it.** Realizing a gain
  at 0% federal is not free: in a state that taxes gains it costs state tax immediately,
  while the federal benefit only arrives on shares you actually sell during your life —
  anything still held at death gets a stepped-up basis and is never taxed. A California
  resident was paying ~9.3% for a benefit that might never materialise. A new
  **gain-harvest mode** weighs the two (default), or always/never harvests.
- **Surplus income is no longer parked in the wrong account — or destroyed.** Excess income
  was deposited into whichever eligible account appeared *first* in your scenario file, so
  listing a bank ahead of a brokerage could swing final legacy by 36% on an otherwise
  identical plan. A plan with neither account type lost the money outright. Surplus now
  goes to the highest-returning taxable account, and a plan with nowhere to put it warns you.
- **Rent is no longer reinvested into the property that produced it.** It now lands in a
  brokerage or bank account, where it grows at that account's rate rather than the
  property's appreciation rate.
- **The optimizer stopped counting taxes three times.** Its objective subtracted 30% of
  lifetime taxes on top of the two ways taxes were already reflected, which quietly turned
  it into a *tax minimiser* rather than a wealth maximiser — and on one test scenario it
  recommended a conversion that left $54,675 *less* after-tax legacy. The depletion penalty
  is also now scaled to your plan's size rather than a flat $1M, which was catastrophic for
  a $500k plan and a rounding error for a $30M one.
- **Monte Carlo and the Retirement tab now read your return rate the same way.** The
  deterministic engine treated it as a compound (CAGR) rate while both Monte Carlo engines
  treated it as an arithmetic average, leaving the median Monte Carlo path about 17% below
  the deterministic line drawn on the same chart over 30 years — before any
  sequence-of-returns effect. A new **return-rate convention** setting defaults to compound.
- **Optimizer v2's conversion headroom** counted gross Social Security against IRMAA
  (only the taxable portion counts) and compared inflated income against un-indexed cliff
  ceilings. Both made it needlessly timid about conversions.

## What your numbers will do

Measured on the scenarios shipped in this repo, running the identical plan through v2.0.1
and v2.3.0:

| Scenario | Portfolio at retirement | Tax-adjusted legacy | Lifetime tax |
|---|---|---|---|
| `Demo` | +6.1% | — (depletes either way, but **3 years later**: 81 → 84) | +51.9% |
| `test_swr_mode` | +2.8% | +1.7% | +3.3% |
| `test_trad_heavy_conversions` | +0.4% | **−4.8%** | +8.6% |

The last row is the important one: that plan ends up poorer *despite* a larger starting
balance, because it is conversion-heavy and conversions now correctly trigger the Social
Security torpedo and IRMAA. If a strategy looked good to you before, it is worth re-running
the optimizer — the ranking between strategies has genuinely moved, not just the headline
numbers.

## Upgrading

No data migration is required; saved scenarios load unchanged. All new modelling options
are opt-in and default to off or to the previous behaviour, with two exceptions that are
corrections rather than choices: investment income is now reinvested during accumulation,
and the tax fixes above apply unconditionally.

Two settings worth revisiting:

1. **Retirement Return Rate** — enter it net of your dividend yields (see above).
2. **Optimizer objective** — the tab now defaults to *Maximum wealth, spending needs met*.
   If you were relying on the old trade-off behaviour, switch it back to *Balanced*.

## Under the hood

- 528 tests passing (up from 291 test functions to 415), `ruff` clean.
- Each fix was mutation-tested: deliberately re-introducing the bug had to turn a test red.
  32 mutants, all caught. Worth noting that the pre-existing suite was **fully green**
  against the accumulation bug — nothing had ever asserted what that phase compounds at.
- The Monte Carlo capital-market-assumption presets (Vanguard, BlackRock, JPMorgan) are
  published *total*-return figures being used in a field that means capital appreciation
  only, so a taxable account under a preset earns the preset's return plus its own yield.
  The preset selector defaults to "User-defined", so this does not affect the default path.
  Documented, not yet fixed.

## Known limitations

See [CONSIDERATIONS.md](CONSIDERATIONS.md) for the full living list. Notable items unchanged
in this release: no long-term-care or catastrophic healthcare modelling, no QCDs or QLACs,
no depreciation recapture on rental sales, a single blended cost basis (no lot-level
tracking), no one-time income events, and survivor transitions that only model the older
partner dying first. The new wealth objective treats your entire spending target as equally
required — it has no separate hard floor and discretionary tier, so it will defend travel
spending as fiercely as rent.
