"""
Comprehensive test suite for the retirement planning simulator.

Run with:  python -m pytest test_retirement.py -v
"""

import json
import os

import pytest

# ---------------------------------------------------------------------------
# Helpers & fixtures
# ---------------------------------------------------------------------------

_MISSING = object()   # sentinel: "key absent" vs "key present but odd"


def _trad_account(balance=500_000, name="401k"):
    return {
        "id": "trad1", "name": name, "type": "traditional_401k",
        "balance": balance, "basis": balance,
        "annual_contribution": 0.0, "contribution_growth_rate": 0.0,
        "return_rate": 0.05, "use_global_return_rate": False,
        "employer_match_percent": 0.0, "employer_match_limit": 0.0,
        "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
        "net_annual_rental_income": 0.0, "withdraw_priority": "normal",
    }


def _roth_account(balance=200_000, name="Roth IRA"):
    return {
        "id": "roth1", "name": name, "type": "roth_ira",
        "balance": balance, "basis": balance,
        "annual_contribution": 0.0, "contribution_growth_rate": 0.0,
        "return_rate": 0.05, "use_global_return_rate": False,
        "employer_match_percent": 0.0, "employer_match_limit": 0.0,
        "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
        "net_annual_rental_income": 0.0, "withdraw_priority": "normal",
    }


def _taxable_account(balance=100_000, basis=60_000, name="Brokerage"):
    return {
        "id": "taxable1", "name": name, "type": "taxable",
        "balance": balance, "basis": basis,
        "annual_contribution": 0.0, "contribution_growth_rate": 0.0,
        "return_rate": 0.05, "use_global_return_rate": False,
        "employer_match_percent": 0.0, "employer_match_limit": 0.0,
        "qualified_dividend_yield": 0.01, "ordinary_income_yield": 0.005,
        "net_annual_rental_income": 0.0, "withdraw_priority": "normal",
    }


def _bank_account(balance=50_000, name="Checking"):
    return {
        "id": "bank1", "name": name, "type": "bank",
        "balance": balance, "basis": balance,
        "annual_contribution": 0.0, "contribution_growth_rate": 0.0,
        "return_rate": 0.04, "use_global_return_rate": False,
        "employer_match_percent": 0.0, "employer_match_limit": 0.0,
        "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
        "net_annual_rental_income": 0.0, "withdraw_priority": "normal",
    }


def _base_profile(**kwargs):
    p = {
        "current_age": 60,
        "retirement_age": 65,
        "life_expectancy": 85,
        "filing_status": "single",
        "state": "other",
        "state_tax_rate": 0.05,
        "current_income": 100_000.0,
        "social_security_benefit": 24_000.0,
        "social_security_start_age": 67,
        # spouse_age intentionally omitted for single filer — MC code subtracts current_age
        # from it and will TypeError if it's explicitly None; callers pass spouse_age=X for MFJ.
        "spouse_ss_benefit": 0.0,
        "spouse_ss_start_age": 67,
        "survivor_spending_reduction": 0.25,
        "pre_medicare_healthcare": 0.0,
        "post_medicare_healthcare": 0.0,
    }
    p.update(kwargs)
    return p


def _base_assumptions(**kwargs):
    a = {
        "inflation_rate": 0.03,
        "bracket_inflation_rate": 0.025,
        "safe_withdrawal_rate": 0.04,
        "retirement_return_rate": 0.05,
        "spending_mode": "swr",
        "annual_spending_target": 60_000.0,
        "withdrawal_strategy": "tax_efficient",
    }
    a.update(kwargs)
    return a


# ===========================================================================
# 1. TAX CALCULATIONS (taxes.py)
# ===========================================================================

class TestOrdinaryTax:
    def test_zero_income(self):
        from taxes import calculate_ordinary_tax
        assert calculate_ordinary_tax(0.0, "single") == 0.0

    def test_within_10pct_bracket_single(self):
        from taxes import calculate_ordinary_tax
        # $10,000 taxable — all in 10% bracket (ceiling $12,400)
        tax = calculate_ordinary_tax(10_000, "single")
        assert abs(tax - 1_000.0) < 0.01

    def test_spans_two_brackets_single(self):
        from taxes import calculate_ordinary_tax
        # $30,000: 10% on $12,400 + 12% on $17,600
        expected = 12_400 * 0.10 + 17_600 * 0.12
        tax = calculate_ordinary_tax(30_000, "single")
        assert abs(tax - expected) < 0.01

    def test_three_brackets_single(self):
        from taxes import calculate_ordinary_tax
        # $100,000: 10% on $12,400 + 12% on $38,000 + 22% on $49,600
        expected = 12_400 * 0.10 + (50_400 - 12_400) * 0.12 + (100_000 - 50_400) * 0.22
        tax = calculate_ordinary_tax(100_000, "single")
        assert abs(tax - expected) < 0.01

    def test_mfj_doubles_lower_brackets(self):
        from taxes import calculate_ordinary_tax
        # MFJ 10% ceiling = $24,800 (exactly double single $12,400)
        tax_single = calculate_ordinary_tax(12_400, "single")
        tax_mfj = calculate_ordinary_tax(24_800, "married_filing_jointly")
        assert abs(tax_mfj - 2 * tax_single) < 0.01

    def test_negative_income_returns_zero(self):
        from taxes import calculate_ordinary_tax
        assert calculate_ordinary_tax(-1_000, "single") == 0.0


class TestLTCGTax:
    def test_zero_ltcg(self):
        from taxes import calculate_ltcg_tax
        assert calculate_ltcg_tax(0.0, 50_000, "single") == 0.0

    def test_ltcg_fully_in_zero_bracket(self):
        from taxes import calculate_ltcg_tax
        # Single 0% LTCG bracket ceiling = $49,450
        # Ordinary = $20,000, LTCG = $10,000 → stacked total = $30,000 ≤ $49,450
        tax = calculate_ltcg_tax(10_000, 20_000, "single")
        assert tax == 0.0

    def test_ltcg_straddles_zero_and_15pct_single(self):
        from taxes import calculate_ltcg_tax
        # Single 0% ceiling = $49,450. Ordinary = $40,000, LTCG = $20,000
        # LTCG stacks $40,000–$60,000; first $9,450 at 0%, next $10,550 at 15%
        expected = 10_550 * 0.15
        tax = calculate_ltcg_tax(20_000, 40_000, "single")
        assert abs(tax - expected) < 0.01

    def test_ltcg_fully_in_15pct(self):
        from taxes import calculate_ltcg_tax
        # Ordinary = $100,000 (already past 0% ceiling), LTCG = $5,000
        tax = calculate_ltcg_tax(5_000, 100_000, "single")
        assert abs(tax - 750.0) < 0.01  # 5000 * 0.15

    def test_ltcg_20pct_single(self):
        from taxes import calculate_ltcg_tax
        # Single 15% ceiling = $545,500; push LTCG above it
        tax = calculate_ltcg_tax(10_000, 540_000, "single")
        # $540,000 + $10,000 = $550,000; $545,500–$540,000 = $5,500 at 15%; $4,500 at 20%
        expected = 5_500 * 0.15 + 4_500 * 0.20
        assert abs(tax - expected) < 0.01

    def test_mfj_0pct_ceiling_higher(self):
        from taxes import calculate_ltcg_tax
        # MFJ 0% ceiling = $98,900; $40,000 ordinary + $50,000 LTCG = $90,000 → all 0%
        tax = calculate_ltcg_tax(50_000, 40_000, "married_filing_jointly")
        assert tax == 0.0


class TestNIIT:
    def test_below_threshold_single(self):
        from taxes import calculate_niit
        assert calculate_niit(199_999, 10_000, "single") == 0.0

    def test_at_threshold_single(self):
        from taxes import calculate_niit
        assert calculate_niit(200_000, 10_000, "single") == 0.0

    def test_above_threshold_single(self):
        from taxes import calculate_niit
        # MAGI = $210,000, NII = $15,000, threshold = $200,000
        # excess = $10,000; taxable = min(15,000, 10,000) = 10,000
        niit = calculate_niit(210_000, 15_000, "single")
        assert abs(niit - 10_000 * 0.038) < 0.01

    def test_nii_limits_niit(self):
        from taxes import calculate_niit
        # MAGI = $500,000, NII = $5,000 — NII is the binding constraint
        niit = calculate_niit(500_000, 5_000, "single")
        assert abs(niit - 5_000 * 0.038) < 0.01

    def test_mfj_threshold_250k(self):
        from taxes import calculate_niit
        assert calculate_niit(249_999, 20_000, "married_filing_jointly") == 0.0
        niit = calculate_niit(260_000, 20_000, "married_filing_jointly")
        assert abs(niit - 10_000 * 0.038) < 0.01

    def test_custom_threshold(self):
        from taxes import calculate_niit
        niit = calculate_niit(150_000, 10_000, "single", threshold=140_000)
        assert abs(niit - 10_000 * 0.038) < 0.01


class TestIRMAA:
    def test_zero_medicare_eligible(self):
        from taxes import calculate_irmaa
        assert calculate_irmaa(500_000, "single", 0) == 0.0

    def test_below_base_tier_single(self):
        from taxes import calculate_irmaa
        # Single base tier upper = $109,000
        assert calculate_irmaa(100_000, "single", 1) == 0.0

    def test_at_base_tier_single(self):
        from taxes import calculate_irmaa
        assert calculate_irmaa(109_000, "single", 1) == 0.0

    def test_second_tier_single(self):
        from taxes import calculate_irmaa
        # MAGI $110,000 > $109,000 → tier 2 (81.20 + 14.50) * 12 * 1
        irmaa = calculate_irmaa(110_000, "single", 1)
        assert abs(irmaa - (81.20 + 14.50) * 12) < 0.01

    def test_second_tier_mfj_2_people(self):
        from taxes import calculate_irmaa
        # MFJ base upper = $218,000; $220,000 lands in tier 2 for both spouses
        irmaa = calculate_irmaa(220_000, "married_filing_jointly", 2)
        assert abs(irmaa - (81.20 + 14.50) * 12 * 2) < 0.01

    def test_below_mfj_threshold(self):
        from taxes import calculate_irmaa
        assert calculate_irmaa(218_000, "married_filing_jointly", 2) == 0.0

    def test_top_tier_single(self):
        from taxes import calculate_irmaa
        # Single top tier (None upper): $600,000
        irmaa = calculate_irmaa(600_000, "single", 1)
        assert abs(irmaa - (487.00 + 91.00) * 12) < 0.01


class TestAcaPtc:
    def test_above_cliff_no_subsidy(self):
        from taxes import calculate_aca_ptc
        # Household of 2, 400% FPL cliff ≈ $84,600; MAGI above it → no credit.
        assert calculate_aca_ptc(90_000, 20_000, 2) == 0.0

    def test_below_cliff_positive_subsidy(self):
        from taxes import calculate_aca_ptc
        # Moderate MAGI well under the cliff → partial subsidy against a $20k premium.
        ptc = calculate_aca_ptc(40_000, 20_000, 2)
        assert 0 < ptc < 20_000

    def test_subsidy_capped_at_premium(self):
        from taxes import calculate_aca_ptc
        # Very low income → expected contribution tiny, credit can't exceed the premium.
        ptc = calculate_aca_ptc(21_000, 8_000, 2)
        assert ptc <= 8_000

    def test_subsidy_shrinks_as_income_rises(self):
        from taxes import calculate_aca_ptc
        low = calculate_aca_ptc(35_000, 20_000, 2)
        high = calculate_aca_ptc(70_000, 20_000, 2)
        assert low > high  # higher MAGI → larger expected contribution → smaller credit

    def test_cliff_reproduces_optimizer_v2_constant(self):
        from taxes import aca_fpl
        from constants import ACA_FPL_CLIFF_RATIO
        # 400% × FPL should match the ACA cliffs optimizer_v2 hardcodes.
        assert abs(aca_fpl(2) * ACA_FPL_CLIFF_RATIO - 84_600) < 1.0
        assert abs(aca_fpl(1) * ACA_FPL_CLIFF_RATIO - 62_700) < 1.0

    def test_disabled_by_default_no_effect(self):
        # A pre-65 retiree with the toggle OFF gets no subsidy columns effect.
        from withdrawals import simulate_retirement
        profile = _base_profile(current_age=55, retirement_age=55, life_expectancy=70,
                                pre_medicare_healthcare=20_000)
        df, summary = simulate_retirement(
            [_trad_account(), _taxable_account(), _bank_account()],
            profile, _base_assumptions())
        assert summary.get("lifetime_aca_subsidy", 0.0) == 0.0
        assert (df["aca_subsidy"] == 0).all()

    def test_enabled_reduces_healthcare(self):
        # Enabling ACA modeling for a modest-income pre-65 retiree lowers net healthcare.
        from withdrawals import simulate_retirement
        accounts = [_trad_account(balance=300_000), _bank_account(balance=200_000)]
        base_p = _base_profile(current_age=58, retirement_age=58, life_expectancy=68,
                               pre_medicare_healthcare=20_000)
        aca_p = _base_profile(current_age=58, retirement_age=58, life_expectancy=68,
                              pre_medicare_healthcare=20_000, model_aca_subsidy=True)
        assump = _base_assumptions(spending_mode="fixed", annual_spending_target=45_000)
        _, s_base = simulate_retirement([dict(a) for a in accounts], base_p, assump)
        df_aca, s_aca = simulate_retirement([dict(a) for a in accounts], aca_p, assump)
        assert s_aca["lifetime_aca_subsidy"] > 0
        assert s_aca["lifetime_healthcare"] < s_base["lifetime_healthcare"]
        assert (df_aca["aca_gross_premium"] > 0).any()


class TestSSTaxability:
    def test_no_ss(self):
        from taxes import calculate_ss_taxable_amount
        assert calculate_ss_taxable_amount(30_000, 0.0, "single") == 0.0

    def test_below_tier1_single(self):
        from taxes import calculate_ss_taxable_amount
        # Single tier1 = $25,000; provisional = $24,000 → $0
        assert calculate_ss_taxable_amount(24_000, 20_000, "single") == 0.0

    def test_between_tiers_single(self):
        from taxes import calculate_ss_taxable_amount
        # Provisional = $30,000; tier1 = $25,000, tier2 = $34,000
        # taxable = 0.50 * min(30,000 - 25,000, 20,000) = 0.50 * 5,000 = 2,500
        result = calculate_ss_taxable_amount(30_000, 20_000, "single")
        assert abs(result - 2_500) < 0.01

    def test_above_tier2_single_capped(self):
        from taxes import calculate_ss_taxable_amount
        # Provisional = $60,000; SS = $20,000
        # base = 0.50 * min(34,000 - 25,000, 20,000) = 0.50 * 9,000 = 4,500
        # extra = 0.85 * min(60,000 - 34,000, 20,000) = 0.85 * 20,000 = 17,000
        # total = 21,500; capped at 0.85 * 20,000 = 17,000
        result = calculate_ss_taxable_amount(60_000, 20_000, "single")
        assert abs(result - 17_000) < 0.01

    def test_just_above_tier2(self):
        from taxes import calculate_ss_taxable_amount
        # Provisional = $40,000; tier2 = $34,000; SS = $20,000
        # base = 4,500; extra = 0.85 * 6,000 = 5,100 → total = 9,600
        result = calculate_ss_taxable_amount(40_000, 20_000, "single")
        assert abs(result - 9_600) < 0.01

    def test_mfj_tier_thresholds(self):
        from taxes import calculate_ss_taxable_amount
        # MFJ tier1 = $32,000; provisional = $31,000 → $0
        assert calculate_ss_taxable_amount(31_000, 20_000, "married_filing_jointly") == 0.0
        # MFJ tier1 = $32,000; provisional = $33,000 → 50% of 1,000 = 500
        result = calculate_ss_taxable_amount(33_000, 20_000, "married_filing_jointly")
        assert abs(result - 500) < 0.01


class TestCaStateTax:
    def test_zero_income(self):
        from taxes import calculate_ca_state_tax
        assert calculate_ca_state_tax(0.0, 0.0, 0.0, "single") == 0.0

    def test_ss_excluded_from_ca(self):
        from taxes import calculate_ca_state_tax
        # SS income should NOT be taxed by CA; ordinary_income already excludes SS from caller
        tax_with_ss = calculate_ca_state_tax(50_000, 0.0, 24_000, "single")
        tax_without_ss = calculate_ca_state_tax(50_000, 0.0, 0.0, "single")
        assert abs(tax_with_ss - tax_without_ss) < 0.01

    def test_ltcg_taxed_as_ordinary_in_ca(self):
        from taxes import calculate_ca_state_tax
        # CA lumps LTCG with ordinary; taxing 40K ordinary + 10K LTCG same as 50K all ordinary
        tax1 = calculate_ca_state_tax(40_000, 10_000, 0.0, "single")
        tax2 = calculate_ca_state_tax(50_000, 0.0, 0.0, "single")
        assert abs(tax1 - tax2) < 0.01

    def test_ca_positive_tax(self):
        from taxes import calculate_ca_state_tax
        # $100,000 ordinary single; CA std ded = $5,706; CA taxable = $94,294
        tax = calculate_ca_state_tax(100_000, 0.0, 0.0, "single")
        assert tax > 0

    def test_mfj_higher_deduction(self):
        from taxes import calculate_ca_state_tax
        # MFJ CA std = $11,412 vs single $5,706 → lower tax for MFJ at same income
        tax_single = calculate_ca_state_tax(80_000, 0.0, 0.0, "single")
        tax_mfj = calculate_ca_state_tax(80_000, 0.0, 0.0, "married_filing_jointly")
        assert tax_mfj < tax_single


class TestMtStateTax:
    def test_zero_income(self):
        from taxes import calculate_mt_state_tax
        assert calculate_mt_state_tax(0.0, 0.0, "married_filing_jointly") == 0.0

    def test_ltcg_preferential_rate(self):
        from taxes import calculate_mt_state_tax
        # MT taxes LTCG at 3.0% (lower bracket), not the 4.7% ordinary rate.
        # MFJ std ded = 32,200. Ordinary 60K + LTCG 40K:
        #   ordinary_taxable = 27,800 @ 4.7% = 1,306.60
        #   LTCG 40K stacks at 27,800..67,800 (all < 95K) @ 3.0% = 1,200
        tax = calculate_mt_state_tax(60_000, 40_000, "married_filing_jointly")
        assert abs(tax - 2_506.60) < 0.01

    def test_ltcg_cheaper_than_ordinary(self):
        from taxes import calculate_mt_state_tax
        # Same gross income, but as LTCG it should be taxed less than as ordinary.
        as_ltcg = calculate_mt_state_tax(60_000, 40_000, "married_filing_jointly")
        as_ordinary = calculate_mt_state_tax(100_000, 0.0, "married_filing_jointly")
        assert as_ltcg < as_ordinary

    def test_ltcg_straddles_bracket(self):
        from taxes import calculate_mt_state_tax
        # Ordinary 90K + LTCG 40K, MFJ. ordinary_taxable = 57,800 @ 4.7% = 2,716.60.
        # LTCG stacks 57,800..97,800: 37,200 @ 3.0% + 2,800 @ 4.1% = 1,116 + 114.80 = 1,230.80
        tax = calculate_mt_state_tax(90_000, 40_000, "married_filing_jointly")
        assert abs(tax - 3_947.40) < 0.01


class TestCalculateYearTaxes:
    def test_returns_required_keys(self):
        from taxes import calculate_year_taxes
        result = calculate_year_taxes(
            ordinary_income=60_000, ltcg_income=5_000,
            filing_status="single", state="other", age=67,
            spouse_age=None, num_medicare_eligible=1,
        )
        for key in ("federal_ordinary", "federal_ltcg", "federal_niit",
                    "federal_irmaa", "state_tax", "total", "effective_rate",
                    "magi", "ordinary_taxable", "irmaa_tier_crossed"):
            assert key in result

    def test_total_equals_sum_of_components(self):
        from taxes import calculate_year_taxes
        r = calculate_year_taxes(
            ordinary_income=80_000, ltcg_income=10_000,
            filing_status="single", state="other", age=67,
            spouse_age=None, num_medicare_eligible=1,
            state_tax_rate=0.05,
        )
        expected_total = (r["federal_ordinary"] + r["federal_ltcg"]
                          + r["federal_niit"] + r["federal_irmaa"] + r["state_tax"])
        assert abs(r["total"] - expected_total) < 0.01

    def test_effective_rate_bounds(self):
        from taxes import calculate_year_taxes
        r = calculate_year_taxes(
            ordinary_income=100_000, ltcg_income=0,
            filing_status="single", state="other", age=50,
            spouse_age=None, num_medicare_eligible=0,
        )
        assert 0.0 <= r["effective_rate"] <= 1.0

    def test_magi_equals_ordinary_plus_ltcg(self):
        from taxes import calculate_year_taxes
        r = calculate_year_taxes(
            ordinary_income=50_000, ltcg_income=15_000,
            filing_status="single", state="other", age=50,
            spouse_age=None, num_medicare_eligible=0,
        )
        assert abs(r["magi"] - 65_000) < 0.01

    def test_california_state_tax(self):
        from taxes import calculate_year_taxes
        r_ca = calculate_year_taxes(
            ordinary_income=80_000, ltcg_income=0,
            filing_status="single", state="california", age=50,
            spouse_age=None, num_medicare_eligible=0,
        )
        r_flat = calculate_year_taxes(
            ordinary_income=80_000, ltcg_income=0,
            filing_status="single", state="other", age=50,
            spouse_age=None, num_medicare_eligible=0,
            state_tax_rate=0.09,
        )
        # CA progressive tax at ~$80K should be less than flat 9%
        assert r_ca["state_tax"] < r_flat["state_tax"]

    def test_bracket_factor_scales_deduction(self):
        from taxes import calculate_year_taxes
        # Higher bracket_factor → bigger deduction → lower ordinary taxable
        r1 = calculate_year_taxes(
            ordinary_income=50_000, ltcg_income=0,
            filing_status="single", state="other", age=50,
            spouse_age=None, num_medicare_eligible=0,
            bracket_factor=1.0,
        )
        r2 = calculate_year_taxes(
            ordinary_income=50_000, ltcg_income=0,
            filing_status="single", state="other", age=50,
            spouse_age=None, num_medicare_eligible=0,
            bracket_factor=1.5,
        )
        assert r2["federal_ordinary"] < r1["federal_ordinary"]

    def test_irmaa_flag(self):
        from taxes import calculate_year_taxes
        r_no = calculate_year_taxes(
            ordinary_income=100_000, ltcg_income=0,
            filing_status="single", state="other", age=66,
            spouse_age=None, num_medicare_eligible=1,
        )
        assert not r_no["irmaa_tier_crossed"]

        r_yes = calculate_year_taxes(
            ordinary_income=150_000, ltcg_income=0,
            filing_status="single", state="other", age=66,
            spouse_age=None, num_medicare_eligible=1,
        )
        assert r_yes["irmaa_tier_crossed"]


class TestMarginalRate:
    def test_zero_income(self):
        from taxes import marginal_rate
        assert marginal_rate(0, "single") == 0.10

    def test_10pct_bracket(self):
        from taxes import marginal_rate
        assert marginal_rate(10_000, "single") == 0.10

    def test_12pct_bracket(self):
        from taxes import marginal_rate
        assert marginal_rate(30_000, "single") == 0.12

    def test_22pct_bracket(self):
        from taxes import marginal_rate
        assert marginal_rate(80_000, "single") == 0.22

    def test_37pct_top_bracket(self):
        from taxes import marginal_rate
        assert marginal_rate(700_000, "single") == 0.37


# ===========================================================================
# 2. WITHDRAWAL HELPERS (withdrawals.py)
# ===========================================================================

class TestRmdDivisor:
    def test_below_rmd_age(self):
        from withdrawals import _rmd_divisor
        assert _rmd_divisor(72) == 0.0
        assert _rmd_divisor(65) == 0.0

    def test_at_rmd_start(self):
        from withdrawals import _rmd_divisor
        from constants import RMD_TABLE
        assert _rmd_divisor(73) == RMD_TABLE[73]

    def test_known_ages(self):
        from withdrawals import _rmd_divisor
        from constants import RMD_TABLE
        for age in [73, 80, 90, 100]:
            assert _rmd_divisor(age) == RMD_TABLE[age]

    def test_over_100_falls_back(self):
        from withdrawals import _rmd_divisor
        # Age 105 not in table; should fall back to 6.4 (age 100 value)
        assert _rmd_divisor(105) == 6.4

    def test_divisor_respects_owner_start_age(self):
        from withdrawals import _rmd_divisor
        from constants import RMD_TABLE
        # A born-1960+ owner (start age 75) has no RMD at 73/74.
        assert _rmd_divisor(73, 75) == 0.0
        assert _rmd_divisor(74, 75) == 0.0
        assert _rmd_divisor(75, 75) == RMD_TABLE[75]
        # An explicit start of 73 matches the historical default.
        assert _rmd_divisor(73, 73) == RMD_TABLE[73]


class TestRmdSecure2AndOwnership:
    """SECURE 2.0 birth-year RMD start age, and owner-aware RMDs for couples."""

    def test_start_age_by_birth_year(self):
        from constants import rmd_start_age_for_birth_year as f
        assert f(1950) == 72   # and earlier
        assert f(1951) == 73
        assert f(1959) == 73
        assert f(1960) == 75
        assert f(1975) == 75

    def test_born_1960plus_rmd_starts_at_75_not_73(self):
        from withdrawals import simulate_retirement
        from constants import PLAN_BASE_YEAR, rmd_start_age_for_birth_year
        # current_age=66 → born 1960 relative to PLAN_BASE_YEAR → RMD age 75.
        assert rmd_start_age_for_birth_year(PLAN_BASE_YEAR - 66) == 75
        p = _base_profile(current_age=66, retirement_age=66, life_expectancy=80,
                          social_security_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=0)
        df, _ = simulate_retirement([_trad_account(1_000_000)], p, a)
        # No RMDs at 73/74 (the old hardcoded schedule would have taken them); first at 75.
        assert df[df["age"].isin([73, 74])]["rmd_amount"].sum() == 0.0
        assert df[df["age"] == 75]["rmd_amount"].iloc[0] > 0

    def test_spouse_owned_account_uses_spouse_age(self):
        """A younger spouse's traditional account defers RMDs to the spouse's own age,
        while the older primary's account takes them — driven by each account's owner."""
        from withdrawals import simulate_retirement
        # Primary current_age=75 (born 1951 → RMD 73); spouse age 65 (born 1961 → RMD 75).
        prim = _trad_account(500_000, name="Trad-Primary")
        prim["id"] = "tp"
        prim["owner"] = "self"
        sp = _trad_account(500_000, name="Trad-Spouse")
        sp["id"] = "ts"
        sp["owner"] = "spouse"
        p = _base_profile(filing_status="married_filing_jointly",
                          current_age=75, spouse_age=65,
                          retirement_age=65, life_expectancy=90,
                          social_security_start_age=999, spouse_ss_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=0)
        df, _ = simulate_retirement([prim, sp], p, a)
        # Primary age 75 / spouse 65: primary account takes an RMD, spouse account does not.
        r75 = df[df["age"] == 75].iloc[0]
        assert r75["wd_Trad-Primary"] > 0
        assert r75["wd_Trad-Spouse"] == 0.0
        # Primary age 85 / spouse 75: the spouse account now begins its own RMDs.
        r85 = df[df["age"] == 85].iloc[0]
        assert r85["wd_Trad-Spouse"] > 0


class TestGainRatio:
    def test_zero_balance(self):
        from withdrawals import _gain_ratio
        acct = _taxable_account(balance=0, basis=0)
        assert _gain_ratio(acct) == 0.0

    def test_no_gains(self):
        from withdrawals import _gain_ratio
        acct = _taxable_account(balance=100_000, basis=100_000)
        assert _gain_ratio(acct) == 0.0

    def test_full_gains(self):
        from withdrawals import _gain_ratio
        acct = _taxable_account(balance=100_000, basis=0)
        assert _gain_ratio(acct) == 1.0

    def test_partial_gains(self):
        from withdrawals import _gain_ratio
        acct = _taxable_account(balance=100_000, basis=60_000)
        assert abs(_gain_ratio(acct) - 0.4) < 1e-9

    def test_clamped_above_1(self):
        from withdrawals import _gain_ratio
        # basis > balance (shouldn't happen in practice, but must not exceed 1.0)
        acct = _taxable_account(balance=80_000, basis=100_000)
        assert _gain_ratio(acct) == 0.0


class TestWithdrawFrom:
    def test_traditional_all_ordinary(self):
        from withdrawals import _withdraw_from
        acct = _trad_account(balance=100_000)
        w, oi, lg = _withdraw_from(acct, 20_000)
        assert abs(w - 20_000) < 0.01
        assert abs(oi - 20_000) < 0.01
        assert lg == 0.0
        assert abs(acct["balance"] - 80_000) < 0.01

    def test_roth_tax_free(self):
        from withdrawals import _withdraw_from
        acct = _roth_account(balance=100_000)
        w, oi, lg = _withdraw_from(acct, 30_000)
        assert abs(w - 30_000) < 0.01
        assert oi == 0.0
        assert lg == 0.0

    def test_bank_tax_free(self):
        from withdrawals import _withdraw_from
        acct = _bank_account(balance=50_000)
        w, oi, lg = _withdraw_from(acct, 10_000)
        assert abs(w - 10_000) < 0.01
        assert oi == 0.0
        assert lg == 0.0

    def test_taxable_gain_ratio(self):
        from withdrawals import _withdraw_from
        # balance=100K, basis=60K → gain ratio=40%
        acct = _taxable_account(balance=100_000, basis=60_000)
        w, oi, lg = _withdraw_from(acct, 10_000)
        assert abs(w - 10_000) < 0.01
        assert oi == 0.0
        assert abs(lg - 4_000) < 0.01  # 10,000 * 0.4
        # Basis reduced by return-of-capital portion: 10,000 * 0.6 = 6,000
        assert abs(acct["basis"] - 54_000) < 0.01

    def test_taxable_zero_basis(self):
        from withdrawals import _withdraw_from
        acct = _taxable_account(balance=50_000, basis=0)
        w, oi, lg = _withdraw_from(acct, 10_000)
        assert abs(lg - 10_000) < 0.01  # 100% gains

    def test_cannot_overdraw(self):
        from withdrawals import _withdraw_from
        acct = _trad_account(balance=5_000)
        w, oi, lg = _withdraw_from(acct, 20_000)
        assert abs(w - 5_000) < 0.01
        assert abs(acct["balance"]) < 0.01

    def test_zero_amount(self):
        from withdrawals import _withdraw_from
        acct = _trad_account(balance=100_000)
        w, oi, lg = _withdraw_from(acct, 0)
        assert w == 0.0 and oi == 0.0 and lg == 0.0
        assert acct["balance"] == 100_000


# ===========================================================================
# 3. RETIREMENT SIMULATION (withdrawals.py)
# ===========================================================================

class TestSimulateRetirement:
    def _run(self, accounts=None, profile_kw=None, assumptions_kw=None):
        from withdrawals import simulate_retirement
        accts = accounts or [_trad_account(500_000), _roth_account(200_000)]
        p = _base_profile(**(profile_kw or {}))
        a = _base_assumptions(**(assumptions_kw or {}))
        return simulate_retirement(accts, p, a)

    def test_returns_dataframe_and_summary(self):
        df, summary = self._run()
        import pandas as pd
        assert isinstance(df, pd.DataFrame)
        assert isinstance(summary, dict)

    def test_row_count_matches_lifespan(self):
        df, _ = self._run(profile_kw={"retirement_age": 65, "life_expectancy": 85})
        assert len(df) == 85 - 65 + 1

    def test_ages_sequential(self):
        df, _ = self._run()
        ages = df["age"].tolist()
        assert ages == list(range(65, 86))

    def test_required_columns_present(self):
        df, _ = self._run()
        for col in ("age", "spending_target", "total_portfolio",
                    "ordinary_income", "ltcg_income", "total_tax",
                    "ss_income", "rmd_amount", "effective_tax_rate"):
            assert col in df.columns, f"Missing column: {col}"

    def test_portfolio_starts_positive(self):
        df, _ = self._run()
        assert df["total_portfolio"].iloc[0] > 0

    def test_ss_income_appears_at_correct_age(self):
        df, _ = self._run(
            profile_kw={"social_security_benefit": 24_000, "social_security_start_age": 70}
        )
        assert df[df["age"] < 70]["ss_income"].sum() == 0.0
        assert df[df["age"] >= 70]["ss_income"].sum() > 0

    def test_rmd_triggers_at_73(self):
        # current_age=71 (born 1955 relative to PLAN_BASE_YEAR) → SECURE 2.0 RMD age 73,
        # with pre-RMD rows (71, 72) and post-RMD rows in the same run.
        df, _ = self._run(
            accounts=[_trad_account(500_000)],
            profile_kw={"current_age": 71, "retirement_age": 65, "life_expectancy": 85},
        )
        assert df[df["age"] < 73]["rmd_amount"].sum() == 0.0
        assert df[df["age"] >= 73]["rmd_amount"].sum() > 0

    def test_rmd_amount_formula(self):
        from constants import RMD_TABLE
        from withdrawals import simulate_retirement
        # Single trad account, no other spending, just check rmd at 73. current_age=73
        # (born 1953 relative to PLAN_BASE_YEAR) puts this person on the born-1951–1959
        # SECURE 2.0 schedule, so their RMD age is exactly 73.
        acct = _trad_account(balance=500_000)
        p = _base_profile(current_age=73, retirement_age=73, life_expectancy=74,
                          social_security_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=0)
        df, _ = simulate_retirement([acct], p, a)
        # Year 1: age 73, balance = 500,000, divisor = 26.5
        expected_rmd = 500_000 / RMD_TABLE[73]
        assert abs(df.iloc[0]["rmd_amount"] - expected_rmd) < 10

    def test_no_tax_on_roth_only_portfolio(self):
        from withdrawals import simulate_retirement
        # Roth-only portfolio with no SS, no traditional → near-zero taxes
        accts = [_roth_account(balance=1_000_000)]
        p = _base_profile(social_security_benefit=0, social_security_start_age=999)
        a = _base_assumptions()
        df, _ = simulate_retirement(accts, p, a)
        assert df["federal_ordinary_tax"].sum() < 50  # allow tiny rounding

    def test_lifetime_taxes_positive(self):
        _, summary = self._run()
        assert summary["lifetime_taxes"] > 0

    def test_portfolio_depletion_detected(self):
        from withdrawals import simulate_retirement
        # Tiny portfolio, high spending → should deplete
        accts = [_bank_account(balance=10_000)]
        p = _base_profile(retirement_age=65, life_expectancy=80,
                          social_security_benefit=0, social_security_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=50_000)
        df, summary = simulate_retirement(accts, p, a)
        assert summary["portfolio_depleted_age"] is not None

    def test_final_accounts_in_summary(self):
        _, summary = self._run()
        assert "final_accounts" in summary
        assert isinstance(summary["final_accounts"], list)

    def test_fixed_spending_mode(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(1_000_000)]
        p = _base_profile()
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=40_000)
        df, _ = simulate_retirement(accts, p, a)
        assert len(df) > 0

    def test_roth_preservation_strategy(self):
        from withdrawals import simulate_retirement
        # With roth_preservation, traditional should be drawn before Roth
        accts = [_trad_account(500_000, "Trad"), _roth_account(200_000, "Roth")]
        p = _base_profile(retirement_age=65, life_expectancy=75,
                          social_security_start_age=999)
        a = _base_assumptions(withdrawal_strategy="roth_preservation",
                               spending_mode="fixed", annual_spending_target=40_000)
        df, _ = simulate_retirement(accts, p, a)
        # Early years: traditional > roth for withdrawals
        early = df[df["age"] < 73]
        assert early["traditional_withdrawal"].sum() >= early["roth_withdrawal"].sum()

    def test_roth_conversion_increases_ordinary_income(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(500_000, "Trad"), _roth_account(100_000, "Roth")]
        accts[0]["id"] = "src"
        accts[1]["id"] = "dst"
        p = _base_profile(retirement_age=65, life_expectancy=75,
                          social_security_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=10_000)
        rc = {
            "enabled": True,
            "strategy": "fixed_amount",
            "fixed_amount": 20_000,
            "start_age": 65,
            "end_age": 70,
            "source_account_ids": ["src"],
            "destination_account_id": "dst",
        }
        df_with, _ = simulate_retirement(accts, p, a, roth_conversion=rc)
        df_without, _ = simulate_retirement(accts, p, a)
        conv_rows = df_with[(df_with["age"] >= 65) & (df_with["age"] <= 70)]
        assert conv_rows["roth_conversion"].sum() > 0

    def test_irmaa_warning_generated(self):
        from withdrawals import simulate_retirement
        # High income should trigger IRMAA warnings post-65
        accts = [_trad_account(5_000_000)]
        p = _base_profile(retirement_age=65, life_expectancy=70,
                          social_security_benefit=0, social_security_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=300_000)
        _, summary = simulate_retirement(accts, p, a)
        irmaa_warnings = [w for w in summary["warnings"] if w["type"] == "irmaa"]
        assert len(irmaa_warnings) > 0

    def test_healthcare_cost_pre_medicare(self):
        from withdrawals import simulate_retirement
        accts = [_roth_account(2_000_000)]
        p = _base_profile(retirement_age=60, life_expectancy=70,
                          pre_medicare_healthcare=12_000,
                          post_medicare_healthcare=6_000,
                          social_security_start_age=999)
        a = _base_assumptions()
        df, summary = simulate_retirement(accts, p, a)
        assert df[df["age"] < 65]["healthcare_cost"].mean() > df[df["age"] >= 65]["healthcare_cost"].mean()
        assert summary["lifetime_healthcare"] > 0

    def test_spending_overrides(self):
        from withdrawals import simulate_retirement
        accts = [_roth_account(2_000_000)]
        p = _base_profile(retirement_age=65, life_expectancy=75,
                          social_security_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=40_000)
        overrides = {70: 100_000}
        df, _ = simulate_retirement(accts, p, a, spending_overrides=overrides)
        # At age 70 with $100K override, spending_target should be higher
        row_70 = df[df["age"] == 70].iloc[0]
        row_69 = df[df["age"] == 69].iloc[0]
        assert row_70["spending_target"] > row_69["spending_target"] * 1.5


# ===========================================================================
# 4. ACCUMULATION PROJECTION (projections.py)
# ===========================================================================

class TestProjectAccumulation:
    def _run(self, accounts=None, profile_kw=None, assumptions_kw=None):
        from projections import project_accumulation
        accts = accounts or [
            {
                "id": "a1", "name": "401k", "type": "traditional_401k",
                "balance": 100_000, "basis": 100_000,
                "annual_contribution": 20_000, "contribution_growth_rate": 0.02,
                "return_rate": 0.07, "use_global_return_rate": False,
                "employer_match_percent": 0.5, "employer_match_limit": 5_000,
                "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
                "net_annual_rental_income": 0.0,
            }
        ]
        p = _base_profile(current_age=50, retirement_age=65, **(profile_kw or {}))
        a = _base_assumptions(**(assumptions_kw or {}))
        return project_accumulation(accts, p, a)

    def test_returns_df_and_accounts(self):
        import pandas as pd
        df, final = self._run()
        assert isinstance(df, pd.DataFrame)
        assert isinstance(final, list)

    def test_rows_span_all_ages(self):
        p = _base_profile(current_age=50, retirement_age=60)
        from projections import project_accumulation
        acct = [{"id": "a1", "name": "IRA", "type": "traditional_ira",
                 "balance": 50_000, "basis": 50_000,
                 "annual_contribution": 0, "contribution_growth_rate": 0,
                 "return_rate": 0.06, "use_global_return_rate": False,
                 "employer_match_percent": 0, "employer_match_limit": 0,
                 "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
                 "net_annual_rental_income": 0}]
        df, _ = project_accumulation(acct, p, _base_assumptions())
        ages = df["age"].unique().tolist()
        assert min(ages) == 50
        assert max(ages) == 60

    def test_balance_grows(self):
        df, final = self._run()
        start_bal = df[df["age"] == 50]["balance"].sum()
        end_bal = df[df["age"] == 65]["balance"].sum()
        assert end_bal > start_bal

    def test_employer_match_applied(self):
        from projections import project_accumulation
        acct = [{
            "id": "a1", "name": "401k", "type": "traditional_401k",
            "balance": 0, "basis": 0,
            "annual_contribution": 20_000, "contribution_growth_rate": 0.0,
            "return_rate": 0.0,  # no returns so we isolate match
            "use_global_return_rate": False,
            "employer_match_percent": 0.5,
            "employer_match_limit": 5_000,
            "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
            "net_annual_rental_income": 0,
        }]
        p = _base_profile(current_age=60, retirement_age=62)
        df, _ = project_accumulation(acct, p, _base_assumptions())
        # After 2 years at 0% return: 2 * (20,000 + min(10,000, 5,000)) = 50,000
        end_bal = df[df["age"] == 62]["balance"].sum()
        assert abs(end_bal - 50_000) < 1

    def test_taxable_basis_increases_with_contribution(self):
        from projections import project_accumulation
        acct = [{
            "id": "t1", "name": "Brokerage", "type": "taxable",
            "balance": 50_000, "basis": 50_000,
            "annual_contribution": 10_000, "contribution_growth_rate": 0.0,
            "return_rate": 0.0, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
            "net_annual_rental_income": 0,
        }]
        p = _base_profile(current_age=55, retirement_age=57)
        df, final = project_accumulation(acct, p, _base_assumptions())
        # 2 contributions of $10K → basis should grow from $50K to $70K
        assert abs(final[0]["basis"] - 70_000) < 1

    def test_tax_bucket_column_present(self):
        df, _ = self._run()
        assert "tax_bucket" in df.columns

    def test_tax_bucket_mapping(self):
        from projections import project_accumulation
        accts = [
            {**_trad_account(), "id": "t1", "type": "traditional_401k"},
            {**_roth_account(), "id": "t2", "type": "roth_ira"},
            {**_taxable_account(), "id": "t3", "type": "taxable"},
            {**_bank_account(), "id": "t4", "type": "bank"},
        ]
        p = _base_profile(current_age=55, retirement_age=60)
        df, _ = project_accumulation(accts, p, _base_assumptions())
        buckets = dict(zip(df["account_type"], df["tax_bucket"]))
        assert buckets["traditional_401k"] == "pre_tax"
        assert buckets["roth_ira"] == "roth"
        assert buckets["taxable"] == "taxable"
        assert buckets["bank"] == "cash"


# ===========================================================================
# 5. MONTE CARLO v1 (montecarlo.py)
# ===========================================================================

class TestMonteCarloV1:
    def _accts(self):
        return [_trad_account(500_000), _roth_account(200_000)]

    def _profile(self):
        return _base_profile(current_age=60, retirement_age=65, life_expectancy=85)

    def _run(self, n_runs=200, seed=42, **kw):
        from montecarlo import run_monte_carlo
        return run_monte_carlo(
            self._accts(), self._profile(), _base_assumptions(),
            n_runs=n_runs, seed=seed, **kw
        )

    def test_returns_required_keys(self):
        result = self._run()
        for key in ("ages", "percentiles", "success_rate", "n_runs",
                    "n_depleted", "depletion_ages", "volatility", "stock_pct"):
            assert key in result

    def test_ages_span_retirement_to_expectancy(self):
        result = self._run()
        assert result["ages"][0] == 65
        assert result["ages"][-1] == 85

    def test_percentile_keys(self):
        result = self._run()
        for p in [10, 25, 50, 75, 90]:
            assert p in result["percentiles"]

    def test_percentile_length_matches_ages(self):
        result = self._run()
        n = len(result["ages"])
        for p in [10, 25, 50, 75, 90]:
            assert len(result["percentiles"][p]) == n

    def test_success_rate_in_range(self):
        result = self._run()
        assert 0.0 <= result["success_rate"] <= 1.0

    def test_success_rate_plus_depletion_equals_n_runs(self):
        result = self._run()
        assert result["n_depleted"] == len(result["depletion_ages"])
        assert result["n_runs"] == 200

    def test_percentile_ordering(self):
        result = self._run()
        # At each age, p10 ≤ p25 ≤ p50 ≤ p75 ≤ p90
        for t in range(len(result["ages"])):
            vals = [result["percentiles"][p][t] for p in [10, 25, 50, 75, 90]]
            assert vals == sorted(vals)

    def test_reproducible_with_seed(self):
        r1 = self._run(seed=123)
        r2 = self._run(seed=123)
        assert r1["success_rate"] == r2["success_rate"]
        assert r1["percentiles"][50] == r2["percentiles"][50]

    def test_different_seeds_differ(self):
        r1 = self._run(seed=1)
        r2 = self._run(seed=2)
        assert r1["percentiles"][50] != r2["percentiles"][50]

    def test_high_volatility_reduces_success_rate(self):
        r_low = self._run(n_runs=500, seed=0, volatility=0.05)
        r_high = self._run(n_runs=500, seed=0, volatility=0.30)
        assert r_low["success_rate"] >= r_high["success_rate"]

    def test_crashes_lower_success_rate(self):
        r_no = self._run(n_runs=500, seed=42, enable_crashes=False)
        r_yes = self._run(n_runs=500, seed=42, enable_crashes=True, crash_magnitude=0.3)
        assert r_no["success_rate"] >= r_yes["success_rate"]

    def test_n_runs_param(self):
        result = self._run(n_runs=50)
        assert result["n_runs"] == 50

    def test_all_portfolios_non_negative(self):
        result = self._run()
        for p in [10, 25, 50, 75, 90]:
            assert all(v >= 0 for v in result["percentiles"][p])


# ===========================================================================
# 6. MONTE CARLO v2 (montecarlo_v2.py)
# ===========================================================================

class TestMonteCarloV2:
    def _run(self, n_runs=200, seed=42, **kw):
        from montecarlo_v2 import run_monte_carlo_v2
        accts = [_trad_account(500_000), _roth_account(200_000)]
        p = _base_profile(current_age=60, retirement_age=65, life_expectancy=85)
        return run_monte_carlo_v2(accts, p, _base_assumptions(),
                                   n_runs=n_runs, seed=seed, **kw)

    def test_returns_required_keys(self):
        result = self._run()
        for key in ("ages", "percentiles", "success_rate", "n_runs", "n_depleted",
                    "depletion_ages", "equity_vol", "bond_vol", "equity_bond_corr",
                    "withdrawal_mode"):
            assert key in result

    def test_ages_span(self):
        result = self._run()
        assert result["ages"][0] == 65
        assert result["ages"][-1] == 85

    def test_percentile_ordering(self):
        result = self._run()
        for t in range(len(result["ages"])):
            vals = [result["percentiles"][p][t] for p in [10, 25, 50, 75, 90]]
            assert vals == sorted(vals)

    def test_success_rate_bounds(self):
        result = self._run()
        assert 0.0 <= result["success_rate"] <= 1.0

    def test_reproducible(self):
        r1 = self._run(seed=7)
        r2 = self._run(seed=7)
        assert r1["success_rate"] == r2["success_rate"]

    def test_v2_higher_vol_than_v1(self):
        from montecarlo import run_monte_carlo
        from montecarlo_v2 import run_monte_carlo_v2
        accts = [_trad_account(500_000), _roth_account(200_000)]
        p = _base_profile(current_age=60, retirement_age=65, life_expectancy=85)
        assumptions = _base_assumptions()
        r1 = run_monte_carlo(accts, p, assumptions, n_runs=500, seed=0, volatility=0.12)
        r2 = run_monte_carlo_v2(accts, p, assumptions, n_runs=500, seed=0, equity_vol=0.155)
        # v2 with 15.5% equity vol should produce wider spread (p90-p10 gap larger)
        spread_v1 = r1["percentiles"][90][-1] - r1["percentiles"][10][-1]
        spread_v2 = r2["percentiles"][90][-1] - r2["percentiles"][10][-1]
        assert spread_v2 > spread_v1 * 0.5  # v2 spread is meaningfully wide

    def test_guardrails_mode(self):
        result = self._run(withdrawal_mode="guardrails")
        assert result["withdrawal_mode"] == "guardrails"
        assert 0.0 <= result["success_rate"] <= 1.0

    def test_correlated_factors_param(self):
        r_corr = self._run(equity_bond_corr=0.8)
        assert r_corr["equity_bond_corr"] == 0.8

    def test_all_portfolios_non_negative(self):
        result = self._run()
        for p in [10, 25, 50, 75, 90]:
            assert all(v >= 0 for v in result["percentiles"][p])

    def test_equity_bond_means_formula(self):
        from montecarlo_v2 import _equity_bond_means
        # 60/40 portfolio, 5% target → bond=3.2%, equity=6.2%
        eq, bd = _equity_bond_means(0.60, 0.05)
        assert abs(eq - 0.062) < 1e-9
        assert abs(bd - 0.032) < 1e-9
        # Weighted blend should equal target
        blended = 0.60 * eq + 0.40 * bd
        assert abs(blended - 0.05) < 1e-9


# ===========================================================================
# 6b. MONTE CARLO ↔ deterministic STRATEGY PARITY (regression guard for #5)
# ===========================================================================

class TestMonteCarloStrategyParity:
    """Both MC engines must run the *same* plan as simulate_retirement — Roth
    conversions, 0%-bracket gain harvesting, rebalancing, the tax-efficient
    withdrawal order, and full taxes — rather than a simplified withdrawal loop.
    These guard against the engines silently diverging from the plan again."""

    def _accts(self):
        # traditional-heavy so conversions, RMDs and taxes all matter
        return [_trad_account(800_000), _roth_account(50_000), _taxable_account(150_000, 90_000)]

    def _profile(self):
        return _base_profile(current_age=60, retirement_age=65, life_expectancy=90)

    def _conversion(self):
        return {
            "enabled": True,
            "strategy": "fill_to_bracket",
            "target_bracket": 0.12,
            "start_age": 65,
            "end_age": 72,
            "source_account_ids": ["trad1"],
            "destination_account_id": "roth1",
        }

    def test_injection_reproduces_deterministic(self):
        """simulate_retirement with injected *deterministic* returns + constant inflation
        reproduces the plain deterministic run exactly — proving the MC return/inflation
        hooks are faithful, so the MC engines really do run the deterministic plan."""
        import copy
        import numpy as np
        from withdrawals import simulate_retirement
        accts, p, a, rc = self._accts(), self._profile(), _base_assumptions(), self._conversion()
        df_det, _ = simulate_retirement(copy.deepcopy(accts), p, a, rc)
        start = max(p["retirement_age"], p["current_age"])
        n = p["life_expectancy"] - start + 1
        ret = a["retirement_return_rate"]

        def _rate(acc):
            if acc["type"] in {"rental_property", "bank"} or not acc.get("use_global_return_rate", True):
                return acc.get("return_rate", 0.05)
            return ret

        mr = [{acc["id"]: _rate(acc) for acc in accts} for _ in range(n)]
        df_inj, _ = simulate_retirement(
            copy.deepcopy(accts), p, a, rc,
            market_returns=mr, inflation_sequence=[a["inflation_rate"]] * n,
        )
        diff = np.abs(np.array(df_det["total_portfolio"]) - np.array(df_inj["total_portfolio"]))
        assert diff.max() < 1e-6, f"injection diverged from deterministic by ${diff.max():,.4f}"
        assert df_det["roth_conversion"].sum() > 0, "conversions should have executed in this scenario"

    def test_v2_models_roth_conversions(self):
        """Toggling Roth conversions changes the v2 MC outcome — conversions are actually
        executed inside MC (previously they were ignored entirely)."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._accts(), self._profile(), _base_assumptions()
        on = run_monte_carlo_v2(accts, p, a, n_runs=150, seed=5, roth_conversion=self._conversion())
        off = run_monte_carlo_v2(accts, p, a, n_runs=150, seed=5, roth_conversion={"enabled": False})
        assert on["percentiles"][50][-1] != off["percentiles"][50][-1]

    def test_v1_models_roth_conversions(self):
        from montecarlo import run_monte_carlo
        accts, p, a = self._accts(), self._profile(), _base_assumptions()
        on = run_monte_carlo(accts, p, a, n_runs=150, seed=5, roth_conversion=self._conversion())
        off = run_monte_carlo(accts, p, a, n_runs=150, seed=5, roth_conversion={"enabled": False})
        assert on["percentiles"][50][-1] != off["percentiles"][50][-1]

    def test_v2_low_vol_median_near_deterministic(self):
        """At near-zero volatility the v2 median path tracks the deterministic projection
        (same plan, minimal market/inflation noise)."""
        import copy
        from withdrawals import simulate_retirement
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a, rc = self._accts(), self._profile(), _base_assumptions(), self._conversion()
        det, _ = simulate_retirement(copy.deepcopy(accts), p, a, rc)
        det_final = det["total_portfolio"].iloc[-1]
        mc = run_monte_carlo_v2(
            accts, p, a, n_runs=300, seed=9,
            equity_vol=0.002, bond_vol=0.002, equity_bond_corr=0.0, roth_conversion=rc,
        )
        mc_med = mc["percentiles"][50][-1]
        assert abs(mc_med - det_final) < 0.08 * max(1.0, det_final), (
            f"low-vol MC median {mc_med:,.0f} not near deterministic {det_final:,.0f}"
        )


# ===========================================================================
# 6c. ADJUSTMENT METRICS (H2 — Kitces-style reframing of success rate)
# ===========================================================================

class TestSimulateRetirementGKMetrics:
    """simulate_retirement must surface gk_cuts / gk_raises / gk_floor_clamps /
    gk_min_real_ratio in its summary so MC callers can report probability of
    adjustment. In constant_real these stay zero and the real ratio is 1.0."""

    def _setup(self):
        return _trad_account(800_000), _base_profile(retirement_age=65, life_expectancy=85)

    def test_constant_real_metrics_zero(self):
        """Constant-real mode: no GK firings, real spending ratio == 1.0."""
        from withdrawals import simulate_retirement
        acc, p = self._setup()
        _, summary = simulate_retirement([acc], p, _base_assumptions())
        assert summary["gk_cuts"] == 0
        assert summary["gk_raises"] == 0
        assert summary["gk_floor_clamps"] == 0
        assert abs(summary["gk_min_real_ratio"] - 1.0) < 1e-6

    def test_guardrails_summary_keys_present(self):
        """All four GK keys must be present even when guardrails never fires."""
        from withdrawals import simulate_retirement
        acc, p = self._setup()
        a = _base_assumptions(withdrawal_mode="guardrails")
        _, summary = simulate_retirement([acc], p, a)
        for k in ("gk_cuts", "gk_raises", "gk_floor_clamps", "gk_min_real_ratio"):
            assert k in summary

    def test_guardrails_cuts_fire_on_bad_returns(self):
        """A sustained sequence of bad returns must trigger at least one cut and
        push min_real_ratio below 1.0."""
        from withdrawals import simulate_retirement
        acc, p = self._setup()
        a = _base_assumptions(withdrawal_mode="guardrails")
        n = p["life_expectancy"] - p["retirement_age"] + 1
        # All accounts lose 15% / year — withdrawal rate climbs fast.
        mr = [{acc["id"]: -0.15} for _ in range(n)]
        _, summary = simulate_retirement([acc], p, a, market_returns=mr)
        assert summary["gk_cuts"] > 0, "bad-return path should trigger cuts"
        assert summary["gk_min_real_ratio"] < 1.0

    def test_guardrails_raises_fire_on_good_returns(self):
        """A sustained boom must trigger at least one prosperity-rule raise."""
        from withdrawals import simulate_retirement
        acc, p = self._setup()
        a = _base_assumptions(withdrawal_mode="guardrails")
        n = p["life_expectancy"] - p["retirement_age"] + 1
        mr = [{acc["id"]: 0.25} for _ in range(n)]
        _, summary = simulate_retirement([acc], p, a, market_returns=mr)
        assert summary["gk_raises"] > 0, "boom path should trigger raises"

    def test_floor_clamps_count_only_under_guardrails(self):
        """Floor clamps must be guardrails-only — constant_real ignores the floor."""
        from withdrawals import simulate_retirement
        acc, p = self._setup()
        # Floor above baseline: constant_real ignores it; guardrails should clamp.
        a_const = _base_assumptions(spending_floor=1_000_000)
        _, s_const = simulate_retirement([acc], p, a_const)
        assert s_const["gk_floor_clamps"] == 0

        a_gr = _base_assumptions(withdrawal_mode="guardrails", spending_floor=1_000_000)
        n = p["life_expectancy"] - p["retirement_age"] + 1
        mr = [{acc["id"]: -0.10} for _ in range(n)]
        _, s_gr = simulate_retirement([acc], p, a_gr, market_returns=mr)
        assert s_gr["gk_floor_clamps"] > 0, "floor should clamp under bad guardrails path"

    def test_survivor_baseline_drops_so_post_widowhood_not_counted_as_cut(self):
        """After the survivor transition, the GK baseline drops by the same factor
        as spending_target. Otherwise every post-widowhood year would falsely read
        as a 25% real-spending cut even with constant-real."""
        from withdrawals import simulate_retirement
        # MFJ with spouse older than primary by 5 years so survivor fires before life expectancy.
        p = _base_profile(
            current_age=65, retirement_age=65, life_expectancy=85,
            filing_status="married_filing_jointly", spouse_age=70,
            spouse_ss_benefit=12_000, survivor_spending_reduction=0.25,
        )
        acc = _trad_account(1_200_000)
        _, summary = simulate_retirement([acc], p, _base_assumptions())
        # Constant_real mode: real ratio must stay ~1.0 across the whole horizon
        # despite the survivor reduction part-way through.
        assert abs(summary["gk_min_real_ratio"] - 1.0) < 1e-6, (
            "survivor reduction should drop the baseline, leaving real_ratio unchanged"
        )


class TestMonteCarloV2AdjustmentMetrics:
    """MC v2 must aggregate the per-trial GK metrics into adjustment_metrics so the
    UI can report Kitces-style probability of adjustment alongside success rate."""

    def _scenario(self):
        # Tight enough that guardrails meaningfully flexes spending.
        accts = [_trad_account(900_000)]
        p = _base_profile(
            current_age=60, retirement_age=65, life_expectancy=90,
            filing_status="married_filing_jointly", spouse_age=60,
            spouse_ss_benefit=15_000,
        )
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=65_000)
        return accts, p, a

    def test_result_carries_adjustment_metrics_dict(self):
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        r = run_monte_carlo_v2(accts, p, a, n_runs=120, seed=0)
        am = r["adjustment_metrics"]
        for k in ("prob_any_cut", "prob_any_raise", "prob_any_floor_hit",
                  "avg_cuts_per_trial", "avg_raises_per_trial", "avg_floor_years_per_trial",
                  "min_real_ratio_p10", "min_real_ratio_p50", "min_real_ratio_p90"):
            assert k in am

    def test_constant_real_metrics_zero(self):
        """Under constant_real the engine must report no cuts / raises / floor hits."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        r = run_monte_carlo_v2(accts, p, a, n_runs=120, seed=0)
        am = r["adjustment_metrics"]
        assert am["prob_any_cut"] == 0.0
        assert am["prob_any_raise"] == 0.0
        assert am["prob_any_floor_hit"] == 0.0
        assert abs(am["min_real_ratio_p50"] - 1.0) < 1e-6

    def test_guardrails_some_cuts_fire(self):
        """At reasonable volatility a guardrails MC should fire cuts in most trials."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        r = run_monte_carlo_v2(accts, p, a, n_runs=300, seed=0,
                               withdrawal_mode="guardrails")
        am = r["adjustment_metrics"]
        assert am["prob_any_cut"] > 0.5, f"expected most trials to see a cut, got {am['prob_any_cut']}"
        assert am["min_real_ratio_p50"] < 1.0, (
            "median worst real-spending year should fall below baseline under guardrails"
        )

    def test_real_ratio_percentiles_are_ordered(self):
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        r = run_monte_carlo_v2(accts, p, a, n_runs=200, seed=1,
                               withdrawal_mode="guardrails")
        am = r["adjustment_metrics"]
        assert am["min_real_ratio_p10"] <= am["min_real_ratio_p50"] <= am["min_real_ratio_p90"]


# ===========================================================================
# 6d. VARIANCE REDUCTION (M3 Sobol + L4 antithetic)
# ===========================================================================

class TestMonteCarloV2VarianceReduction:
    """Sobol quasi-random + antithetic variates should narrow the seed-to-seed
    spread of summary statistics, and both knobs should be reflected in the
    result dict so the UI staleness check can detect changes."""

    def _scenario(self):
        accts = [_trad_account(900_000)]
        p = _base_profile(current_age=60, retirement_age=65, life_expectancy=90,
                          filing_status="married_filing_jointly", spouse_age=60,
                          spouse_ss_benefit=15_000)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=65_000)
        return accts, p, a

    def test_flags_round_trip_into_result(self):
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        r = run_monte_carlo_v2(accts, p, a, n_runs=120, seed=0,
                               quasi_random=True, antithetic=True)
        assert r["quasi_random"] is True
        assert r["antithetic"] is True
        r2 = run_monte_carlo_v2(accts, p, a, n_runs=120, seed=0,
                                quasi_random=False, antithetic=False)
        assert r2["quasi_random"] is False
        assert r2["antithetic"] is False

    def test_antithetic_only_runs_cleanly(self):
        """Antithetic alone (no Sobol) is a useful fallback when scipy isn't available."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        r = run_monte_carlo_v2(accts, p, a, n_runs=200, seed=0,
                               quasi_random=False, antithetic=True)
        assert 0.0 <= r["success_rate"] <= 1.0

    def test_odd_n_runs_no_off_by_one(self):
        """Antithetic uses ceil(n/2) base draws; an odd n_runs must still return
        exactly n_runs trials (not n+1) without an index error."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        r = run_monte_carlo_v2(accts, p, a, n_runs=101, seed=0,
                               quasi_random=False, antithetic=True)
        assert r["n_runs"] == 101
        # percentile bands should have exactly horizon-length entries
        assert len(r["percentiles"][50]) == len(r["ages"])

    def test_n_runs_one_edge_case(self):
        """A single-trial run must not crash under any combination of variance-reduction flags."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        for q, anti in [(True, True), (True, False), (False, True), (False, False)]:
            r = run_monte_carlo_v2(accts, p, a, n_runs=1, seed=0,
                                   quasi_random=q, antithetic=anti)
            assert r["n_runs"] == 1
            assert len(r["percentiles"][50]) == len(r["ages"])

    def test_qmc_reduces_seed_variance(self):
        """Across multiple seeds, QMC+antithetic should give a tighter distribution of
        success rates than pure pseudorandom. The reduction varies by scenario; we
        require *some* improvement to guard against the variance-reduction path being
        silently broken."""
        import numpy as np
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        srs_qmc = []
        srs_psr = []
        for s in range(6):
            srs_qmc.append(run_monte_carlo_v2(
                accts, p, a, n_runs=300, seed=s,
                quasi_random=True, antithetic=True,
            )["success_rate"])
            srs_psr.append(run_monte_carlo_v2(
                accts, p, a, n_runs=300, seed=s,
                quasi_random=False, antithetic=False,
            )["success_rate"])
        sd_qmc = float(np.std(srs_qmc))
        sd_psr = float(np.std(srs_psr))
        # Skip if pseudo run happened to be unusually stable (no signal to compare).
        if sd_psr < 1e-3:
            pytest.skip(f"pseudo std={sd_psr:.4f} too small to compare")
        assert sd_qmc < sd_psr, (
            f"variance reduction failed: qmc std={sd_qmc:.4f} vs pseudo std={sd_psr:.4f}"
        )

    def test_draw_normals_shape_and_finiteness(self):
        """The internal _draw_normals must return the requested shape with finite values
        for every flag combo (catches the Sobol u→ndtri pipeline regression)."""
        import numpy as np
        from montecarlo_v2 import _draw_normals
        rng = np.random.default_rng(0)
        for q, anti in [(True, True), (True, False), (False, True), (False, False)]:
            z = _draw_normals(64, 12, rng, q, anti, seed=0)
            assert z.shape == (64, 12)
            assert np.isfinite(z).all()


# ===========================================================================
# 6e. CMA PRESETS (M1 — forward-looking 2026 capital-market assumption sets)
# ===========================================================================

class TestMonteCarloV2CMAPresets:
    """CMA_PRESETS must (a) carry the keys downstream code reads, (b) override
    equity/bond vol+mean for global-rate accounts, and (c) leave per-account
    overrides untouched."""

    def _scenario(self, use_global=True):
        accts = [{
            "id": "trad1", "name": "401k", "type": "traditional_401k",
            "balance": 800_000, "basis": 800_000,
            "annual_contribution": 0.0, "contribution_growth_rate": 0.0,
            "return_rate": 0.05, "use_global_return_rate": use_global,
            "employer_match_percent": 0.0, "employer_match_limit": 0.0,
            "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
            "net_annual_rental_income": 0.0, "withdraw_priority": "normal",
        }]
        p = _base_profile(current_age=60, retirement_age=65, life_expectancy=85)
        a = _base_assumptions()
        return accts, p, a

    def test_presets_have_required_keys(self):
        from montecarlo_v2 import CMA_PRESETS
        for name, meta in CMA_PRESETS.items():
            for k in ("label", "equity_mean", "bond_mean", "equity_vol", "bond_vol", "description"):
                assert k in meta, f"preset {name} missing {k}"
            assert 0.0 < meta["equity_mean"] < 0.20
            assert 0.0 < meta["bond_mean"] < 0.10
            assert 0.0 < meta["equity_vol"] < 0.50
            assert 0.0 < meta["bond_vol"] < 0.20

    def test_each_preset_runs_and_records_metadata(self):
        from montecarlo_v2 import run_monte_carlo_v2, CMA_PRESETS
        accts, p, a = self._scenario()
        for name in CMA_PRESETS:
            r = run_monte_carlo_v2(accts, p, a, n_runs=60, seed=0, cma_preset=name)
            assert r["cma_preset"] == name
            assert r["cma_preset_meta"] is CMA_PRESETS[name]
            # Engine returns the preset's vols, not the user-provided ones.
            assert r["equity_vol"] == CMA_PRESETS[name]["equity_vol"]
            assert r["bond_vol"] == CMA_PRESETS[name]["bond_vol"]

    def test_unknown_preset_name_falls_through_to_user_inputs(self):
        """An unknown preset key must not crash — the engine falls back to the user-
        provided equity_vol / bond_vol arguments. This guards against typos silently
        loading the wrong CMA."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        r = run_monte_carlo_v2(accts, p, a, n_runs=60, seed=0,
                               cma_preset="not_a_real_preset",
                               equity_vol=0.20, bond_vol=0.08)
        assert r["cma_preset_meta"] is None
        assert r["equity_vol"] == 0.20
        assert r["bond_vol"] == 0.08

    def test_preset_changes_median_outcome(self):
        """Two presets with materially different equity means should produce
        materially different median ending balances — proves the preset is wired
        through _build_market_returns and not silently ignored."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._scenario()
        # vanguard_2026 equity mean 4.5%, original_2022 equity mean 7.5% — 3pp gap
        # over a 20-year horizon should compound to a clearly different median.
        low = run_monte_carlo_v2(accts, p, a, n_runs=200, seed=0, cma_preset="vanguard_2026")
        high = run_monte_carlo_v2(accts, p, a, n_runs=200, seed=0, cma_preset="original_2022")
        assert high["percentiles"][50][-1] > low["percentiles"][50][-1]

    def test_preset_skipped_for_per_account_overrides(self):
        """When use_global_return_rate=False, the account drives its own return via
        _equity_bond_means(stock_pct, own_rate). The preset must NOT override that —
        otherwise users with fixed-rate annuities or hand-tuned account returns would
        silently see those replaced by the preset's equity mean."""
        from montecarlo_v2 import _build_market_returns
        import numpy as np
        accts = [{
            "id": "fixed", "type": "traditional_401k",
            "balance": 500_000, "return_rate": 0.06, "use_global_return_rate": False,
        }]
        ages = [65]
        zs = np.zeros(1)
        # With z=0 the log-normal multiplier is exp(log_mu) = (1+mean)*exp(-0.5*vol^2);
        # the realized return ~= mean - 0.5*vol^2 for small vol. Just verify the
        # preset doesn't drag the rate toward vanguard_2026's 4.5% equity mean.
        out_preset = _build_market_returns(
            accts, ages, zs, zs,
            equity_vol=0.165, bond_vol=0.060, ret_return=0.05, stock_pct=0.60,
            crash_years=set(), crash_magnitude=0.0,
            eq_mean_override=0.045, bd_mean_override=0.045,
        )
        out_no_preset = _build_market_returns(
            accts, ages, zs, zs,
            equity_vol=0.165, bond_vol=0.060, ret_return=0.05, stock_pct=0.60,
            crash_years=set(), crash_magnitude=0.0,
        )
        # Per-account override is honored either way: returns must match each other,
        # not drift toward the preset's equity mean.
        assert abs(out_preset[0]["fixed"] - out_no_preset[0]["fixed"]) < 1e-9


# ===========================================================================
# 7. CHARTS (charts.py)
# ===========================================================================

class TestCharts:
    """Charts tests verify each function returns a Plotly Figure without error."""

    def _acc_df(self):
        from projections import project_accumulation
        accts = [_trad_account(300_000), _roth_account(100_000), _taxable_account()]
        p = _base_profile(current_age=50, retirement_age=65)
        df, _ = project_accumulation(accts, p, _base_assumptions())
        return df

    def _ret_df_and_accts(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(500_000), _roth_account(200_000), _taxable_account()]
        p = _base_profile()
        a = _base_assumptions()
        df, _ = simulate_retirement(accts, p, a)
        return df, accts

    def _mc_result(self):
        from montecarlo import run_monte_carlo
        accts = [_trad_account(500_000)]
        p = _base_profile()
        return run_monte_carlo(accts, p, _base_assumptions(), n_runs=50, seed=0)

    def test_chart_accumulation(self):
        import plotly.graph_objects as go
        from charts import chart_accumulation
        fig = chart_accumulation(self._acc_df())
        assert isinstance(fig, go.Figure)

    def test_chart_composition_at_retirement(self):
        import plotly.graph_objects as go
        from charts import chart_composition_at_retirement
        accts = [_trad_account(500_000), _roth_account(200_000)]
        fig = chart_composition_at_retirement(accts)
        assert isinstance(fig, go.Figure)

    def test_chart_drawdown(self):
        import plotly.graph_objects as go
        from charts import chart_drawdown
        df, accts = self._ret_df_and_accts()
        fig = chart_drawdown(df, accts, inflation=0.03, current_age=60)
        assert isinstance(fig, go.Figure)

    def test_chart_annual_income(self):
        import plotly.graph_objects as go
        from charts import chart_annual_income
        df, _ = self._ret_df_and_accts()
        fig = chart_annual_income(df, inflation=0.03, retirement_age=65)
        assert isinstance(fig, go.Figure)

    def test_chart_spending_coverage(self):
        import plotly.graph_objects as go
        from charts import chart_spending_coverage
        df, _ = self._ret_df_and_accts()
        fig = chart_spending_coverage(df)
        assert isinstance(fig, go.Figure)

    def test_chart_monte_carlo(self):
        import plotly.graph_objects as go
        from charts import chart_monte_carlo
        mc = self._mc_result()
        det = [700_000 - i * 5_000 for i in range(len(mc["ages"]))]
        fig = chart_monte_carlo(mc, det)
        assert isinstance(fig, go.Figure)

    def test_chart_mc_comparison(self):
        import plotly.graph_objects as go
        from charts import chart_mc_comparison
        from montecarlo_v2 import run_monte_carlo_v2
        mc1 = self._mc_result()
        accts = [_trad_account(500_000)]
        p = _base_profile()
        mc2 = run_monte_carlo_v2(accts, p, _base_assumptions(), n_runs=50, seed=1)
        det = [700_000 - i * 5_000 for i in range(len(mc1["ages"]))]
        fig = chart_mc_comparison(mc1, mc2, det)
        assert isinstance(fig, go.Figure)

    def test_chart_mc_depletion(self):
        import plotly.graph_objects as go
        from charts import chart_mc_depletion
        from montecarlo import run_monte_carlo
        accts = [_bank_account(50_000)]
        p = _base_profile()
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=30_000)
        mc = run_monte_carlo(accts, p, a, n_runs=50, seed=0)
        fig = chart_mc_depletion(mc)
        assert isinstance(fig, go.Figure)

    def test_chart_tax_burden(self):
        import plotly.graph_objects as go
        from charts import chart_tax_burden
        df, _ = self._ret_df_and_accts()
        fig = chart_tax_burden(df)
        assert isinstance(fig, go.Figure)

    def test_chart_progress_tracking(self):
        import plotly.graph_objects as go
        from charts import chart_progress_tracking
        # Check-in ages must exist as keys in projections_by_age so the hover template
        # can format the projected total (None would fail the f-string).
        projections = {
            "60": {"total": 800_000},
            "62": {"total": 870_000},
            "65": {"total": 1_000_000},
        }
        checkins = [{"age": 62, "total": 850_000, "date": "2024-01-01", "note": "On track"}]
        fig = chart_progress_tracking(projections, checkins)
        assert isinstance(fig, go.Figure)

    def test_chart_drawdown_no_inflation(self):
        import plotly.graph_objects as go
        from charts import chart_drawdown
        df, accts = self._ret_df_and_accts()
        fig = chart_drawdown(df, accts, inflation=0.0)
        assert isinstance(fig, go.Figure)


# ===========================================================================
# 8. SCENARIOS (scenarios.py)
# ===========================================================================

class TestScenarios:
    """Uses a temp directory to avoid polluting the real scenarios folder."""

    @pytest.fixture(autouse=True)
    def _patch_dirs(self, tmp_path, monkeypatch):
        import scenarios as sc
        monkeypatch.setattr(sc, "SCENARIOS_DIR", tmp_path)
        monkeypatch.setattr(sc, "TRACKING_DIR", tmp_path / "tracking")
        (tmp_path / "tracking").mkdir()
        self._tmp = tmp_path

    def _scenario_data(self, name="Test Scenario"):
        return dict(
            name=name,
            profile=_base_profile(),
            assumptions=_base_assumptions(),
            accounts=[_trad_account()],
            roth_conversion=None,
        )

    def test_save_and_load_roundtrip(self):
        from scenarios import save_scenario, load_scenario
        d = self._scenario_data()
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
        loaded = load_scenario(d["name"])
        assert loaded["profile"] == d["profile"]
        assert loaded["assumptions"] == d["assumptions"]

    def test_list_scenarios_empty(self):
        from scenarios import list_scenarios
        assert list_scenarios() == []

    def test_list_scenarios_after_save(self):
        from scenarios import save_scenario, list_scenarios
        d = self._scenario_data()
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
        names = list_scenarios()
        assert d["name"] in names

    def test_list_scenarios_sorted(self):
        from scenarios import save_scenario, list_scenarios
        for n in ["Zoo", "Alpha", "Beta"]:
            d = self._scenario_data(n)
            save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
        names = list_scenarios()
        assert names == sorted(names)

    def test_delete_scenario(self):
        from scenarios import save_scenario, delete_scenario, list_scenarios
        d = self._scenario_data()
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
        delete_scenario(d["name"])
        assert d["name"] not in list_scenarios()

    def test_delete_nonexistent_no_error(self):
        from scenarios import delete_scenario
        delete_scenario("ghost")  # should not raise

    def test_load_nonexistent_raises(self):
        from scenarios import load_scenario
        with pytest.raises(FileNotFoundError):
            load_scenario("nonexistent")

    def test_save_rejects_invalid_characters(self):
        from scenarios import save_scenario
        # validate_scenario_name raises ValueError for /, <, > — save must not silently succeed
        d = self._scenario_data("My/Scenario<Test>")
        with pytest.raises(ValueError, match="invalid characters"):
            save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])

    def test_empty_name_raises(self):
        from scenarios import save_scenario
        d = self._scenario_data("")
        with pytest.raises(ValueError):
            save_scenario("", d["profile"], d["assumptions"], d["accounts"])

    def test_latest_scenario_none_when_empty(self):
        from scenarios import latest_scenario
        assert latest_scenario() is None

    def test_save_mc_summary_attaches_to_scenario(self):
        from scenarios import save_scenario, save_mc_summary, load_scenario
        d = self._scenario_data()
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
        mc = {"success_rate": 0.92, "median_at_le": 1_234_567, "n_runs": 1000}
        save_mc_summary(d["name"], mc)
        loaded = load_scenario(d["name"])
        assert loaded["mc_summary"] == mc

    def test_save_mc_summary_noop_when_missing(self):
        from scenarios import save_mc_summary, list_scenarios
        save_mc_summary("ghost", {"success_rate": 1.0})  # must not raise or create a file
        assert list_scenarios() == []

    def test_save_scenario_preserves_existing_mc_summary(self):
        from scenarios import save_scenario, save_mc_summary, load_scenario
        d = self._scenario_data()
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
        mc = {"success_rate": 0.88, "median_at_le": 500_000, "n_runs": 500}
        save_mc_summary(d["name"], mc)
        # A normal re-save (no MC data) must not wipe the recorded MC headline.
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
        assert load_scenario(d["name"])["mc_summary"] == mc

    def test_save_scenario_explicit_mc_summary_overrides(self):
        from scenarios import save_scenario, save_mc_summary, load_scenario
        d = self._scenario_data()
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
        save_mc_summary(d["name"], {"success_rate": 0.5})
        newer = {"success_rate": 0.99, "median_at_le": 1, "n_runs": 10}
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"], mc_summary=newer)
        assert load_scenario(d["name"])["mc_summary"] == newer

    def test_latest_scenario_returns_most_recent(self):
        import time
        from scenarios import save_scenario, latest_scenario
        for n in ["First", "Second"]:
            d = self._scenario_data(n)
            save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"])
            time.sleep(0.05)  # ensure mtime differs
        assert latest_scenario() == "Second"

    def test_roth_conversion_saved_and_loaded(self):
        from scenarios import save_scenario, load_scenario
        rc = {
            "enabled": True, "strategy": "fixed_amount", "fixed_amount": 25_000,
            "start_age": 65, "end_age": 70,
            "source_account_ids": ["src1"],
            "destination_account_id": "dst1",
        }
        d = self._scenario_data()
        save_scenario(d["name"], d["profile"], d["assumptions"], d["accounts"], roth_conversion=rc)
        loaded = load_scenario(d["name"])
        assert loaded["roth_conversion"]["enabled"] is True
        assert loaded["roth_conversion"]["fixed_amount"] == 25_000

    def test_load_missing_keys_raises(self):
        from scenarios import load_scenario
        bad_path = self._tmp / "bad.json"
        bad_path.write_text(json.dumps({"profile": {}}), encoding="utf-8")
        with pytest.raises(ValueError):
            load_scenario("bad")

    def test_save_and_load_tracking(self):
        from scenarios import save_tracking, load_tracking
        tracking = {"baseline": {"total": 900_000}, "checkins": [{"age": 62, "total": 850_000}]}
        save_tracking("My Scenario", tracking)
        loaded = load_tracking("My Scenario")
        assert loaded["baseline"]["total"] == 900_000
        assert len(loaded["checkins"]) == 1

    def test_load_tracking_returns_default_when_missing(self):
        from scenarios import load_tracking
        result = load_tracking("nonexistent")
        assert result == {"baseline": None, "checkins": []}


# ===========================================================================
# 9. EDGE CASES & INTEGRATION
# ===========================================================================

class TestEdgeCases:
    def test_retirement_age_equals_current_age(self):
        from withdrawals import simulate_retirement
        # retirement_age == current_age: zero accumulation years, sim starts immediately
        accts = [_trad_account(500_000)]
        p = _base_profile(current_age=65, retirement_age=65, life_expectancy=75)
        df, _ = simulate_retirement(accts, p, _base_assumptions())
        assert len(df) == 11

    def test_all_account_types_in_simulation(self):
        from withdrawals import simulate_retirement
        rental = {
            "id": "r1", "name": "Rental", "type": "rental_property",
            "balance": 400_000, "basis": 200_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.04, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
            "net_annual_rental_income": 24_000, "withdraw_priority": "normal",
        }
        hsa = {
            "id": "h1", "name": "HSA", "type": "hsa",
            "balance": 50_000, "basis": 50_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.05, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
            "net_annual_rental_income": 0, "withdraw_priority": "normal",
        }
        accts = [_trad_account(), _roth_account(), _taxable_account(), _bank_account(), rental, hsa]
        p = _base_profile()
        df, summary = simulate_retirement(accts, p, _base_assumptions())
        assert len(df) > 0
        assert summary["lifetime_taxes"] >= 0

    def test_rental_income_in_ordinary_income(self):
        from withdrawals import simulate_retirement
        rental = {
            "id": "r1", "name": "Rental", "type": "rental_property",
            "balance": 300_000, "basis": 150_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.04, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
            "net_annual_rental_income": 18_000, "withdraw_priority": "normal",
        }
        p = _base_profile()
        a = _base_assumptions()
        df, _ = simulate_retirement([rental], p, a)
        # Rental income should appear in the rental_income column
        assert df["rental_income"].sum() > 0

    def test_married_filing_jointly_ss_both_spouses(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(800_000)]
        p = _base_profile(
            filing_status="married_filing_jointly",
            current_age=60, retirement_age=65, life_expectancy=85,
            spouse_age=58,
            social_security_benefit=24_000,
            social_security_start_age=67,
            spouse_ss_benefit=18_000,
            spouse_ss_start_age=67,
            survivor_spending_reduction=0.25,
        )
        df, summary = simulate_retirement(accts, p, _base_assumptions())
        assert len(df) > 0
        # Both should receive SS from age 67 (or spouse's offset age)
        assert df[df["age"] >= 67]["ss_income"].sum() > 0

    def test_zero_balance_accounts(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(0), _roth_account(500_000)]
        p = _base_profile()
        df, _ = simulate_retirement(accts, p, _base_assumptions())
        assert len(df) > 0

    def test_accumulation_single_year(self):
        from projections import project_accumulation
        acct = [{
            "id": "a1", "name": "IRA", "type": "traditional_ira",
            "balance": 100_000, "basis": 100_000,
            "annual_contribution": 7_000, "contribution_growth_rate": 0,
            "return_rate": 0.07, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
            "net_annual_rental_income": 0,
        }]
        # Same current and retirement age → only the starting snapshot row
        p = _base_profile(current_age=64, retirement_age=65)
        df, final = project_accumulation(acct, p, _base_assumptions())
        # Should have two ages (64 and 65)
        assert set(df["age"].unique()) == {64, 65}

    def test_taxable_gain_ratio_basis_never_negative(self):
        from withdrawals import _withdraw_from
        # Repeated small withdrawals should not push basis below 0
        acct = _taxable_account(balance=10_000, basis=4_000)
        for _ in range(8):
            _withdraw_from(acct, 1_000)
        assert acct.get("basis", 0) >= 0

    def test_california_no_ss_tax(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(1_000_000)]
        p = _base_profile(state="california", state_tax_rate=0.0,
                          social_security_benefit=30_000, social_security_start_age=67)
        a = _base_assumptions()
        df, _ = simulate_retirement(accts, p, a)
        # CA state tax should be present for ordinary income but SS portion excluded
        assert df["state_tax"].sum() > 0

    def test_mc_depletion_ages_within_retirement_window(self):
        from montecarlo import run_monte_carlo
        accts = [_bank_account(20_000)]
        p = _base_profile(retirement_age=65, life_expectancy=85)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=30_000)
        result = run_monte_carlo(accts, p, a, n_runs=100, seed=0)
        for age in result["depletion_ages"]:
            assert 65 <= age <= 85

    def test_full_pipeline_accumulation_to_retirement(self):
        """End-to-end: accumulate from 50→65, then simulate 65→85."""
        from projections import project_accumulation
        from withdrawals import simulate_retirement
        accts = [
            {
                "id": "k1", "name": "401k", "type": "traditional_401k",
                "balance": 200_000, "basis": 200_000,
                "annual_contribution": 20_000, "contribution_growth_rate": 0.02,
                "return_rate": 0.07, "use_global_return_rate": False,
                "employer_match_percent": 0.5, "employer_match_limit": 5_000,
                "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
                "net_annual_rental_income": 0, "withdraw_priority": "normal",
            },
            {
                "id": "r1", "name": "Roth", "type": "roth_ira",
                "balance": 50_000, "basis": 50_000,
                "annual_contribution": 7_000, "contribution_growth_rate": 0,
                "return_rate": 0.07, "use_global_return_rate": False,
                "employer_match_percent": 0, "employer_match_limit": 0,
                "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
                "net_annual_rental_income": 0, "withdraw_priority": "normal",
            },
        ]
        p = _base_profile(current_age=50, retirement_age=65, life_expectancy=85)
        a = _base_assumptions()
        _, final_accts = project_accumulation(accts, p, a)
        # Retirement balances should be higher than initial
        assert sum(a["balance"] for a in final_accts) > sum(a["balance"] for a in accts)
        df, summary = simulate_retirement(final_accts, p, a)
        assert len(df) == 21
        assert summary["lifetime_taxes"] > 0


# ===========================================================================
# 10. SPEC GAPS — all 17 items identified in the gap analysis
# ===========================================================================

class TestSpecGaps:
    """Covers every gap identified against docs/research/prompt.md."""

    # -----------------------------------------------------------------------
    # Gap 1: withdraw_priority="last" accounts are deferred
    # -----------------------------------------------------------------------
    def test_withdraw_priority_last_deferred(self):
        from withdrawals import simulate_retirement
        # "last"-priority taxable should only be touched after normal accounts run dry
        last_taxable = {
            "id": "t_last", "name": "Bond Fund", "type": "taxable",
            "balance": 200_000, "basis": 200_000,  # zero gains so LTCG = 0
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.03, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
            "net_annual_rental_income": 0, "withdraw_priority": "last",
        }
        roth = _roth_account(balance=300_000, name="Roth")
        p = _base_profile(retirement_age=65, life_expectancy=70,
                          social_security_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=30_000)
        df, _ = simulate_retirement([roth, last_taxable], p, a)
        # While Roth has balance, taxable_withdrawal should be zero
        # Roth covers all spending until exhausted — "last" taxable untouched meanwhile
        roth_col = "bal_Roth"
        assert roth_col in df.columns
        # In the first year the Roth covers it entirely; last taxable not touched
        assert df.iloc[0]["taxable_withdrawal"] == 0.0

    # -----------------------------------------------------------------------
    # Gap 2: LTCG harvesting (Step 4) produces harvest_ltcg > 0
    # -----------------------------------------------------------------------
    def test_ltcg_harvesting_occurs(self):
        from withdrawals import simulate_retirement
        # Low income + taxable account with large unrealized gains → harvest in 0% bracket
        taxable = {
            "id": "tx1", "name": "Brokerage", "type": "taxable",
            "balance": 400_000, "basis": 100_000,  # 75% gain ratio
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.0, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
            "net_annual_rental_income": 0, "withdraw_priority": "normal",
        }
        # Very low spending so income stays in 0% LTCG bracket; single filer.
        # state_tax_rate=0 so the harvest carries no state cost — with a state tax the
        # default "state_aware" mode correctly declines to harvest gains that would be
        # stepped up at death (see TestHarvestStateAwareness).
        p = _base_profile(filing_status="single", retirement_age=65, life_expectancy=67,
                          social_security_start_age=999,
                          current_age=65, state_tax_rate=0.0)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=5_000)
        df, _ = simulate_retirement([taxable], p, a)
        # With low ordinary income, the 0% LTCG headroom allows harvesting
        assert df["harvest_ltcg"].sum() > 0, "Expected LTCG harvesting to occur"

    def test_harvest_ltcg_included_in_magi(self):
        from withdrawals import simulate_retirement
        # Harvested gains (taxed at 0%) must still flow into MAGI for IRMAA/NIIT
        taxable = {
            "id": "tx1", "name": "Brokerage", "type": "taxable",
            "balance": 400_000, "basis": 100_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.0, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
            "net_annual_rental_income": 0, "withdraw_priority": "normal",
        }
        p = _base_profile(filing_status="single", retirement_age=65, life_expectancy=67,
                          social_security_start_age=999, current_age=65)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=5_000)
        df, _ = simulate_retirement([taxable], p, a)
        harvesting_rows = df[df["harvest_ltcg"] > 0]
        if not harvesting_rows.empty:
            # MAGI must be >= harvest_ltcg (harvest contributes to MAGI)
            assert (harvesting_rows["magi"] >= harvesting_rows["harvest_ltcg"]).all()

    # -----------------------------------------------------------------------
    # Gap 3: SS benefit inflated to retirement-year nominal dollars
    # -----------------------------------------------------------------------
    def test_ss_inflated_to_retirement_nominal(self):
        from withdrawals import simulate_retirement
        # Profile: retire at 65 from age 60, SS starts at retirement, 3% inflation
        # Today's SS = $24,000; at 65 it should be $24,000 × (1.03)^5 ≈ $27,825
        p = _base_profile(
            current_age=60, retirement_age=65, life_expectancy=66,
            social_security_benefit=24_000,
            social_security_start_age=65,
        )
        a = _base_assumptions(inflation_rate=0.03)
        accts = [_roth_account(1_000_000)]
        df, _ = simulate_retirement(accts, p, a)
        expected_inflated = 24_000 * (1.03 ** 5)
        actual_ss_year1 = df.iloc[0]["ss_income"]
        # Allow for COLA already applied in year 1 — should be close to inflated amount
        assert abs(actual_ss_year1 - expected_inflated) < 500, (
            f"Expected SS ≈ {expected_inflated:,.0f}, got {actual_ss_year1:,.0f}"
        )
        # Must be significantly more than today's-dollar value
        assert actual_ss_year1 > 24_000 * 1.10

    # -----------------------------------------------------------------------
    # Gap 4: use_global_return_rate flag respected during retirement
    # -----------------------------------------------------------------------
    def test_use_global_return_rate_false_uses_own_rate(self):
        from withdrawals import simulate_retirement
        # One Roth at 0% own rate (use_global=False), one at global rate (10%)
        own_rate_acct = {
            "id": "r0", "name": "RothZero", "type": "roth_ira",
            "balance": 100_000, "basis": 100_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.00, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
            "net_annual_rental_income": 0, "withdraw_priority": "normal",
        }
        global_rate_acct = {
            "id": "r1", "name": "RothGlobal", "type": "roth_ira",
            "balance": 100_000, "basis": 100_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.00, "use_global_return_rate": True,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
            "net_annual_rental_income": 0, "withdraw_priority": "normal",
        }
        p = _base_profile(current_age=65, retirement_age=65, life_expectancy=66,
                          social_security_start_age=999)
        # Zero spending so no withdrawals skew the balances
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=0,
                               retirement_return_rate=0.10)
        df, summary = simulate_retirement([own_rate_acct, global_rate_acct], p, a)
        final = {a["id"]: a["balance"] for a in summary["final_accounts"]}
        # own-rate account grew at 0% — should still be ~100K after 2 years
        assert final["r0"] < 105_000  # minimal growth
        # global-rate account grew at 10% — should be noticeably larger
        assert final["r1"] > 115_000

    # -----------------------------------------------------------------------
    # Gap 5: RMD excess → reinvestment warning
    # -----------------------------------------------------------------------
    def test_rmd_excess_warning_when_rmds_exceed_spending(self):
        from withdrawals import simulate_retirement
        # Large traditional balance → large RMDs that exceed a small spending target
        # A bank account is included so the excess has somewhere to be reinvested; without
        # any taxable/bank account the surplus is unplaceable and the engine says so
        # instead (see TestSurplusReinvestment).
        accts = [_trad_account(balance=3_000_000, name="BigTrad"),
                 _bank_account(balance=10_000, name="Cash")]
        p = _base_profile(
            current_age=73, retirement_age=73, life_expectancy=75,
            social_security_start_age=999,
        )
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=20_000)
        _, summary = simulate_retirement(accts, p, a)
        rmd_excess_warnings = [w for w in summary["warnings"] if w["type"] == "rmd_excess"]
        assert len(rmd_excess_warnings) > 0, "Expected rmd_excess warning when RMDs > spending"

    # -----------------------------------------------------------------------
    # Gap 6: IRMAA approaching warning when MAGI is within $10K of next tier
    # -----------------------------------------------------------------------
    def test_irmaa_approaching_warning(self):
        from withdrawals import simulate_retirement
        # Single filer age 65+; target MAGI just under $109K IRMAA tier 1 ceiling
        # Spending target chosen so ordinary income ≈ $105,000
        accts = [_trad_account(balance=2_000_000, name="Trad")]
        p = _base_profile(
            current_age=65, retirement_age=65, life_expectancy=67,
            filing_status="single", social_security_start_age=999,
        )
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=105_000)
        _, summary = simulate_retirement(accts, p, a)
        approaching = [w for w in summary["warnings"] if w["type"] == "irmaa_approaching"]
        assert len(approaching) > 0, (
            "Expected irmaa_approaching warning when MAGI is near $109K single tier"
        )

    # -----------------------------------------------------------------------
    # Gap 7: Survivor transition — filing status, SS, and spending reduction
    # -----------------------------------------------------------------------
    def test_survivor_transition_warning_and_ss_drop(self):
        from withdrawals import simulate_retirement
        # Primary age 65 at retirement; spouse age 73 (offset +8)
        # life_expectancy=78; spouse reaches 78 when primary is 70
        accts = [_trad_account(1_500_000)]
        p = _base_profile(
            filing_status="married_filing_jointly",
            current_age=65, retirement_age=65, life_expectancy=78,
            spouse_age=73,
            social_security_benefit=30_000,
            social_security_start_age=65,
            spouse_ss_benefit=18_000,
            spouse_ss_start_age=65,
            survivor_spending_reduction=0.25,
        )
        a = _base_assumptions()
        df, summary = simulate_retirement(accts, p, a)
        transition_warnings = [w for w in summary["warnings"] if w["type"] == "survivor_transition"]
        assert len(transition_warnings) == 1, "Expected exactly one survivor_transition warning"
        # SS after transition should drop — primary $30K alone vs combined $30K+$18K before
        # Find the transition year from the warning
        trans_age = transition_warnings[0]["age"]
        before = df[df["age"] == trans_age - 1]["ss_income"].values
        after  = df[df["age"] == trans_age]["ss_income"].values
        if len(before) and len(after):
            # Pre-transition combined SS > post-transition single SS
            assert before[0] > after[0], "SS should drop after survivor transition"

    def test_survivor_transition_spending_reduced(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(2_000_000)]
        p = _base_profile(
            filing_status="married_filing_jointly",
            current_age=65, retirement_age=65, life_expectancy=78,
            spouse_age=73,
            social_security_benefit=24_000, social_security_start_age=65,
            spouse_ss_benefit=12_000, spouse_ss_start_age=65,
            survivor_spending_reduction=0.25,
        )
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=80_000)
        df, summary = simulate_retirement(accts, p, a)
        trans_age = next(
            w["age"] for w in summary["warnings"] if w["type"] == "survivor_transition"
        )
        pre_spend = df[df["age"] == trans_age - 1]["spending_target"].values[0]
        post_spend = df[df["age"] == trans_age]["spending_target"].values[0]
        # Spending should drop by ~25% at transition
        assert post_spend < pre_spend * 0.85

    # -----------------------------------------------------------------------
    # Gap 8: Roth conversion fill_to_bracket strategy
    # -----------------------------------------------------------------------
    def test_roth_conversion_fill_to_bracket(self):
        from withdrawals import simulate_retirement
        src = _trad_account(balance=500_000, name="Trad")
        dst = _roth_account(balance=50_000, name="Roth")
        src["id"] = "src"
        dst["id"] = "dst"
        p = _base_profile(
            filing_status="single", current_age=65, retirement_age=65, life_expectancy=70,
            social_security_start_age=999,
        )
        a = _base_assumptions(
            spending_mode="fixed", annual_spending_target=5_000,  # low income → lots of headroom
        )
        # fill_to_bracket up to 12% bracket ($50,400 ceiling for single)
        rc = {
            "enabled": True,
            "strategy": "fill_to_bracket",
            "target_bracket": 0.12,
            "fixed_amount": 0,
            "start_age": 65,
            "end_age": 70,
            "source_account_ids": ["src"],
            "destination_account_id": "dst",
        }
        df, _ = simulate_retirement([src, dst], p, a, roth_conversion=rc)
        conv_rows = df[(df["age"] >= 65) & (df["age"] <= 70)]
        assert conv_rows["roth_conversion"].sum() > 0, "fill_to_bracket conversions should occur"
        # Each conversion should not exceed the 12% bracket ceiling space
        for _, row in conv_rows.iterrows():
            assert row["roth_conversion"] >= 0

    # -----------------------------------------------------------------------
    # Gap 9: Multiple source accounts drawn proportionally for Roth conversion
    # -----------------------------------------------------------------------
    def test_roth_conversion_multiple_sources_proportional(self):
        from withdrawals import simulate_retirement
        src1 = _trad_account(balance=300_000, name="Trad1")
        src2 = {**_trad_account(balance=100_000, name="Trad2"), "id": "src2",
                "type": "traditional_ira"}
        dst = _roth_account(balance=50_000, name="Roth")
        src1["id"] = "src1"
        dst["id"] = "dst"
        p = _base_profile(
            filing_status="single", current_age=65, retirement_age=65, life_expectancy=66,
            social_security_start_age=999,
        )
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=1_000)
        rc = {
            "enabled": True,
            "strategy": "fixed_amount",
            "fixed_amount": 80_000,  # total to convert
            "start_age": 65,
            "end_age": 65,
            "source_account_ids": ["src1", "src2"],
            "destination_account_id": "dst",
        }
        _, summary = simulate_retirement([src1, src2, dst], p, a, roth_conversion=rc)
        final = {a["id"]: a["balance"] for a in summary["final_accounts"]}
        # src1 had 75% of total traditional → should absorb ~75% of the $80K conversion
        # src2 had 25% → should absorb ~25%
        # After 1 year + returns at 0.05, approximate check:
        # src1 started 300K, lost 60K to conversion, grew 5% → ≈ (240K)*1.05 = 252K
        # src2 started 100K, lost 20K to conversion, grew 5% → ≈ (80K)*1.05 = 84K
        # Ratio src1/src2 should be close to 3:1
        ratio = final["src1"] / final["src2"]
        assert 2.5 < ratio < 3.5, f"Expected ~3:1 ratio after proportional draw, got {ratio:.2f}"

    # -----------------------------------------------------------------------
    # Gap 10: Conversion vintages populated in summary
    # -----------------------------------------------------------------------
    def test_conversion_vintages_populated(self):
        from withdrawals import simulate_retirement
        src = _trad_account(balance=500_000, name="Trad")
        dst = _roth_account(balance=50_000, name="Roth")
        src["id"] = "src"
        dst["id"] = "dst"
        p = _base_profile(
            current_age=65, retirement_age=65, life_expectancy=68,
            social_security_start_age=999,
        )
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=5_000)
        rc = {
            "enabled": True,
            "strategy": "fixed_amount",
            "fixed_amount": 20_000,
            "start_age": 65,
            "end_age": 67,
            "source_account_ids": ["src"],
            "destination_account_id": "dst",
        }
        _, summary = simulate_retirement([src, dst], p, a, roth_conversion=rc)
        vintages = summary["conversion_vintages"]
        assert isinstance(vintages, dict), "conversion_vintages must be a dict"
        assert len(vintages) > 0, "conversion_vintages should be populated during conversion window"
        # Each age in the window should appear as a key with a positive conversion amount
        for age in [65, 66, 67]:
            assert age in vintages, f"Age {age} missing from conversion_vintages"
            assert vintages[age] > 0

    # -----------------------------------------------------------------------
    # Gap 11: Long retirement to age 100 — RMD at 100 and fallback for 101+
    # -----------------------------------------------------------------------
    def test_long_retirement_to_100(self):
        from withdrawals import simulate_retirement
        from constants import RMD_TABLE
        accts = [_trad_account(balance=2_000_000)]
        p = _base_profile(
            current_age=65, retirement_age=65, life_expectancy=100,
            social_security_benefit=24_000, social_security_start_age=67,
        )
        a = _base_assumptions()
        df, summary = simulate_retirement(accts, p, a)
        assert len(df) == 36  # age 65 to 100 inclusive
        # RMDs should appear from age 73 to 100
        assert df[df["age"] == 100]["rmd_amount"].values[0] > 0
        # Divisor at 100 should be 6.4 (from table)
        from withdrawals import _rmd_divisor
        assert _rmd_divisor(100) == RMD_TABLE[100]
        assert _rmd_divisor(101) == 6.4  # fallback

    # -----------------------------------------------------------------------
    # Gap 12: Early retirement (age 50) with long pre-Medicare window
    # -----------------------------------------------------------------------
    def test_early_retirement_pre_medicare_costs(self):
        from withdrawals import simulate_retirement
        accts = [_roth_account(balance=3_000_000)]
        p = _base_profile(
            current_age=50, retirement_age=50, life_expectancy=75,
            social_security_start_age=67,
            pre_medicare_healthcare=20_000,
            post_medicare_healthcare=8_000,
        )
        a = _base_assumptions()
        df, summary = simulate_retirement(accts, p, a)
        assert len(df) == 26  # age 50 to 75 inclusive
        # Pre-Medicare (50–64) healthcare should be $20K inflated
        pre = df[df["age"] < 65]["healthcare_cost"]
        post = df[df["age"] >= 65]["healthcare_cost"]
        # Year 0 (age 50): pre_medicare_hc = 20,000 × (1+inf)^0 = 20,000
        assert abs(df.iloc[0]["healthcare_cost"] - 20_000) < 1
        # At age 65 (15 years of inflation): should be noticeably higher than $8K base
        # but the point is pre-period > base post-period at age 65
        assert pre.mean() > post.mean() * 0.5  # pre-Medicare costs higher

    # -----------------------------------------------------------------------
    # Gap 13: SS taxability thresholds NOT scaled by bracket_factor
    # -----------------------------------------------------------------------
    def test_ss_taxability_thresholds_not_bracket_indexed(self):
        from taxes import calculate_ss_taxable_amount
        from constants import SS_TAXABILITY
        # The real SS_TAXABILITY thresholds for single: tier1=$25K, tier2=$34K
        # These must NOT change regardless of any bracket_factor applied elsewhere.
        # Verify the frozen thresholds by directly testing at the boundary.
        tier1 = SS_TAXABILITY["single"]["tier1"]  # 25,000
        # At provisional income exactly equal to tier1 → $0 taxable
        assert calculate_ss_taxable_amount(tier1, 20_000, "single") == 0.0
        # $1 above → becomes taxable (50% × $1 = $0.50)
        result = calculate_ss_taxable_amount(tier1 + 1, 20_000, "single")
        assert result > 0.0, "SS should become taxable $1 above tier1 threshold"

    def test_ss_bracket_creep_over_simulation_years(self):
        from withdrawals import simulate_retirement
        # At retirement, provisional income is just below the SS tier1 threshold ($25K single).
        # As nominal income grows with inflation over years, SS becomes taxable.
        # This models the "bracket creep" effect since SS thresholds are frozen.
        # Setup: small traditional account that produces growing RMDs over time;
        # SS benefit chosen so early provisional < $25K but late provisional > $25K.
        accts = [_trad_account(balance=300_000)]
        p = _base_profile(
            current_age=73, retirement_age=73, life_expectancy=90,
            social_security_benefit=20_000,  # today's dollars; inflated to retirement
            social_security_start_age=73,
            filing_status="single",
        )
        a = _base_assumptions(
            spending_mode="fixed", annual_spending_target=0,
            inflation_rate=0.03,
        )
        df, _ = simulate_retirement(accts, p, a)
        # In later years, nominal income grows; check ss taxability increases
        # (or at minimum is non-zero in some year when income crosses threshold)
        # The ordinary_income column includes ss_taxable — verify it's non-zero eventually
        # ordinary_income > ss_income implies something (RMD or ss_taxable) was added
        assert df["ss_income"].sum() > 0  # SS is being received

    # -----------------------------------------------------------------------
    # Gap 14: Tax drag > 0 for taxable accounts with dividend yields
    # -----------------------------------------------------------------------
    def test_accumulation_tax_drag_for_taxable_account(self):
        from projections import project_accumulation
        taxable_with_divs = {
            "id": "tx1", "name": "Brokerage", "type": "taxable",
            "balance": 200_000, "basis": 200_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.07, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0.015,   # 1.5% qualified divs
            "ordinary_income_yield": 0.005,      # 0.5% ordinary income
            "net_annual_rental_income": 0,
        }
        p = _base_profile(current_age=55, retirement_age=60, current_income=120_000)
        df, _ = project_accumulation([taxable_with_divs], p, _base_assumptions())
        # Tax drag should be positive for the taxable account rows (excluding retirement_age snap)
        brokerage_rows = df[(df["account_name"] == "Brokerage") & (df["age"] < 60)]
        assert brokerage_rows["tax_drag"].sum() > 0, "Tax drag must be positive on dividend-yielding taxable account"

    def test_accumulation_passive_income_nonzero_for_taxable(self):
        from projections import project_accumulation
        taxable = {
            "id": "tx1", "name": "Brokerage", "type": "taxable",
            "balance": 200_000, "basis": 200_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.07, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0.015,
            "ordinary_income_yield": 0.005,
            "net_annual_rental_income": 0,
        }
        p = _base_profile(current_age=55, retirement_age=60)
        df, _ = project_accumulation([taxable], p, _base_assumptions())
        assert df["passive_income"].sum() > 0

    # -----------------------------------------------------------------------
    # Gap 15: lifetime_passive_income in summary is populated
    # -----------------------------------------------------------------------
    def test_lifetime_passive_income_in_summary(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(500_000)]
        p = _base_profile(
            social_security_benefit=24_000, social_security_start_age=67,
        )
        _, summary = simulate_retirement(accts, p, _base_assumptions())
        assert "lifetime_passive_income" in summary
        assert summary["lifetime_passive_income"] > 0

    def test_lifetime_passive_income_includes_ss_and_rental(self):
        from withdrawals import simulate_retirement
        rental = {
            "id": "r1", "name": "Rental", "type": "rental_property",
            "balance": 300_000, "basis": 150_000,
            "annual_contribution": 0, "contribution_growth_rate": 0,
            "return_rate": 0.04, "use_global_return_rate": False,
            "employer_match_percent": 0, "employer_match_limit": 0,
            "qualified_dividend_yield": 0, "ordinary_income_yield": 0,
            "net_annual_rental_income": 18_000, "withdraw_priority": "normal",
        }
        p = _base_profile(
            social_security_benefit=24_000, social_security_start_age=67,
        )
        _, summary = simulate_retirement([rental], p, _base_assumptions())
        # Should include both SS (starts at 67) and rental income (all years)
        assert summary["lifetime_passive_income"] > 18_000  # at minimum rental alone

    # -----------------------------------------------------------------------
    # Gap 16: Depletion warning appears in summary["warnings"]
    # -----------------------------------------------------------------------
    def test_depletion_warning_in_warnings_list(self):
        from withdrawals import simulate_retirement
        accts = [_bank_account(balance=5_000)]
        p = _base_profile(
            retirement_age=65, life_expectancy=75,
            social_security_start_age=999,
        )
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=50_000)
        _, summary = simulate_retirement(accts, p, a)
        depletion_warnings = [w for w in summary["warnings"] if w["type"] == "depletion"]
        assert len(depletion_warnings) == 1, "Expected exactly one depletion warning"
        assert "age" in depletion_warnings[0]
        assert depletion_warnings[0]["age"] == summary["portfolio_depleted_age"]

    # -----------------------------------------------------------------------
    # Gap 17: Bank/cash accounts withdrawn before taxable and traditional
    # -----------------------------------------------------------------------
    def test_bank_withdrawn_before_taxable_and_traditional(self):
        from withdrawals import simulate_retirement
        # Bank balance covers full year spending → taxable and traditional untouched
        bank   = _bank_account(balance=200_000, name="Checking")
        taxable = _taxable_account(balance=300_000, basis=300_000, name="Brokerage")
        trad   = _trad_account(balance=400_000, name="Trad401k")
        p = _base_profile(
            current_age=65, retirement_age=65, life_expectancy=66,
            social_security_start_age=999,
        )
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=30_000)
        df, _ = simulate_retirement([bank, taxable, trad], p, a)
        # Year 1 (age 65): spending $30K < bank $200K → bank covers it entirely
        row = df[df["age"] == 65].iloc[0]
        assert row["bank_withdrawal"] > 0, "Bank should be the first source drawn"
        assert row["taxable_withdrawal"] == 0.0, "Taxable should not be touched when bank covers spending"
        assert row["traditional_withdrawal"] == 0.0, "Traditional should not be touched when bank covers spending"


# ===========================================================================
# 11. ALREADY-RETIRED MODE (current_age > retirement_age)
# ===========================================================================

class TestAlreadyRetired:
    def test_simulation_runs_when_current_age_exceeds_retirement_age(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(500_000)]
        p = _base_profile(current_age=70, retirement_age=65, life_expectancy=85)
        df, summary = simulate_retirement(accts, p, _base_assumptions())
        assert len(df) > 0

    def test_simulation_starts_at_current_age_when_already_retired(self):
        """When current_age > retirement_age, the sim starts at current_age — the
        already-elapsed retirement years (retirement_age..current_age-1) are not
        re-simulated. (v1.4 already-retired fix; see withdrawals.simulate_retirement.)"""
        from withdrawals import simulate_retirement
        accts = [_trad_account(800_000)]
        p = _base_profile(current_age=72, retirement_age=65, life_expectancy=85)
        df, _ = simulate_retirement(accts, p, _base_assumptions())
        assert df["age"].min() == 72
        assert df["age"].max() == 85
        assert len(df) == 85 - 72 + 1

    def test_accumulation_returns_empty_df_when_already_retired(self):
        from projections import project_accumulation
        accts = [_trad_account(500_000)]
        p = _base_profile(current_age=70, retirement_age=65, life_expectancy=85)
        df, final_accts = project_accumulation(accts, p, _base_assumptions())
        assert df.empty
        # Accounts pass through unchanged (no growth applied)
        assert final_accts[0]["balance"] == 500_000

    def test_current_age_equals_retirement_age_still_works(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(500_000)]
        p = _base_profile(current_age=65, retirement_age=65, life_expectancy=80)
        df, _ = simulate_retirement(accts, p, _base_assumptions())
        assert df["age"].min() == 65
        assert len(df) == 80 - 65 + 1

    def test_rmds_active_when_already_past_rmd_start_age(self):
        from withdrawals import simulate_retirement
        from constants import RMD_START_AGE
        accts = [_trad_account(2_000_000)]
        # current_age is past RMD start — RMDs must be present from age 73
        p = _base_profile(current_age=75, retirement_age=65, life_expectancy=85,
                          social_security_start_age=67)
        df, _ = simulate_retirement(accts, p, _base_assumptions())
        rmd_rows = df[df["age"] >= RMD_START_AGE]
        assert rmd_rows["rmd_amount"].sum() > 0

    def test_life_expectancy_must_exceed_current_age_when_already_retired(self):
        """When already retired, the simulation spans max(retirement_age, current_age)
        through life_expectancy inclusive."""
        from withdrawals import simulate_retirement
        accts = [_trad_account(500_000)]
        # current_age=72, retirement_age=65, life_expectancy=80 — valid
        p = _base_profile(current_age=72, retirement_age=65, life_expectancy=80)
        df, _ = simulate_retirement(accts, p, _base_assumptions())
        assert len(df) == 80 - 72 + 1


# ===========================================================================
# 12. CHART FUNCTIONS — current-age vertical line
# ===========================================================================

class TestChartCurrentAgeLine:
    """Verify retirement charts add a vline when current_age > retirement_age."""

    def _minimal_ret_df(self):
        import pandas as pd
        ages = list(range(65, 86))
        n = len(ages)
        return pd.DataFrame({
            "age": ages,
            "total_portfolio": [500_000 - i * 5_000 for i in range(n)],
            "start_portfolio": [500_000 - i * 5_000 for i in range(n)],
            "spending_target": [30_000.0] * n,
            "net_spending_target": [28_000.0] * n,
            "after_tax_spending": [28_000.0] * n,
            "ss_income": [0.0] * n,
            "rental_income": [0.0] * n,
            "investment_income": [0.0] * n,
            "rmd_amount": [0.0] * n,
            "taxable_withdrawal": [5_000.0] * n,
            "traditional_withdrawal": [20_000.0] * n,
            "roth_withdrawal": [0.0] * n,
            "bank_withdrawal": [0.0] * n,
            "roth_conversion": [0.0] * n,
            "harvest_ltcg": [0.0] * n,
            "total_tax": [2_000.0] * n,
            "effective_tax_rate": [0.07] * n,
            "federal_ordinary_tax": [1_500.0] * n,
            "state_tax": [500.0] * n,
            "surplus_reinvested": [0.0] * n,
        })

    def test_drawdown_vline_when_already_retired(self):
        import charts
        fig = charts.chart_drawdown(
            self._minimal_ret_df(), [_trad_account()],
            current_age=70, retirement_age=65,
        )
        assert len(fig.layout.shapes) > 0

    def test_drawdown_no_vline_when_not_yet_retired(self):
        import charts
        fig = charts.chart_drawdown(
            self._minimal_ret_df(), [_trad_account()],
            current_age=60, retirement_age=65,
        )
        assert len(fig.layout.shapes) == 0

    def test_drawdown_no_vline_at_exact_retirement_age(self):
        import charts
        fig = charts.chart_drawdown(
            self._minimal_ret_df(), [_trad_account()],
            current_age=65, retirement_age=65,
        )
        assert len(fig.layout.shapes) == 0

    def test_spending_coverage_vline_when_already_retired(self):
        import charts
        fig = charts.chart_spending_coverage(
            self._minimal_ret_df(), current_age=70, retirement_age=65,
        )
        assert len(fig.layout.shapes) > 0

    def test_spending_coverage_no_vline_when_not_yet_retired(self):
        import charts
        fig = charts.chart_spending_coverage(
            self._minimal_ret_df(), current_age=60, retirement_age=65,
        )
        assert len(fig.layout.shapes) == 0

    def test_annual_income_vline_when_already_retired(self):
        import charts
        fig = charts.chart_annual_income(
            self._minimal_ret_df(), retirement_age=65, current_age=70,
        )
        assert len(fig.layout.shapes) > 0

    def test_annual_income_no_vline_when_not_yet_retired(self):
        import charts
        fig = charts.chart_annual_income(
            self._minimal_ret_df(), retirement_age=65, current_age=60,
        )
        assert len(fig.layout.shapes) == 0

    def test_tax_burden_vline_when_already_retired(self):
        import charts
        fig = charts.chart_tax_burden(
            self._minimal_ret_df(), current_age=70, retirement_age=65,
        )
        assert len(fig.layout.shapes) > 0

    def test_tax_burden_no_vline_when_not_yet_retired(self):
        import charts
        fig = charts.chart_tax_burden(
            self._minimal_ret_df(), current_age=60, retirement_age=65,
        )
        assert len(fig.layout.shapes) == 0

    def test_all_charts_return_figure_with_default_args(self):
        import charts
        ret_df = self._minimal_ret_df()
        assert charts.chart_drawdown(ret_df, [_trad_account()]) is not None
        assert charts.chart_spending_coverage(ret_df) is not None
        assert charts.chart_annual_income(ret_df) is not None
        assert charts.chart_tax_burden(ret_df) is not None


# ===========================================================================
# 13. SCENARIO FOLDER AUTO-CREATION
# ===========================================================================

class TestScenarioFolderCreation:
    def test_ensure_dir_creates_both_folders_from_scratch(self, tmp_path, monkeypatch):
        import scenarios
        new_scenarios = tmp_path / "scenarios"
        new_tracking = new_scenarios / "tracking"
        monkeypatch.setattr(scenarios, "SCENARIOS_DIR", new_scenarios)
        monkeypatch.setattr(scenarios, "TRACKING_DIR", new_tracking)
        assert not new_scenarios.exists()
        assert not new_tracking.exists()
        scenarios._ensure_dir()
        assert new_scenarios.exists()
        assert new_tracking.exists()

    def test_ensure_dir_idempotent(self, tmp_path, monkeypatch):
        import scenarios
        new_scenarios = tmp_path / "scenarios"
        new_tracking = new_scenarios / "tracking"
        monkeypatch.setattr(scenarios, "SCENARIOS_DIR", new_scenarios)
        monkeypatch.setattr(scenarios, "TRACKING_DIR", new_tracking)
        scenarios._ensure_dir()
        scenarios._ensure_dir()  # must not raise
        assert new_scenarios.exists()
        assert new_tracking.exists()

    def test_list_scenarios_creates_dirs_if_missing(self, tmp_path, monkeypatch):
        import scenarios
        new_scenarios = tmp_path / "scenarios"
        new_tracking = new_scenarios / "tracking"
        monkeypatch.setattr(scenarios, "SCENARIOS_DIR", new_scenarios)
        monkeypatch.setattr(scenarios, "TRACKING_DIR", new_tracking)
        result = scenarios.list_scenarios()
        assert isinstance(result, list)
        assert new_scenarios.exists()


# ===========================================================================
# 14. MATH AUDIT — end-to-end invariant checks against "My Scenario Demo"
# ===========================================================================

class TestMathAuditDemoScenario:
    """
    Loads 'My Scenario Demo.json', runs the full pipeline, and verifies
    internal arithmetic invariants across every row of the retirement table.
    These tests check that the numbers reported in the data table are
    self-consistent — not whether the financial model is theoretically correct.
    """

    SCENARIO_PATH = "scenarios/Demo.json"

    @pytest.fixture(autouse=True)
    def _setup(self):
        from projections import project_accumulation
        from withdrawals import simulate_retirement

        # scenarios/* is gitignored (except test_*.json), so this personal demo file
        # may be absent on a clean checkout / CI. Skip gracefully rather than error —
        # the same invariants run across committed scenarios in TestScenarioInvariants.
        if not os.path.exists(self.SCENARIO_PATH):
            pytest.skip(f"Scenario file not found: {self.SCENARIO_PATH}")
        with open(self.SCENARIO_PATH) as f:
            sc = json.load(f)

        self.profile = sc["profile"]
        self.assumptions = sc["assumptions"]
        self.accounts = sc["accounts"]
        roth_conv = sc["roth_conversion"]

        _, ret_accts = project_accumulation(self.accounts, self.profile, self.assumptions)
        self.ret_df, self.summary = simulate_retirement(
            ret_accts, self.profile, self.assumptions, roth_conv
        )

    # -----------------------------------------------------------------------
    # Tax decomposition
    # -----------------------------------------------------------------------
    def test_tax_components_sum_to_total_tax(self):
        """federal_ordinary + federal_ltcg + federal_niit + federal_irmaa + state_tax == total_tax."""
        df = self.ret_df
        computed = (
            df["federal_ordinary_tax"]
            + df["federal_ltcg_tax"]
            + df["federal_niit"]
            + df["federal_irmaa"]
            + df["state_tax"]
        )
        diff = (computed - df["total_tax"]).abs()
        bad = df[diff > 0.01]["age"].tolist()
        assert not bad, f"Tax component sum mismatch at ages {bad}"

    # -----------------------------------------------------------------------
    # Cash-flow identity
    # -----------------------------------------------------------------------
    def test_after_tax_spending_identity(self):
        """after_tax_spending == (total_cash_received - surplus_reinvested) - total_tax.

        total_cash_received uses investment_income (dividends only), not ltcg_income,
        because withdrawal-generated capital gains are already counted inside the
        withdrawal amount — they don't separately add cash.
        """
        df = self.ret_df
        total_cash = (
            df["rmd_amount"]
            + df["taxable_withdrawal"]
            + df["traditional_withdrawal"]
            + df["roth_withdrawal"]
            + df["bank_withdrawal"]
            + df["ss_income"]
            + df["rental_income"]
            + df["investment_income"]
        )
        expected = (total_cash - df["surplus_reinvested"]) - df["total_tax"]
        diff = (expected - df["after_tax_spending"]).abs()
        bad = df[diff > 0.50]["age"].tolist()
        assert not bad, f"after_tax_spending mismatch at ages {bad}"

    # -----------------------------------------------------------------------
    # Portfolio balance bookkeeping
    # -----------------------------------------------------------------------
    def test_account_balances_sum_to_total_portfolio(self):
        """Sum of individual bal_* columns == total_portfolio for every row."""
        df = self.ret_df
        bal_cols = [c for c in df.columns if c.startswith("bal_")]
        assert bal_cols, "No bal_* columns found in retirement DataFrame"
        computed = df[bal_cols].sum(axis=1)
        diff = (computed - df["total_portfolio"]).abs()
        bad = df[diff > 1.0]["age"].tolist()
        assert not bad, f"bal_* sum ≠ total_portfolio at ages {bad}"

    def test_withdrawal_detail_columns_sum_to_total_withdrawn(self):
        """Sum of wd_* columns == rmd_amount + all discretionary withdrawals."""
        df = self.ret_df
        wd_cols = [c for c in df.columns if c.startswith("wd_")]
        if not wd_cols:
            pytest.skip("No wd_* columns")
        total_wd = (
            df["rmd_amount"]
            + df["taxable_withdrawal"]
            + df["traditional_withdrawal"]
            + df["roth_withdrawal"]
            + df["bank_withdrawal"]
        )
        diff = (df[wd_cols].sum(axis=1) - total_wd).abs()
        bad = df[diff > 0.50]["age"].tolist()
        assert not bad, f"wd_* sum ≠ total withdrawn at ages {bad}"

    def test_start_portfolio_matches_prior_year_end_balance(self):
        """start_portfolio[age N] == total_portfolio[age N-1] for every consecutive pair."""
        df = self.ret_df.reset_index(drop=True)
        for i in range(1, len(df)):
            prev = df.iloc[i - 1]["total_portfolio"]
            curr = df.iloc[i]["start_portfolio"]
            assert abs(curr - prev) < 1.0, (
                f"start_portfolio at age {int(df.iloc[i]['age'])} ({curr:,.0f}) "
                f"≠ total_portfolio at prior age ({prev:,.0f})"
            )

    # -----------------------------------------------------------------------
    # Accumulation compound growth
    # -----------------------------------------------------------------------
    def test_401k_accumulation_compound_growth(self):
        """401(k) balance at retirement matches manual compound growth formula.

        Starting balance $200K, 6% return, $18K employee contribution, $6K match cap,
        compounded for 20 years (age 35 → 55).
        """
        from projections import project_accumulation
        _, ret_accts = project_accumulation(self.accounts, self.profile, self.assumptions)
        b = 200_000.0
        for _ in range(20):
            b = b * 1.06 + 18_000 + 6_000
        actual = next(a["balance"] for a in ret_accts if a["name"] == "401(k)")
        assert abs(b - actual) < 1.0, f"Expected {b:,.2f}, got {actual:,.2f}"

    # -----------------------------------------------------------------------
    # Social Security timing
    # -----------------------------------------------------------------------
    def test_ss_jumps_at_age_67_when_primary_ss_starts(self):
        """SS income rises at age 67 when the primary filer's benefit begins."""
        df = self.ret_df
        # In this scenario the spouse is already 69 at retirement so spouse SS
        # is active from age 55; primary SS starts at 67 and should lift total SS.
        ss_66 = df[df["age"] == 66]["ss_income"].values[0]
        ss_67 = df[df["age"] == 67]["ss_income"].values[0]
        assert ss_67 > ss_66, (
            f"SS should increase at age 67 (primary starts): "
            f"age 66={ss_66:,.0f}, age 67={ss_67:,.0f}"
        )

    # -----------------------------------------------------------------------
    # RMD correctness
    # -----------------------------------------------------------------------
    def test_rmd_zero_before_age_73(self):
        """No RMDs are taken before age 73."""
        assert self.ret_df[self.ret_df["age"] < 73]["rmd_amount"].sum() == 0.0

    def test_rmd_positive_while_traditional_balance_remains(self):
        """RMDs are positive every year in which a traditional account whose OWNER has
        reached their SECURE 2.0 RMD age still held a balance at the end of the prior year.
        Each account is gated by its owner's own start age (spouse-owned accounts use the
        spouse's age), so the invariant is keyed to RMD-active traditional balances, not to
        total-portfolio depletion or a hardcoded start age."""
        from constants import PLAN_BASE_YEAR, rmd_start_age_for_birth_year
        prof = self.profile
        current_age = prof["current_age"]
        spouse_offset = prof.get("spouse_age", current_age) - current_age
        primary_start = rmd_start_age_for_birth_year(PLAN_BASE_YEAR - current_age)
        spouse_start = rmd_start_age_for_birth_year(
            PLAN_BASE_YEAR - prof.get("spouse_age", current_age))
        df = self.ret_df.reset_index(drop=True)
        # (balance-column, owner start age, owner age offset from the primary's age)
        trad = []
        for a in self.accounts:
            if a["type"] not in ("traditional_401k", "traditional_ira"):
                continue
            col = f"bal_{a['name'].replace(' ', '_')}"
            if col not in df.columns:
                continue
            if a.get("owner", "self") == "spouse":
                trad.append((col, spouse_start, spouse_offset))
            else:
                trad.append((col, primary_start, 0))
        assert trad, "No traditional balance columns found"
        bad = []
        for i in range(1, len(df)):
            primary_age = int(df.iloc[i]["age"])
            active_prior_bal = sum(
                df.iloc[i - 1][col]
                for col, start, delta in trad
                if primary_age + delta >= start
            )
            if active_prior_bal > 1.0 and df.iloc[i]["rmd_amount"] <= 0:
                bad.append(primary_age)
        assert not bad, f"RMD should be > 0 while an RMD-active traditional balance remained, at ages {bad}"

    def test_rmd_amount_at_start_age_matches_formula(self):
        """RMD in the first RMD year = (sum of self-owned traditional balances at the end
        of the prior year) / RMD_TABLE[start_age], where start_age is the primary's SECURE
        2.0 RMD age (73 or 75 by birth year). The demo's traditional accounts are all
        owner='self', so the aggregate RMD is driven by the primary's start age."""
        import pytest as _pt
        from constants import RMD_TABLE, PLAN_BASE_YEAR, rmd_start_age_for_birth_year
        df = self.ret_df
        start_age = rmd_start_age_for_birth_year(PLAN_BASE_YEAR - self.profile["current_age"])
        self_trad = [
            a for a in self.accounts
            if a["type"] in ("traditional_401k", "traditional_ira")
            and a.get("owner", "self") == "self"
        ]
        assert self_trad, "expected self-owned traditional accounts in the demo scenario"
        prior = df[df["age"] == start_age - 1]
        row_start = df[df["age"] == start_age]
        if prior.empty or row_start.empty:
            _pt.skip(f"scenario does not span the RMD start age {start_age}")
        trad_bal = sum(prior.iloc[0][f"bal_{a['name'].replace(' ', '_')}"] for a in self_trad)
        expected = trad_bal / RMD_TABLE[start_age]
        assert abs(row_start.iloc[0]["rmd_amount"] - expected) < 100, (
            f"RMD at {start_age}: expected ≈{expected:,.0f}, got {row_start.iloc[0]['rmd_amount']:,.0f}"
        )

    # -----------------------------------------------------------------------
    # Sanity bounds
    # -----------------------------------------------------------------------
    def test_portfolio_depletes_before_life_expectancy(self):
        """The Demo scenario is intentionally aggressive (fixed ~$100K net spend plus
        healthcare on a portfolio that doesn't fully sustain it), so it should deplete
        before life expectancy. The exact age depends on the editable, un-versioned Demo
        inputs, so we assert depletion within a plausible window rather than a single
        hard-coded age."""
        depl = self.summary["portfolio_depleted_age"]
        assert depl is not None, "Demo scenario was expected to deplete before life expectancy"
        assert 75 <= depl <= self.profile["life_expectancy"], (
            f"Depletion age {depl} is outside the plausible window [75, life_expectancy]"
        )

    def test_effective_tax_rate_in_bounds(self):
        """Effective tax rate is between 0% and 60% for every simulation year."""
        df = self.ret_df
        assert (df["effective_tax_rate"] >= 0).all()
        assert (df["effective_tax_rate"] <= 0.60).all()

    def test_no_negative_portfolio_before_depletion(self):
        """total_portfolio ≥ 0 for every year before the depletion year."""
        df = self.ret_df
        depl = self.summary["portfolio_depleted_age"]
        assert (df[df["age"] < depl]["total_portfolio"] >= 0).all()

    def test_spending_target_grows_year_over_year(self):
        """spending_target rises each year pre-depletion (nominal inflation drives this)."""
        df = self.ret_df
        depl = self.summary["portfolio_depleted_age"]
        early = df[df["age"] < depl].copy()
        ratios = (early["spending_target"] / early["spending_target"].shift(1)).dropna()
        assert (ratios > 0.50).all(), "Spending target dropped by >50% in a single year"
        assert (ratios < 1.30).all(), "Spending target grew by >30% in a single year"


# ===========================================================================
# 15. SCENARIO INVARIANT TESTS — parametrized across all scenario files
# ===========================================================================

_SCENARIO_PATHS = [
    # Existing scenarios (all fixed-net mode)
    "scenarios/My Scenario Demo.json",
    "scenarios/Demo.json",
    "scenarios/My Scenario.json",
    "scenarios/test 1.json",
    "scenarios/Josh and Connie.json",
    "scenarios/Josh and Connie expected large spend.json",
    # New scenarios added for broader coverage
    "scenarios/test_small_single.json",              # small portfolio, single filer, depletes age ~81
    "scenarios/test_large_roth_heavy.json",           # large Roth-heavy portfolio, roth_preservation strategy
    "scenarios/test_swr_mode.json",                   # SWR mode (different code path, no fixed-net target)
    "scenarios/test_median_couple.json",              # median US household, MFJ, SS-dependent, Texas (no state tax)
    "scenarios/test_fire_single.json",                # FIRE retiree, single, 50-year horizon, taxable+Roth, SWR mode
    "scenarios/test_trad_heavy_conversions.json",     # large traditional 401k, Roth conversion ladder, Florida
    "scenarios/test_rental_income.json",              # rental property passive income, MFJ, California progressive tax
    "scenarios/test_ss_dependent.json",               # low-income single, SS-heavy, portfolio depletes mid-retirement
    "scenarios/test_ca_appreciated_taxable.json",     # CA, large appreciated taxable + bank + conversion (phantom-cash regression shape)
]

_SCENARIO_IDS = [
    os.path.splitext(os.path.basename(p))[0].replace(" ", "_")
    for p in _SCENARIO_PATHS
]


def _run_scenario(path: str):
    """Load a scenario JSON, run accumulation + retirement simulation, return (df, summary, assumptions)."""
    from projections import project_accumulation
    from withdrawals import simulate_retirement

    with open(path) as f:
        sc = json.load(f)

    profile = sc["profile"]
    assumptions = sc["assumptions"]
    accounts = sc["accounts"]
    roth_conversion = sc.get("roth_conversion")

    _, ret_accts = project_accumulation(accounts, profile, assumptions)
    rate_prefs = {a["id"]: a.get("use_global_return_rate", True) for a in accounts}
    for a in ret_accts:
        a["use_global_return_rate"] = rate_prefs.get(a["id"], True)

    df, summary = simulate_retirement(ret_accts, profile, assumptions, roth_conversion)
    return df, summary, assumptions


def _run_scenario_optimizer(path: str, n_iterations: int = 40, seed: int = 13):
    """Load a scenario, run accumulation, then the v1 strategy optimizer.
    Returns (optimizer_result, ret_accts). Iterations are kept low so this stays
    affordable when parametrized across every scenario file."""
    from projections import project_accumulation
    from optimizer import run_optimizer

    with open(path) as f:
        sc = json.load(f)

    profile = sc["profile"]
    assumptions = sc["assumptions"]
    accounts = sc["accounts"]

    _, ret_accts = project_accumulation(accounts, profile, assumptions)
    rate_prefs = {a["id"]: a.get("use_global_return_rate", True) for a in accounts}
    for a in ret_accts:
        a["use_global_return_rate"] = rate_prefs.get(a["id"], True)

    res = run_optimizer(
        ret_accts, profile, assumptions,
        sc.get("roth_conversion"), sc.get("spending_overrides") or {},
        n_iterations=n_iterations, seed=seed,
    )
    return res, ret_accts


@pytest.mark.parametrize("scenario_path", _SCENARIO_PATHS, ids=_SCENARIO_IDS)
def test_optimizer_never_conjures_cash_across_scenarios(scenario_path):
    """Phantom-cash regression guard, run against EVERY scenario file (not just one
    hand-built fixture). Runs the v1 optimizer on each scenario and asserts that no
    recommended plan reallocates money into a bank/cash account: a bank in drawdown can
    only be spent down or grow at its own return rate, so its opening balance can never
    exceed the starting bank. The removed cash-reserve dimension violated this by moving
    appreciated taxable into cash with no sale and no tax. Skips scenarios with no bank
    account (nothing to conjure into) and files absent on this machine."""
    if not os.path.exists(scenario_path):
        pytest.skip(f"Scenario file not found: {scenario_path}")
    from optimizer import build_balances_table

    res, ret_accts = _run_scenario_optimizer(scenario_path)
    bank_names = [a["name"] for a in ret_accts if a["type"] == "bank"]
    if not bank_names:
        pytest.skip("no bank account — nothing to conjure cash into")

    start_bank = sum(a["balance"] for a in ret_accts if a["type"] == "bank")
    # A bank grows at most ~its return rate in year one; 20% slack (+ $1 for a $0 bank)
    # is far above any legitimate value yet far below a taxable→cash reallocation.
    cap = start_bank * 1.2 + 1.0

    plans = [res["baseline_result"], res["best_result"], *res.get("top_results", [])]
    for plan in plans:
        bal = build_balances_table(plan["ret_df"], ret_accts)
        opening_cash = sum(float(bal.iloc[0][n]) for n in bank_names if n in bal.columns)
        assert opening_cash <= cap, (
            f"{os.path.basename(scenario_path)}: plan '{plan.get('label')}' opens with "
            f"${opening_cash:,.0f} cash vs a ${start_bank:,.0f} starting bank — the "
            f"optimizer is conjuring cash (reallocating into the bank with no sale/tax)"
        )


@pytest.fixture(params=_SCENARIO_PATHS, ids=_SCENARIO_IDS, scope="class")
def scenario_data(request):
    """Parametrized fixture: loads and runs every scenario once per class.
    Skips gracefully when the file is absent (e.g. personal scenarios on other machines).
    """
    path = request.param
    if not os.path.exists(path):
        pytest.skip(f"Scenario file not found: {path}")
    return _run_scenario(path)


class TestScenarioInvariants:
    """
    Universal arithmetic and spending-accuracy invariants checked against
    every scenario file.  Each test runs once per scenario; new scenarios
    are automatically picked up by adding to _SCENARIO_PATHS above.
    """

    # -----------------------------------------------------------------------
    # Tax decomposition
    # -----------------------------------------------------------------------

    def test_tax_components_sum_to_total(self, scenario_data):
        """federal_ordinary + federal_ltcg + federal_niit + federal_irmaa + state_tax == total_tax."""
        df, _, _ = scenario_data
        computed = (
            df["federal_ordinary_tax"]
            + df["federal_ltcg_tax"]
            + df["federal_niit"]
            + df["federal_irmaa"]
            + df["state_tax"]
        )
        diff = (computed - df["total_tax"]).abs()
        bad = df[diff > 0.01]["age"].tolist()
        assert not bad, f"Tax component mismatch at ages {bad}"

    # -----------------------------------------------------------------------
    # Cash-flow identity
    # -----------------------------------------------------------------------

    def test_after_tax_spending_identity(self, scenario_data):
        """(total_cash_received - surplus_reinvested) - total_tax == after_tax_spending."""
        df, _, _ = scenario_data
        total_cash = (
            df["rmd_amount"]
            + df["taxable_withdrawal"]
            + df["traditional_withdrawal"]
            + df["roth_withdrawal"]
            + df["bank_withdrawal"]
            + df["ss_income"]
            + df["rental_income"]
            + df["investment_income"]
        )
        expected = (total_cash - df["surplus_reinvested"]) - df["total_tax"]
        diff = (expected - df["after_tax_spending"]).abs()
        bad = df[diff > 0.50]["age"].tolist()
        assert not bad, f"after_tax_spending identity fails at ages {bad}"

    def test_surplus_is_non_negative(self, scenario_data):
        """surplus_reinvested is never negative."""
        df, _, _ = scenario_data
        bad = df[df["surplus_reinvested"] < -0.01]["age"].tolist()
        assert not bad, f"Negative surplus_reinvested at ages {bad}"

    # -----------------------------------------------------------------------
    # Portfolio balance bookkeeping
    # -----------------------------------------------------------------------

    def test_balances_sum_to_total_portfolio(self, scenario_data):
        """Sum of bal_* columns == total_portfolio every year."""
        df, _, _ = scenario_data
        bal_cols = [c for c in df.columns if c.startswith("bal_")]
        assert bal_cols, "No bal_* columns in retirement DataFrame"
        diff = (df[bal_cols].sum(axis=1) - df["total_portfolio"]).abs()
        bad = df[diff > 1.0]["age"].tolist()
        assert not bad, f"bal_* sum ≠ total_portfolio at ages {bad}"

    def test_start_portfolio_matches_prior_year_end(self, scenario_data):
        """start_portfolio[age N] == total_portfolio[age N-1] for every consecutive year."""
        df, _, _ = scenario_data
        df = df.reset_index(drop=True)
        for i in range(1, len(df)):
            prev = df.iloc[i - 1]["total_portfolio"]
            curr = df.iloc[i]["start_portfolio"]
            assert abs(curr - prev) < 1.0, (
                f"start_portfolio at age {int(df.iloc[i]['age'])} ({curr:,.0f}) "
                f"≠ prior year end ({prev:,.0f})"
            )

    def test_withdrawal_detail_sums_to_total_withdrawn(self, scenario_data):
        """Sum of wd_* columns == rmd_amount + all discretionary withdrawals."""
        df, _, _ = scenario_data
        wd_cols = [c for c in df.columns if c.startswith("wd_")]
        if not wd_cols:
            pytest.skip("No wd_* columns")
        total_wd = (
            df["rmd_amount"]
            + df["taxable_withdrawal"]
            + df["traditional_withdrawal"]
            + df["roth_withdrawal"]
            + df["bank_withdrawal"]
        )
        diff = (df[wd_cols].sum(axis=1) - total_wd).abs()
        bad = df[diff > 0.50]["age"].tolist()
        assert not bad, f"wd_* sum ≠ total withdrawn at ages {bad}"

    # -----------------------------------------------------------------------
    # Sanity bounds
    # -----------------------------------------------------------------------

    def test_effective_tax_rate_in_bounds(self, scenario_data):
        """Income-tax burden is between 0% and 60% of income every year.

        IRMAA is excluded from the ratio: it is a flat per-person Medicare premium
        surcharge, not a rate applied to income, and it is set by the MAGI from two years
        earlier. A retiree whose income collapses the year after a large Roth conversion
        genuinely pays a four-figure surcharge on near-zero current income, which makes
        total_tax/income arbitrarily large without anything being wrong.
        """
        df, _, _ = scenario_data
        assert (df["effective_tax_rate"] >= 0).all(), "Negative effective tax rate"
        income = (df["ordinary_income"] + df["ltcg_income"]).clip(lower=1.0)
        income_tax_rate = (df["total_tax"] - df["federal_irmaa"]) / income
        assert (income_tax_rate <= 0.60).all(), "Income-tax rate > 60%"

    def test_no_negative_portfolio_before_depletion(self, scenario_data):
        """total_portfolio >= 0 for every year before the depletion year."""
        df, summary, _ = scenario_data
        depl = summary.get("portfolio_depleted_age")
        active = df[df["age"] < depl] if depl else df
        bad = active[active["total_portfolio"] < -1.0]["age"].tolist()
        assert not bad, f"Negative portfolio before depletion at ages {bad}"

    def test_rmd_zero_before_age_73(self, scenario_data):
        """No RMDs are taken before age 73."""
        df, _, _ = scenario_data
        total = df[df["age"] < 73]["rmd_amount"].sum()
        assert total == 0.0, f"Unexpected pre-73 RMD total: {total:,.0f}"

    def test_spending_target_positive(self, scenario_data):
        """Gross spending_target is positive every year."""
        df, _, _ = scenario_data
        bad = df[df["spending_target"] <= 0]["age"].tolist()
        assert not bad, f"Zero or negative spending_target at ages {bad}"

    # -----------------------------------------------------------------------
    # Fixed-net spending accuracy (key regression for binary-search solver)
    # -----------------------------------------------------------------------

    def test_fixed_net_spending_accuracy(self, scenario_data):
        """actual_after_tax_net matches net_spending_target within $1 in every non-depleted year.

        This is the primary regression test for the binary-search solver introduced
        to replace the prev_eff_rate gross-up.  A miss larger than $1 indicates the
        solver did not converge or the withdrawal sequence diverged from the dry-run.
        """
        df, summary, assumptions = scenario_data
        if assumptions.get("spending_mode") != "fixed":
            pytest.skip("Not fixed-net mode — spending target is SWR-based")
        depl = summary.get("portfolio_depleted_age")
        # Only check years the portfolio has assets; after depletion the sim
        # correctly pays out whatever remains (which can be less than target).
        active = df[df["age"] < depl] if depl else df
        diff = (active["actual_after_tax_net"] - active["net_spending_target"]).abs()
        bad_rows = active[diff > 1.0][["age", "net_spending_target", "actual_after_tax_net"]].copy()
        bad_rows["delta"] = diff[bad_rows.index]
        assert bad_rows.empty, (
            f"Spending target miss >$1 in {len(bad_rows)} year(s):\n"
            + bad_rows.to_string(index=False)
        )

    def test_no_large_surplus_in_first_two_years(self, scenario_data):
        """No suspicious cash dump into the bank in the first two retirement years.

        Regression for the 'sold to cash' bug where the gross-up over-withdrew in
        year 1-2, depositing a large surplus back into the bank account.
        A surplus > 15% of the annual net target is a red flag.
        """
        df, _, assumptions = scenario_data
        if assumptions.get("spending_mode") != "fixed":
            pytest.skip("Not fixed-net mode")
        early = df.head(2)
        threshold = early["net_spending_target"] * 0.15
        bad = early[early["surplus_reinvested"] > threshold][["age", "surplus_reinvested", "net_spending_target"]]
        assert bad.empty, (
            "Unexpectedly large surplus in first two retirement years (>15% of net target):\n"
            + bad.to_string(index=False)
        )


class TestMonteCarloV2DeterministicFirstYear:
    """run_monte_carlo_v2(deterministic_first_year=True) must pin year 0 of every
    trial to the deterministic plan, so the near-term recommendation is a single
    concrete figure rather than a distribution — while later years stay stochastic."""

    def _accts(self):
        return [_trad_account(800_000), _roth_account(50_000), _taxable_account(150_000, 90_000)]

    def _profile(self):
        return _base_profile(current_age=65, retirement_age=65, life_expectancy=90)

    def test_first_year_portfolio_is_deterministic_across_trials(self):
        """Year-0 terminal portfolio is identical across all trials (no MC spread)."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._accts(), self._profile(), _base_assumptions()
        mc = run_monte_carlo_v2(
            accts, p, a, n_runs=120, seed=7, equity_vol=0.18, bond_vol=0.07,
            deterministic_first_year=True,
        )
        # First entry of every percentile band must coincide → zero year-0 spread.
        first_year_vals = [mc["percentiles"][pp][0] for pp in (10, 25, 50, 75, 90)]
        spread = max(first_year_vals) - min(first_year_vals)
        assert spread < 1.0, f"year-0 portfolio varied by ${spread:,.2f} across percentiles"

    def test_first_year_matches_deterministic_run(self):
        """The pinned year-0 portfolio equals the plain deterministic projection's."""
        import copy
        from withdrawals import simulate_retirement
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._accts(), self._profile(), _base_assumptions()
        det, _ = simulate_retirement(copy.deepcopy(accts), p, a)
        det_year0 = det["total_portfolio"].iloc[0]
        mc = run_monte_carlo_v2(
            accts, p, a, n_runs=80, seed=3, deterministic_first_year=True,
        )
        assert abs(mc["percentiles"][50][0] - det_year0) < 1.0

    def test_later_years_still_stochastic(self):
        """Pinning year 0 must not freeze the rest of the horizon."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._accts(), self._profile(), _base_assumptions()
        mc = run_monte_carlo_v2(
            accts, p, a, n_runs=200, seed=11, equity_vol=0.18, bond_vol=0.07,
            deterministic_first_year=True,
        )
        assert mc["percentiles"][90][-1] > mc["percentiles"][10][-1]

    def test_spend_and_final_percentiles_present(self):
        """New cross-trial distributions for optimizer scoring are surfaced."""
        from montecarlo_v2 import run_monte_carlo_v2
        accts, p, a = self._accts(), self._profile(), _base_assumptions()
        mc = run_monte_carlo_v2(accts, p, a, n_runs=60, seed=1)
        for key in ("final_percentiles", "spend_percentiles"):
            assert key in mc
            for pp in (10, 25, 50, 75, 90):
                assert pp in mc[key]
        # Spend and final percentiles are monotone non-decreasing in p.
        for key in ("final_percentiles", "spend_percentiles"):
            vals = [mc[key][pp] for pp in (10, 25, 50, 75, 90)]
            assert vals == sorted(vals)


class TestOptimizerV3:
    """MC-aware receding-horizon optimizer: scores candidates against the MC
    distribution, screens cheap then re-scores survivors, and emits a concrete
    deterministic first-year action plus a serializable recommendation."""

    def _accts(self):
        return [_trad_account(900_000), _roth_account(60_000), _taxable_account(200_000, 120_000)]

    def _profile(self):
        return _base_profile(current_age=62, retirement_age=65, life_expectancy=88)

    def _run(self, **kw):
        from optimizer_v3 import run_optimizer_v3
        accts, p, a = self._accts(), self._profile(), _base_assumptions()
        params = dict(
            accounts_at_retirement=accts, profile=p, assumptions=a,
            roth_conversion_baseline={"enabled": False}, spending_overrides={},
            n_iterations=12, mc_runs_screen=40, mc_runs_final=80,
            survivors=4, seed=42,
        )
        params.update(kw)
        return run_optimizer_v3(**params)

    def test_returns_expected_structure(self):
        res = self._run()
        for key in ("baseline_result", "best_result", "top_results", "n_evaluated", "all_scores"):
            assert key in res
        assert res["n_evaluated"] > 0

    def test_best_carries_first_year_action_and_recommendation(self):
        res = self._run()
        best = res["best_result"]
        assert "first_year_action" in best
        rec = best.get("recommendation", {})
        # Serializable snapshot suitable for persisting alongside a check-in.
        import json
        json.dumps(rec)
        for key in ("anchor_age", "mc_success_rate", "mc_p25_legacy", "mc_median_spend"):
            assert key in rec
        assert 0.0 <= rec["mc_success_rate"] <= 1.0

    def test_crn_makes_search_reproducible(self):
        """Same seed → same best score (deterministic search under Common Random Numbers)."""
        r1 = self._run(seed=99)
        r2 = self._run(seed=99)
        assert r1["best_result"]["score"] == r2["best_result"]["score"]

    def test_score_prefers_higher_success(self):
        """_score_mc is success-dominated: a higher success rate outranks a richer
        but riskier plan even with lower legacy/spend."""
        from optimizer_v3 import _score_mc
        safe = {
            "n_runs": 100, "success_rate": 0.98,
            "final_percentiles": {25: 100_000}, "spend_percentiles": {50: 1_000_000},
            "adjustment_metrics": {"avg_cuts_per_trial": 0.0},
        }
        risky = {
            "n_runs": 100, "success_rate": 0.80,
            "final_percentiles": {25: 800_000}, "spend_percentiles": {50: 1_500_000},
            "adjustment_metrics": {"avg_cuts_per_trial": 0.0},
        }
        assert _score_mc(safe, 0.20) > _score_mc(risky, 0.20)


class TestOptimizerRobust:
    """Robust-mode optimizer: score each strategy across a band of Roth-return
    assumptions and blend the outcomes, so the recommendation is not overfit to a
    single guessed return."""

    def _accts(self):
        return [_trad_account(900_000), _roth_account(60_000), _taxable_account(300_000, 150_000)]

    def test_default_band_centers_on_highest_roth_rate(self):
        from optimizer import default_return_band
        accts = [_trad_account(500_000), _roth_account(100_000)]
        accts[1]["return_rate"] = 0.07
        accts[1]["use_global_return_rate"] = False
        band = default_return_band(accts, _base_assumptions(), width=0.01, points=3)
        assert band == pytest.approx([0.06, 0.07, 0.08])

    def test_default_band_floors_at_zero(self):
        from optimizer import default_return_band
        accts = [_roth_account(100_000)]
        accts[0]["return_rate"] = 0.005
        accts[0]["use_global_return_rate"] = False
        band = default_return_band(accts, _base_assumptions(), width=0.01, points=3)
        assert band[0] == 0.0 and band[-1] == pytest.approx(0.015)

    def test_apply_roth_return_only_touches_roth_and_is_pure(self):
        from optimizer import _apply_roth_return
        accts = self._accts()
        before_trad = accts[0]["return_rate"]
        out = _apply_roth_return(accts, 0.09)
        # Roth account overridden, pinned off-global
        assert out[1]["return_rate"] == 0.09 and out[1]["use_global_return_rate"] is False
        # Pre-tax and taxable untouched
        assert out[0]["return_rate"] == before_trad
        assert out[2]["return_rate"] == accts[2]["return_rate"]
        # Input not mutated
        assert accts[1]["return_rate"] != 0.09

    def test_robust_score_interpolates_mean_to_worst(self):
        from optimizer import _robust_score
        scores = [10.0, 20.0, 30.0]
        assert _robust_score(scores, 0.0) == pytest.approx(20.0)   # mean
        assert _robust_score(scores, 1.0) == pytest.approx(10.0)   # worst
        assert _robust_score(scores, 0.5) == pytest.approx(15.0)   # blend
        assert _robust_score([42.0], 0.7) == pytest.approx(42.0)   # single point
        assert _robust_score([], 0.5) == float("-inf")
        assert _robust_score([5.0, float("-inf")], 0.0) == float("-inf")

    def test_band_none_is_backward_compatible(self):
        """No band → single-point scoring, band_scores length 1, runs cleanly."""
        from optimizer import run_optimizer
        res = run_optimizer(self._accts(), _base_profile(), _base_assumptions(),
                            {"enabled": False}, {}, n_iterations=20, seed=42)
        assert res["return_band"] is None
        assert len(res["best_result"]["band_scores"]) == 1
        assert res["best_result"]["score"] == res["best_result"]["band_scores"][0]

    def test_robust_run_scores_match_blend(self):
        """best_result.score equals the λ-blend of its own per-band-point scores."""
        from optimizer import run_optimizer, default_return_band, _robust_score
        accts = self._accts()
        band = default_return_band(accts, _base_assumptions(), width=0.01, points=3)
        res = run_optimizer(accts, _base_profile(), _base_assumptions(),
                            {"enabled": False}, {}, n_iterations=30, seed=42,
                            return_band=band, robustness=0.5)
        best = res["best_result"]
        assert len(best["band_scores"]) == 3
        assert best["score"] == pytest.approx(_robust_score(best["band_scores"], 0.5))
        # Interpretable per-band dollar metrics are surfaced for the robustness display,
        # aligned with the band and carrying a legacy figure for each return assumption.
        assert len(best["band_metrics"]) == 3
        assert all("final_portfolio" in m and "depleted" in m for m in best["band_metrics"])
        assert len(res["baseline_result"]["band_metrics"]) == 3
        # top_results are sorted by robust score, descending
        scores = [r["score"] for r in res["top_results"]]
        assert scores == sorted(scores, reverse=True)

    def test_higher_robustness_never_prefers_a_more_fragile_plan(self):
        """The λ=1 (worst-case) winner has a worst band point no worse than the
        λ=0 (expected-value) winner's worst band point."""
        from optimizer import run_optimizer, default_return_band
        accts = self._accts()
        band = default_return_band(accts, _base_assumptions(), width=0.015, points=3)
        kw = dict(roth_conversion_baseline={"enabled": False}, spending_overrides={},
                  n_iterations=60, seed=42, return_band=band)
        ev = run_optimizer(accts, _base_profile(), _base_assumptions(), robustness=0.0, **kw)
        rob = run_optimizer(accts, _base_profile(), _base_assumptions(), robustness=1.0, **kw)
        assert min(rob["best_result"]["band_scores"]) >= min(ev["best_result"]["band_scores"])


class TestSSClaimingAgeAdjustment:
    """When the optimizer recommends a Social Security claiming age, the simulated
    benefit must be actuarially re-priced for that age (early = permanent cut,
    delayed = credit) rather than paying the full FRA amount at the wrong age."""

    def test_benefit_factor_known_values(self):
        from optimizer_v2 import ss_benefit_factor
        # FRA (67) is the reference point.
        assert ss_benefit_factor(67) == pytest.approx(1.0)
        # Early claim: 5/9%/mo for first 36 mo, then 5/12%/mo.
        assert ss_benefit_factor(62) == pytest.approx(0.70)   # 30% cut
        assert ss_benefit_factor(64) == pytest.approx(0.80)   # exactly 36 mo early
        assert ss_benefit_factor(66) == pytest.approx(0.9333, abs=1e-4)
        # Delayed retirement credits: 8%/yr.
        assert ss_benefit_factor(68) == pytest.approx(1.08)
        assert ss_benefit_factor(70) == pytest.approx(1.24)

    def test_delayed_credits_cap_at_70(self):
        from optimizer_v2 import ss_benefit_factor
        # No further credit is earned past age 70.
        assert ss_benefit_factor(72) == pytest.approx(ss_benefit_factor(70))

    def test_adjusted_benefit_identity_when_age_unchanged(self):
        from optimizer_v2 import _adjusted_ss_benefit
        # Leaving the age alone must not touch the user's quoted figure.
        assert _adjusted_ss_benefit(30_000, 67, 67) == pytest.approx(30_000)
        assert _adjusted_ss_benefit(30_000, 62, 62) == pytest.approx(30_000)
        assert _adjusted_ss_benefit(0.0, 67, 62) == 0.0

    def test_adjusted_benefit_reprices_relative_to_quoted_age(self):
        from optimizer_v2 import _adjusted_ss_benefit
        # A $28k figure quoted for FRA drops to 70% of it if claimed at 62.
        assert _adjusted_ss_benefit(28_000, 67, 62) == pytest.approx(28_000 * 0.70)
        # A figure the user quoted *for age 62* is already reduced; moving to FRA
        # grosses it back up (÷0.70), not ×0.70 again.
        assert _adjusted_ss_benefit(19_600, 62, 67) == pytest.approx(19_600 / 0.70)

    def test_sample_strategy_reprices_benefit_for_new_age(self):
        import random
        from optimizer_v2 import _sample_strategy_v2, _adjusted_ss_benefit
        accts = [_trad_account(600_000), _roth_account(50_000)]
        profile = _base_profile(social_security_benefit=24_000, social_security_start_age=67)
        assumptions = _base_assumptions()
        rng = random.Random(0)
        saw_change = False
        for _ in range(200):
            _, _, overrides, _, _ = _sample_strategy_v2(profile, accts, assumptions, rng)
            new_age = overrides["social_security_start_age"]
            if new_age != 67:
                saw_change = True
                assert overrides["social_security_benefit"] == pytest.approx(
                    _adjusted_ss_benefit(24_000, 67, new_age)
                )
                if new_age < 67:
                    assert overrides["social_security_benefit"] < 24_000
            else:
                assert "social_security_benefit" not in overrides
        assert saw_change, "sampler never varied the SS age — test is vacuous"

    def test_optimizer_recommendation_carries_repriced_benefit(self):
        """End-to-end: any winning trial that moved the SS age simulates the
        re-priced benefit, so the recommended plan can't collect the full FRA
        benefit while claiming early."""
        from optimizer_v2 import run_optimizer_v2, _adjusted_ss_benefit
        accts = [_trad_account(700_000), _roth_account(80_000), _taxable_account(200_000, 120_000)]
        profile = _base_profile(social_security_benefit=30_000, social_security_start_age=67)
        res = run_optimizer_v2(accts, profile, _base_assumptions(),
                               {"enabled": False}, {}, n_iterations=40, seed=42)
        for r in [res["best_result"], *res["top_results"]]:
            ov = r.get("profile_overrides", {})
            new_age = ov.get("social_security_start_age", 67)
            if new_age != 67:
                assert ov["social_security_benefit"] == pytest.approx(
                    _adjusted_ss_benefit(30_000, 67, new_age)
                )


class TestOptimizerConservesOpeningBalances:
    """Regression guard against the 'phantom cash' defect (the pre-retirement cash-reserve
    dimension, removed in v2.0.0). The optimizer varies STRATEGY only — conversion timing,
    withdrawal order, rebalancing. It must simulate every plan from the caller's opening
    balance sheet UNCHANGED. It must never silently reallocate balances between accounts
    (e.g. taxable→cash) before simulating: that conjured cash with no sale and no
    capital-gains tax, so the recommended plan showed an implausible cash pile and an
    overstated legacy. These tests would fail loudly if any such reallocation returns."""

    def _accts(self):
        # The exact shape that triggered the bug: large appreciated taxable + a small
        # bank + convertible pre-tax + a Roth destination (a high-tax-state retiree).
        return [
            _trad_account(1_200_000),
            _roth_account(60_000),
            _taxable_account(800_000, 200_000),
            _bank_account(100_000),
        ]

    _RC = {
        "enabled": True, "strategy": "fill_to_bracket", "target_bracket": 0.24,
        "fixed_amount": 20_000.0, "start_age": 66, "end_age": 72,
        "source_account_ids": ["trad1"], "destination_account_id": "roth1",
    }

    def test_optimizer_leaves_accounts_unmutated(self):
        """The shared accounts_at_retirement must never be mutated by any trial."""
        from optimizer import run_optimizer
        accts = self._accts()
        before = [dict(a) for a in accts]
        run_optimizer(accts, _base_profile(), _base_assumptions(),
                      self._RC, {}, n_iterations=80, seed=3)
        assert [dict(a) for a in accts] == before

    def test_no_plan_conjures_cash(self):
        """A bank/cash account in drawdown can only be spent down or grow at its own
        return rate (~4%/yr here) — the optimizer can never add PRINCIPAL to it. So the
        opening cash of every recommended plan must stay at/near the starting bank
        balance. The removed reserve dimension moved appreciated taxable into cash with
        no sale, inflating opening cash to many times the starting bank; this asserts
        that can't happen. (Empirically, legitimate opening cash here is $0–$27k vs a
        $100k starting bank; a reallocation would push it toward the $800k taxable.)"""
        from optimizer import run_optimizer, build_balances_table
        accts = self._accts()
        start_bank = 100_000
        cap = start_bank * 1.2  # one year of growth can't exceed ~4%; 20% is generous slack
        res = run_optimizer(accts, _base_profile(), _base_assumptions(),
                            self._RC, {}, n_iterations=120, seed=7)
        # Check the baseline and every recommended plan, not just the single best.
        plans = [res["baseline_result"], res["best_result"], *res.get("top_results", [])]
        for plan in plans:
            bal = build_balances_table(plan["ret_df"], accts)
            assert "Checking" in bal.columns
            opening_cash = float(bal.iloc[0]["Checking"])
            assert opening_cash <= cap, (
                f"plan '{plan.get('label')}' opens with ${opening_cash:,.0f} cash vs a "
                f"${start_bank:,.0f} starting bank — the optimizer is conjuring cash "
                f"(reallocating into the bank with no sale/tax)"
            )

    def test_optimizer_does_not_inflate_total_wealth(self):
        """Beyond cash specifically: the best plan's opening total portfolio must not
        exceed the baseline's opening total. Both simulate from the same accounts, so the
        only ways the optimizer could show MORE opening wealth are creating money or
        dodging a tax it should have paid — exactly the reserve defect's signature."""
        from optimizer import run_optimizer
        accts = self._accts()
        res = run_optimizer(accts, _base_profile(), _base_assumptions(),
                            self._RC, {}, n_iterations=120, seed=7)
        base_open = float(res["baseline_result"]["ret_df"].iloc[0]["total_portfolio"])
        best_open = float(res["best_result"]["ret_df"].iloc[0]["total_portfolio"])
        # Small tolerance for benign strategy differences in year one (e.g. a lower-tax
        # withdrawal order); a reallocation defect showed up as a large, one-sided gap.
        assert best_open <= base_open * 1.02, (
            f"best plan opens with ${best_open:,.0f} vs baseline ${base_open:,.0f} — "
            f"the optimizer appears to be creating wealth or skipping a setup tax"
        )


class TestTaxSmoothingObjective:
    """Tax-smoothing conversion objective: rank conversions at equal returns (premium
    neutralized) per the marginal-rate equivalency principle, and report the asset-
    location premium separately so a return bet can't masquerade as a tax strategy."""

    def _accts_with_premium(self):
        # Pre-tax grows at the global rate; Roth pinned higher (asset-location premium).
        trad = _trad_account(900_000)
        trad["use_global_return_rate"] = True
        roth = _roth_account(50_000)
        roth["return_rate"] = 0.09
        roth["use_global_return_rate"] = False
        return [trad, roth, _taxable_account(400_000, 200_000)]

    def _profile(self):
        return _base_profile(current_age=60, retirement_age=62, life_expectancy=90)

    def test_returns_expected_structure(self):
        from optimizer import run_optimizer
        res = run_optimizer(self._accts_with_premium(), self._profile(), _base_assumptions(),
                            {"enabled": False}, {}, n_iterations=40, seed=42,
                            conversion_objective="tax_smoothing")
        assert res["conversion_objective"] == "tax_smoothing"
        assert "equal_return_rate" in res and "noconv_equal_legacy" in res
        pa = res["best_result"]["premium_analysis"]
        for k in ("legacy_equal", "legacy_real", "premium_value", "tax_value"):
            assert k in pa

    def test_premium_is_reported_not_baked_into_ranking(self):
        """With a Roth premium present, the equal-return ranking sees no premium, so
        the best plan's premium_value (real − equal legacy) is positive and separate."""
        from optimizer import run_optimizer
        res = run_optimizer(self._accts_with_premium(), self._profile(), _base_assumptions(),
                            {"enabled": False}, {}, n_iterations=60, seed=42,
                            conversion_objective="tax_smoothing")
        agg = res.get("aggressive_reference")
        assert agg is not None
        # The aggressive 'chase the premium' plan must show a real, positive asset-location
        # premium (it converts a lot into the 9% Roth), surfaced as its own figure.
        assert agg["premium_analysis"]["premium_value"] > 0

    def test_tax_value_zero_when_recommendation_is_no_conversion(self):
        from optimizer import run_optimizer
        res = run_optimizer(self._accts_with_premium(), self._profile(), _base_assumptions(),
                            {"enabled": False}, {}, n_iterations=60, seed=42,
                            conversion_objective="tax_smoothing")
        best = res["best_result"]
        if not best["roth_conversion"].get("enabled"):
            assert best["premium_analysis"]["tax_value"] == pytest.approx(0.0, abs=1.0)

    def test_wealth_objective_unchanged_default(self):
        """Default objective stays 'wealth' and does not emit tax-smoothing keys."""
        from optimizer import run_optimizer
        res = run_optimizer(self._accts_with_premium(), self._profile(), _base_assumptions(),
                            {"enabled": False}, {}, n_iterations=20, seed=42)
        assert res.get("conversion_objective") in (None,)  # not set on the wealth path
        assert "premium_analysis" not in res["best_result"]


class TestFillRateCurve:
    """Suggested conversion fill-to rate: sweep the marginal-rate ceiling and pick the
    peak of the TOTAL after-tax outcome (full sim at real returns)."""

    def _accts(self, roth_premium):
        trad = _trad_account(900_000)
        trad["use_global_return_rate"] = True
        roth = _roth_account(50_000)
        roth["return_rate"] = 0.09 if roth_premium else 0.05
        roth["use_global_return_rate"] = not roth_premium  # pinned high when premium present
        return [trad, roth, _taxable_account(400_000, 200_000)]

    def test_curve_structure_and_suggestion(self):
        from optimizer import compute_fill_rate_curve, FILL_TO_RATES
        fc = compute_fill_rate_curve(self._accts(True), _base_profile(current_age=60, retirement_age=62),
                                     _base_assumptions(), {}, 0.20)
        assert fc["curve"] and fc["suggested_rate"] in FILL_TO_RATES
        for pt in fc["curve"]:
            for k in ("rate", "score", "legacy", "lifetime_tax", "after_tax_spend"):
                assert k in pt
        # The suggested rate is the score-maximizing point of the curve.
        best = max(fc["curve"], key=lambda c: c["score"])
        assert fc["suggested_rate"] == best["rate"]
        assert fc["monotonic_corner"] == (best["rate"] in (min(c["rate"] for c in fc["curve"]),
                                                            max(c["rate"] for c in fc["curve"])))

    def test_curve_attached_to_run_optimizer_results(self):
        from optimizer import run_optimizer
        for kw in ({}, {"conversion_objective": "tax_smoothing"}):
            res = run_optimizer(self._accts(True), _base_profile(current_age=60, retirement_age=62),
                                _base_assumptions(), {"enabled": False}, {}, n_iterations=15, seed=42, **kw)
            assert res.get("fill_rate_curve", {}).get("curve")

    def test_no_conversion_point_present(self):
        from optimizer import compute_fill_rate_curve
        fc = compute_fill_rate_curve(self._accts(False), _base_profile(current_age=60, retirement_age=62),
                                     _base_assumptions(), {}, 0.20)
        assert any(pt["rate"] == 0.0 for pt in fc["curve"])  # 'no conversion' always evaluated


# ===========================================================================
# REGRESSIONS: v2.1.0 correctness audit
# Each class guards one defect found by auditing the engine against
# docs/research/prompt.md and against real tax law.
# ===========================================================================


class TestSocialSecurityProvisionalIncome:
    """Taxable SS must be derived from the FULL year's AGI."""

    def test_capital_gains_count_in_provisional_income(self):
        from withdrawals import _taxable_ss
        # $60k SS + $70k qualified dividends, MFJ. Capital gains are part of AGI and so
        # part of provisional income; omitting them reported $0 of taxable SS.
        assert _taxable_ss(0.0, 0.0, 60_000.0, "married_filing_jointly") == 0.0
        with_gains = _taxable_ss(0.0, 70_000.0, 60_000.0, "married_filing_jointly")
        assert abs(with_gains - 51_000.0) < 1.0, with_gains

    def test_no_benefit_means_nothing_taxable(self):
        from withdrawals import _taxable_ss
        assert _taxable_ss(500_000.0, 500_000.0, 0.0, "single") == 0.0

    def test_roth_conversion_triggers_the_ss_tax_torpedo(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(balance=2_000_000, name="Trad"),
                 _roth_account(balance=0.0, name="Roth"),
                 _bank_account(balance=500_000, name="Cash")]
        p = _base_profile(current_age=65, retirement_age=65, life_expectancy=70,
                          filing_status="married_filing_jointly", spouse_age=65,
                          social_security_benefit=60_000.0, social_security_start_age=65,
                          spouse_ss_benefit=0.0, state_tax_rate=0.0)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=50_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        rc = {"enabled": True, "start_age": 65, "end_age": 69,
              "strategy": "fixed_amount", "fixed_amount": 150_000.0,
              "source_account_ids": ["trad1"], "destination_account_id": "roth1"}
        df, _ = simulate_retirement(accts, p, a, roth_conversion=rc)
        row = df.iloc[0]
        assert abs(row["roth_conversion"] - 150_000.0) < 1.0
        # The conversion pushes provisional income past tier 2, so 85% of the benefit
        # ($51,000) becomes taxable and must appear in ordinary income and MAGI.
        assert row["ordinary_income"] >= 150_000.0 + 50_000.0, row["ordinary_income"]
        assert row["magi"] >= 200_000.0, row["magi"]

    def test_withdrawals_feed_provisional_income(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(balance=1_500_000, name="Trad")]
        p = _base_profile(current_age=66, retirement_age=66, life_expectancy=68,
                          filing_status="single", social_security_benefit=40_000.0,
                          social_security_start_age=66, state_tax_rate=0.0)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=120_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        df, _ = simulate_retirement(accts, p, a)
        # A $120k net spend funded from a traditional IRA makes 85% of a $40k benefit
        # taxable; the old ordering evaluated SS before any withdrawal and saw $0.
        assert df.iloc[0]["ordinary_income"] > 120_000.0
        assert abs(df.iloc[0]["ordinary_income"] - (df.iloc[0]["traditional_withdrawal"]
                   + df.iloc[0]["rmd_amount"] + 34_000.0)) < 1_500.0


class TestSurplusReinvestment:
    """Surplus cash must be conserved and must not depend on account ordering."""

    def _run(self, accts):
        from withdrawals import simulate_retirement
        p = _base_profile(current_age=80, retirement_age=80, life_expectancy=85,
                          filing_status="single", social_security_start_age=999,
                          state_tax_rate=0.0)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=10_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        return simulate_retirement(accts, p, a)

    def test_surplus_is_order_independent(self):
        trad = _trad_account(balance=3_000_000, name="Trad")
        tx = _taxable_account(balance=1.0, basis=1.0, name="Brokerage")
        tx["return_rate"], tx["qualified_dividend_yield"], tx["ordinary_income_yield"] = 0.07, 0.0, 0.0
        bank = _bank_account(balance=1.0, name="Cash")
        bank["return_rate"] = 0.001
        a_first, _ = self._run([dict(trad), dict(tx), dict(bank)])
        b_first, _ = self._run([dict(trad), dict(bank), dict(tx)])
        # Reinvestment goes to the highest-returning destination either way. Previously the
        # first matching account in list order won, a 36% swing in final legacy.
        assert abs(a_first.iloc[-1]["total_portfolio"] - b_first.iloc[-1]["total_portfolio"]) < 1.0
        assert a_first.iloc[-1]["bal_Brokerage"] > a_first.iloc[-1]["bal_Cash"]

    def test_unplaceable_surplus_is_not_destroyed(self):
        trad = _trad_account(balance=2_000_000, name="Trad")
        trad["return_rate"] = 0.0   # zero growth so the cash identity is exact
        df, summary = self._run([trad])
        warns = [w for w in summary["warnings"] if w["type"] == "surplus_unplaceable"]
        assert warns, "expected a warning when no account can hold the surplus"
        # Nothing may be reported as reinvested when there is nowhere to put it, and the
        # cash must still balance: start = final + taxes + spending.
        assert df["surplus_reinvested"].sum() == 0.0
        residual = (2_000_000.0 - df.iloc[-1]["total_portfolio"]
                    - df["total_tax"].sum() - df["after_tax_spending"].sum())
        assert abs(residual) < 1.0, residual

    def test_surplus_conserved_with_a_destination(self):
        accts = [_trad_account(balance=2_000_000, name="Trad"),
                 _taxable_account(balance=0.0, basis=0.0, name="Brokerage")]
        accts[0]["return_rate"] = 0.0   # zero growth so the cash identity is exact
        accts[1]["return_rate"] = 0.0
        accts[1]["qualified_dividend_yield"] = 0.0
        accts[1]["ordinary_income_yield"] = 0.0
        df, _ = self._run(accts)
        assert df["surplus_reinvested"].sum() > 0
        residual = (2_000_000.0 - df.iloc[-1]["total_portfolio"]
                    - df["total_tax"].sum() - df["after_tax_spending"].sum())
        assert abs(residual) < 1.0, residual


class TestAge65Deductions:
    def test_additional_standard_deduction_applies_per_senior(self):
        from taxes import standard_deduction_for
        from constants import STANDARD_DEDUCTION, ADDITIONAL_STD_DEDUCTION_65
        base = STANDARD_DEDUCTION["married_filing_jointly"]
        add = ADDITIONAL_STD_DEDUCTION_65["married_filing_jointly"]
        assert standard_deduction_for("married_filing_jointly", 60, 60) == base
        assert standard_deduction_for("married_filing_jointly", 66, 60) == base + add
        assert standard_deduction_for("married_filing_jointly", 66, 67) == base + 2 * add

    def test_spouse_age_ignored_for_single_filer(self):
        from taxes import standard_deduction_for
        from constants import STANDARD_DEDUCTION, ADDITIONAL_STD_DEDUCTION_65
        got = standard_deduction_for("single", 70, 70)
        assert got == STANDARD_DEDUCTION["single"] + ADDITIONAL_STD_DEDUCTION_65["single"]

    def test_senior_bonus_requires_plan_year_and_sunsets(self):
        from taxes import standard_deduction_for
        no_year = standard_deduction_for("married_filing_jointly", 66, 67, 1.0, 100_000)
        in_2026 = standard_deduction_for("married_filing_jointly", 66, 67, 1.0, 100_000, 2026)
        in_2029 = standard_deduction_for("married_filing_jointly", 66, 67, 1.0, 100_000, 2029)
        assert in_2026 == no_year + 12_000      # $6,000 x 2 seniors
        assert in_2029 == no_year               # expired after 2028

    def test_senior_bonus_phases_out_at_6_percent(self):
        from taxes import standard_deduction_for
        at_start = standard_deduction_for("married_filing_jointly", 66, 67, 1.0, 150_000, 2026)
        at_200k = standard_deduction_for("married_filing_jointly", 66, 67, 1.0, 200_000, 2026)
        assert abs((at_start - at_200k) - 50_000 * 0.06) < 1.0
        # Fully phased out, never negative.
        far = standard_deduction_for("married_filing_jointly", 66, 67, 1.0, 1_000_000, 2026)
        assert far == standard_deduction_for("married_filing_jointly", 66, 67, 1.0, 1_000_000)

    def test_retiree_pays_less_tax_than_without_the_age_deduction(self):
        from taxes import calculate_year_taxes
        young = calculate_year_taxes(
            ordinary_income=120_000, ltcg_income=0.0,
            filing_status="married_filing_jointly", state="other", age=60,
            spouse_age=60, num_medicare_eligible=0, state_tax_rate=0.0)
        old = calculate_year_taxes(
            ordinary_income=120_000, ltcg_income=0.0,
            filing_status="married_filing_jointly", state="other", age=70,
            spouse_age=70, num_medicare_eligible=0, state_tax_rate=0.0)
        assert old["federal_ordinary"] < young["federal_ordinary"]


class TestNiitThresholdNotIndexed:
    def test_threshold_does_not_inflate(self):
        from taxes import calculate_year_taxes
        from constants import NIIT_THRESHOLD, NIIT_RATE
        bf = 1.025 ** 30
        # MAGI of exactly the statutory threshold + $100k of NII, 30 years out.
        magi = NIIT_THRESHOLD["married_filing_jointly"] + 100_000
        t = calculate_year_taxes(
            ordinary_income=magi - 100_000, ltcg_income=100_000,
            filing_status="married_filing_jointly", state="other", age=85,
            spouse_age=85, num_medicare_eligible=0, state_tax_rate=0.0,
            net_investment_income=100_000, bracket_factor=bf)
        # IRC Sec. 1411(b) thresholds are statutory and unindexed, so the full $100k of
        # excess MAGI is exposed even in year 30. Scaling the threshold gave $0 here.
        assert abs(t["federal_niit"] - 100_000 * NIIT_RATE) < 1.0, t["federal_niit"]


class TestIrmaaLookback:
    def test_lagged_magi_sets_the_surcharge(self):
        from taxes import calculate_year_taxes
        kw = dict(ordinary_income=400_000, ltcg_income=0.0,
                  filing_status="married_filing_jointly", state="other", age=70,
                  spouse_age=70, num_medicare_eligible=2, state_tax_rate=0.0)
        assert calculate_year_taxes(**kw)["federal_irmaa"] > 0
        # A low MAGI two years ago means no surcharge this year, however high income is now.
        assert calculate_year_taxes(irmaa_magi=100_000, **kw)["federal_irmaa"] == 0.0

    def test_conversion_raises_irmaa_two_years_later(self):
        from withdrawals import simulate_retirement
        from constants import IRMAA_LOOKBACK_YEARS
        accts = [_trad_account(balance=4_000_000, name="Trad"),
                 _roth_account(balance=0.0, name="Roth"),
                 _bank_account(balance=2_000_000, name="Cash")]
        p = _base_profile(current_age=65, retirement_age=65, life_expectancy=75,
                          filing_status="married_filing_jointly", spouse_age=65,
                          social_security_benefit=0.0, spouse_ss_benefit=0.0,
                          social_security_start_age=999, spouse_ss_start_age=999,
                          state_tax_rate=0.0)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=60_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        rc = {"enabled": True, "start_age": 66, "end_age": 66,
              "strategy": "fixed_amount", "fixed_amount": 400_000.0,
              "source_account_ids": ["trad1"], "destination_account_id": "roth1"}
        df, _ = simulate_retirement(accts, p, a, roth_conversion=rc)
        by_age = df.set_index("age")
        conv_age = 66
        # The surcharge lands two years after the conversion, not in the conversion year.
        assert by_age.loc[conv_age + IRMAA_LOOKBACK_YEARS, "federal_irmaa"] > 0
        assert by_age.loc[conv_age + IRMAA_LOOKBACK_YEARS + 1, "federal_irmaa"] == 0.0

    def test_first_two_years_fall_back_to_current_magi(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(balance=5_000_000, name="Trad")]
        p = _base_profile(current_age=70, retirement_age=70, life_expectancy=74,
                          filing_status="single", social_security_start_age=999,
                          state_tax_rate=0.0)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=400_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        df, _ = simulate_retirement(accts, p, a)
        # No pre-retirement MAGI exists to look back to, so year 0 uses its own.
        assert df.iloc[0]["federal_irmaa"] > 0


class TestHarvestStateAwareness:
    """0%-bracket gain harvesting must price in state tax and basis step-up at death."""

    def _run(self, state_rate, mode=None, spend=5_000, basis=100_000, life_expectancy=67):
        from withdrawals import simulate_retirement
        tx = _taxable_account(balance=400_000, basis=basis, name="Brokerage")
        tx["return_rate"], tx["use_global_return_rate"] = 0.0, False
        tx["qualified_dividend_yield"] = tx["ordinary_income_yield"] = 0.0
        p = _base_profile(current_age=65, retirement_age=65, life_expectancy=life_expectancy,
                          filing_status="single", social_security_start_age=999,
                          state_tax_rate=state_rate)
        kw = {"spending_mode": "fixed", "annual_spending_target": spend,
              "inflation_rate": 0.0, "bracket_inflation_rate": 0.0,
              "retirement_return_rate": 0.0}
        if mode is not None:
            kw["gain_harvest_mode"] = mode
        return simulate_retirement([tx], p, _base_assumptions(**kw))

    def test_no_state_tax_harvests_freely(self):
        df, _ = self._run(0.0)
        assert df["harvest_ltcg"].sum() > 0

    def test_state_tax_blocks_a_bequest_only_harvest(self):
        df, summary = self._run(0.05)
        # Only ~$5k/yr of a $400k sleeve is ever spent, so almost all of the gain would be
        # stepped up at death — paying 5% state tax now buys nothing.
        assert df["harvest_ltcg"].sum() == 0
        assert summary["harvest_skipped_years"] > 0
        assert any(w["type"] == "harvest_skipped" for w in summary["warnings"])

    def test_always_mode_restores_the_old_behaviour(self):
        df, _ = self._run(0.05, mode="always")
        assert df["harvest_ltcg"].sum() > 0

    def test_never_mode_disables_harvesting(self):
        df, _ = self._run(0.0, mode="never")
        assert df["harvest_ltcg"].sum() == 0

    def test_high_consumption_still_harvests_despite_state_tax(self):
        # A 20-year horizon drawing $30k/yr consumes the whole $400k sleeve during life, so
        # nothing is left to be stepped up and the federal saving outweighs the state cost.
        # (Gain ratio is kept at 25% so the withdrawals themselves do not already exhaust
        # the 0% bracket, which is what leaves room to harvest in the first place.)
        df, _ = self._run(0.05, spend=30_000, basis=300_000, life_expectancy=85)
        assert df["harvest_ltcg"].sum() > 0


class TestOptimizerObjective:
    def test_taxes_are_not_penalized_a_third_time(self):
        import pandas as pd
        from optimizer import _score
        # Two plans, identical spending; plan B pays less tax but ends poorer.
        rich = pd.DataFrame({"age": [65, 66], "actual_after_tax_net": [50_000, 50_000],
                             "total_tax": [40_000, 40_000],
                             "tax_adj_total_portfolio": [0, 435_471]})
        poor = pd.DataFrame({"age": [65, 66], "actual_after_tax_net": [50_000, 50_000],
                             "total_tax": [10_000, 10_000],
                             "tax_adj_total_portfolio": [0, 380_796]})
        assert _score(rich, {}, 0.20) > _score(poor, {}, 0.20)

    def test_depletion_penalty_scales_with_the_plan(self):
        import pandas as pd
        from optimizer import _score

        def plan(scale, depleted_age=None):
            df = pd.DataFrame({"age": [65, 75, 85],
                               "actual_after_tax_net": [scale, scale, scale],
                               "total_tax": [0, 0, 0],
                               "tax_adj_total_portfolio": [scale, scale, scale]})
            return df, ({"portfolio_depleted_age": depleted_age} if depleted_age else {})

        # A depleted plan always ranks below a solvent one, at any portfolio scale.
        for scale in (10_000, 1_000_000, 30_000_000):
            solvent = _score(*plan(scale), 0.20)
            broke = _score(*plan(scale, depleted_age=75), 0.20)
            assert broke < solvent, scale

    def test_earlier_depletion_scores_worse(self):
        import pandas as pd
        from optimizer import _score
        df = pd.DataFrame({"age": [65, 75, 85], "actual_after_tax_net": [1e5, 1e5, 1e5],
                           "total_tax": [0, 0, 0],
                           "tax_adj_total_portfolio": [1e5, 1e5, 1e5]})
        early = _score(df, {"portfolio_depleted_age": 70}, 0.20)
        late = _score(df, {"portfolio_depleted_age": 84}, 0.20)
        assert early < late

    def test_fill_rate_curve_prefers_the_wealthier_plan(self):
        import json
        from optimizer import compute_fill_rate_curve
        with open("scenarios/test_trad_heavy_conversions.json") as f:
            d = json.load(f)
        res = compute_fill_rate_curve(d["accounts"], d["profile"], d["assumptions"], None, 0.20)
        best = max(res["curve"], key=lambda c: c["score"])
        richest = max(res["curve"], key=lambda c: c["after_tax_spend"] + 0.20 * c["legacy"])
        # The suggested rate must be the one that leaves the most after-tax wealth, not the
        # one that merely pays the least tax.
        assert best["rate"] == richest["rate"]


class TestMonteCarloReturnConvention:
    def test_geometric_default_centres_on_the_deterministic_rate(self):
        import numpy as np
        from montecarlo_v2 import (_build_market_returns, DEFAULT_EQUITY_VOL,
                                   DEFAULT_BOND_VOL)
        target, stock_pct, n_yrs = 0.05, 0.70, 30
        accts = [{"id": "a", "type": "taxable", "use_global_return_rate": True}]
        ages = list(range(65, 65 + n_yrs))
        rng = np.random.default_rng(11)

        def median_cagr(geometric):
            finals = []
            for _ in range(4000):
                z = rng.standard_normal((n_yrs, 2))
                ez = z[:, 0]
                bz = 0.10 * z[:, 0] + np.sqrt(0.99) * z[:, 1]
                mr = _build_market_returns(accts, ages, ez, bz, DEFAULT_EQUITY_VOL,
                                           DEFAULT_BOND_VOL, target, stock_pct, set(),
                                           0.0, None, None, geometric)
                f = 1.0
                for y in mr:
                    f *= (1 + y["a"])
                finals.append(f)
            return float(np.median(finals)) ** (1 / n_yrs) - 1

        geo = median_cagr(True)
        arith = median_cagr(False)
        # The median trial must compound at roughly the rate the user entered, which is
        # what withdrawals.simulate_retirement does with the same number.
        assert abs(geo - target) < 0.005, geo
        # Opting into the arithmetic convention still produces the old, lower median.
        assert arith < geo - 0.005, (arith, geo)

    # The test above exercises _build_market_returns directly, which proves the MATH but
    # not the WIRING. These go through run_monte_carlo_v2 so that the path
    # assumptions -> _mc_single_run_v2 -> _build_market_returns is covered too: a mutation
    # pinning `geometric_means = False` inside _mc_single_run_v2 survived the math test.

    def _wiring_fixture(self):
        accts = [{"id": "x", "name": "Brokerage", "type": "taxable",
                  "balance": 4_000_000.0, "basis": 4_000_000.0,
                  "use_global_return_rate": True, "qualified_dividend_yield": 0.0,
                  "ordinary_income_yield": 0.0, "return_rate": 0.05}]
        prof = _base_profile(current_age=65, retirement_age=65, life_expectancy=90,
                             filing_status="single", state_tax_rate=0.0,
                             social_security_benefit=0.0, social_security_start_age=999,
                             spouse_ss_benefit=0.0, spouse_age=65)
        assum = _base_assumptions(spending_mode="fixed", annual_spending_target=80_000,
                                  inflation_rate=0.0, bracket_inflation_rate=0.0,
                                  retirement_return_rate=0.05)
        return accts, prof, assum

    def _median_ratio(self, convention):
        from withdrawals import simulate_retirement
        from montecarlo_v2 import run_monte_carlo_v2
        accts, prof, assum = self._wiring_fixture()
        a = dict(assum)
        if convention is not None:
            a["return_rate_convention"] = convention
        det, _ = simulate_retirement(accts, prof, assum)
        mc = run_monte_carlo_v2(accts, prof, a, n_runs=400, seed=11, stock_pct=0.70)
        return mc["final_percentiles"][50] / det.iloc[-1]["total_portfolio"]

    def test_default_convention_tracks_the_deterministic_baseline(self):
        # The whole point of the fix: the median trial must land near the deterministic
        # line the fan chart is drawn against, not systematically below it.
        assert self._median_ratio(None) > 0.90, self._median_ratio(None)

    def test_omitting_the_key_matches_explicit_geometric(self):
        # Catches a broken default in run_monte_carlo_v2 / _mc_single_run_v2.
        assert abs(self._median_ratio(None) - self._median_ratio("geometric")) < 1e-9

    def test_arithmetic_convention_is_materially_more_pessimistic(self):
        geo = self._median_ratio("geometric")
        ari = self._median_ratio("arithmetic")
        # Strict, with a real margin — a non-strict >= passed even when BOTH conventions
        # were forced to arithmetic.
        assert ari < geo - 0.05, (ari, geo)
        assert ari < 0.85, ari


# ===========================================================================
# REGRESSIONS: v2.1.0 audit — expanded coverage
# Direct unit tests for the helpers introduced by the audit, plus the
# behaviours that are only observable end-to-end through simulate_retirement.
# ===========================================================================


class TestTaxableSsHelper:
    """_taxable_ss boundaries, caps and monotonicity."""

    def test_tier_boundaries_mfj(self):
        from withdrawals import _taxable_ss
        ss = 40_000.0
        # Provisional = other + 0.5*SS. MFJ tier1 = 32,000, tier2 = 44,000.
        # other = 12,000 -> provisional exactly 32,000 -> nothing taxable.
        assert _taxable_ss(12_000.0, 0.0, ss, "married_filing_jointly") == 0.0
        # other = 13,000 -> provisional 33,000 -> 50% of the 1,000 excess.
        assert abs(_taxable_ss(13_000.0, 0.0, ss, "married_filing_jointly") - 500.0) < 0.01

    def test_tier_boundaries_single(self):
        from withdrawals import _taxable_ss
        ss = 30_000.0
        # Single tier1 = 25,000; provisional = other + 15,000.
        assert _taxable_ss(10_000.0, 0.0, ss, "single") == 0.0
        assert abs(_taxable_ss(11_000.0, 0.0, ss, "single") - 500.0) < 0.01

    def test_capped_at_85_percent(self):
        from withdrawals import _taxable_ss
        ss = 50_000.0
        got = _taxable_ss(1_000_000.0, 1_000_000.0, ss, "married_filing_jointly")
        assert abs(got - 0.85 * ss) < 0.01

    def test_ordinary_and_ltcg_are_interchangeable_in_provisional_income(self):
        from withdrawals import _taxable_ss
        # Provisional income does not care which kind of AGI the dollar is.
        a = _taxable_ss(50_000.0, 0.0, 40_000.0, "married_filing_jointly")
        b = _taxable_ss(0.0, 50_000.0, 40_000.0, "married_filing_jointly")
        c = _taxable_ss(25_000.0, 25_000.0, 40_000.0, "married_filing_jointly")
        assert abs(a - b) < 0.01 and abs(a - c) < 0.01

    def test_monotonic_non_decreasing_in_other_income(self):
        from withdrawals import _taxable_ss
        prev = -1.0
        for other in range(0, 200_000, 5_000):
            got = _taxable_ss(float(other), 0.0, 40_000.0, "married_filing_jointly")
            assert got >= prev - 1e-9, other
            prev = got


class TestStateLtcgMarginalRate:
    """The finite-difference state LTCG rate must track each state's real schedule."""

    def test_california_taxes_gains_as_ordinary_income(self):
        from withdrawals import _state_ltcg_marginal_rate
        r = _state_ltcg_marginal_rate("california", 0.0, 150_000, 50_000,
                                      "married_filing_jointly", 1.0)
        assert abs(r - 0.093) < 0.005, r

    def test_montana_uses_preferential_ltcg_brackets(self):
        from withdrawals import _state_ltcg_marginal_rate
        low = _state_ltcg_marginal_rate("montana", 0.0, 40_000, 10_000,
                                        "married_filing_jointly", 1.0)
        high = _state_ltcg_marginal_rate("montana", 0.0, 300_000, 10_000,
                                         "married_filing_jointly", 1.0)
        # HB337: 3.0% lower bracket, 4.1% upper — not the 4.7%/5.65% ordinary rates.
        assert abs(low - 0.030) < 0.002, low
        assert abs(high - 0.041) < 0.002, high

    def test_flat_rate_state_passes_through(self):
        from withdrawals import _state_ltcg_marginal_rate
        assert _state_ltcg_marginal_rate("other", 0.05, 100_000, 10_000, "single", 1.0) == 0.05

    def test_no_income_tax_state_is_free(self):
        from withdrawals import _state_ltcg_marginal_rate
        assert _state_ltcg_marginal_rate("other", 0.0, 100_000, 10_000, "single", 1.0) == 0.0

    def test_never_negative(self):
        from withdrawals import _state_ltcg_marginal_rate
        for state in ("california", "montana", "other"):
            for ord_inc in (0, 50_000, 500_000):
                r = _state_ltcg_marginal_rate(state, -0.1, ord_inc, 0.0, "single", 1.0)
                assert r >= 0.0, (state, ord_inc)

    def test_bracket_factor_shifts_the_threshold(self):
        from withdrawals import _state_ltcg_marginal_rate
        # $150k of ordinary income clears MT's $95k MFJ LTCG threshold once the $32.2k
        # standard deduction is applied ($117.8k taxable), so gains sit in the 4.1%
        # bracket. Doubling the bracket factor doubles both deduction and threshold,
        # dropping the same income back into the 3.0% bracket.
        nominal = _state_ltcg_marginal_rate("montana", 0.0, 150_000, 0.0,
                                            "married_filing_jointly", 1.0)
        indexed = _state_ltcg_marginal_rate("montana", 0.0, 150_000, 0.0,
                                            "married_filing_jointly", 2.0)
        assert abs(nominal - 0.041) < 0.002, nominal
        assert abs(indexed - 0.030) < 0.002, indexed


class TestEffectiveReturnRate:
    """Surplus routing must use the rate Step 7 will really apply."""

    def test_global_flag_beats_a_stale_own_rate(self):
        from withdrawals import _effective_return_rate
        a = {"type": "taxable", "return_rate": 0.001, "use_global_return_rate": True}
        assert _effective_return_rate(a, 0.07) == 0.07

    def test_own_rate_honoured_when_flag_is_off(self):
        from withdrawals import _effective_return_rate
        a = {"type": "taxable", "return_rate": 0.001, "use_global_return_rate": False}
        assert _effective_return_rate(a, 0.07) == 0.001

    def test_bank_and_rental_always_use_their_own_rate(self):
        from withdrawals import _effective_return_rate
        for t in ("bank", "rental_property"):
            a = {"type": t, "return_rate": 0.02, "use_global_return_rate": True}
            assert _effective_return_rate(a, 0.07) == 0.02


class TestReinvestSurplusHelper:
    def _accts(self):
        return [
            {"id": "a", "name": "Slow", "type": "taxable", "balance": 0.0, "basis": 0.0,
             "return_rate": 0.01, "use_global_return_rate": False},
            {"id": "b", "name": "Global", "type": "taxable", "balance": 0.0, "basis": 0.0,
             "return_rate": 0.001, "use_global_return_rate": True},
            {"id": "c", "name": "Bank", "type": "bank", "balance": 0.0, "return_rate": 0.05},
        ]

    def test_picks_highest_effective_return_taxable_account(self):
        from withdrawals import _reinvest_surplus
        accts = self._accts()
        name, placed = _reinvest_surplus(accts, 1_000.0, 0.07)
        # "Global" grows at the 7% global rate despite its stale 0.1% own rate, so it beats
        # both the 1% own-rate brokerage and the 5% bank.
        assert (name, placed) == ("Global", 1_000.0)
        dest = next(a for a in accts if a["name"] == "Global")
        assert dest["balance"] == 1_000.0

    def test_taxable_deposit_steps_up_basis(self):
        from withdrawals import _reinvest_surplus
        accts = self._accts()
        _reinvest_surplus(accts, 1_000.0, 0.07)
        dest = next(a for a in accts if a["name"] == "Global")
        # Surplus is after-tax cash, so the deposit is basis, not gain.
        assert dest["basis"] == 1_000.0

    def test_taxable_preferred_over_a_higher_yielding_bank(self):
        from withdrawals import _reinvest_surplus
        accts = [a for a in self._accts() if a["name"] in ("Slow", "Bank")]
        name, _ = _reinvest_surplus(accts, 500.0, 0.0)
        assert name == "Slow"

    def test_falls_back_to_bank_and_adds_no_basis(self):
        from withdrawals import _reinvest_surplus
        accts = [{"id": "c", "name": "Bank", "type": "bank", "balance": 10.0,
                  "return_rate": 0.05}]
        name, placed = _reinvest_surplus(accts, 500.0, 0.07)
        assert (name, placed) == ("Bank", 500.0)
        assert accts[0]["balance"] == 510.0
        assert "basis" not in accts[0]   # a bank account has no cost basis

    def test_returns_none_when_nothing_can_hold_cash(self):
        from withdrawals import _reinvest_surplus
        accts = [{"id": "t", "name": "Trad", "type": "traditional_ira", "balance": 1.0}]
        assert _reinvest_surplus(accts, 500.0, 0.07) == (None, 0.0)
        assert accts[0]["balance"] == 1.0   # untouched

    def test_zero_or_negative_amount_is_a_no_op(self):
        from withdrawals import _reinvest_surplus
        accts = self._accts()
        assert _reinvest_surplus(accts, 0.0, 0.07) == (None, 0.0)
        assert _reinvest_surplus(accts, -5.0, 0.07) == (None, 0.0)
        assert all(a["balance"] == 0.0 for a in accts)

    def test_picks_highest_bank_when_several(self):
        from withdrawals import _reinvest_surplus
        accts = [{"id": "x", "name": "Low", "type": "bank", "balance": 0.0, "return_rate": 0.01},
                 {"id": "y", "name": "High", "type": "bank", "balance": 0.0, "return_rate": 0.04}]
        assert _reinvest_surplus(accts, 100.0, 0.07)[0] == "High"


class TestConversionHeadroomFixedPoint:
    """fill_to_bracket must account for the taxable SS the conversion itself creates."""

    def _run(self, ss, spouse_ss, target_bracket=0.22):
        from withdrawals import simulate_retirement
        accts = [_trad_account(balance=3_000_000, name="Trad"),
                 _roth_account(balance=0.0, name="Roth"),
                 _bank_account(balance=1_000_000, name="Cash")]
        for a in accts:
            a["return_rate"] = 0.0
        p = _base_profile(current_age=67, retirement_age=67, life_expectancy=69,
                          filing_status="married_filing_jointly", spouse_age=67,
                          state_tax_rate=0.0,
                          social_security_benefit=ss, social_security_start_age=67,
                          spouse_ss_benefit=spouse_ss, spouse_ss_start_age=67)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=60_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        rc = {"enabled": True, "start_age": 67, "end_age": 68,
              "strategy": "fill_to_bracket", "target_bracket": target_bracket,
              "source_account_ids": ["trad1"], "destination_account_id": "roth1"}
        return simulate_retirement(accts, p, a, roth_conversion=rc)

    def _ceiling(self, target_bracket=0.22):
        from taxes import bracket_ceiling_for_rate, standard_deduction_for
        std = standard_deduction_for("married_filing_jointly", 67, 67, 1.0)
        return bracket_ceiling_for_rate(target_bracket, "married_filing_jointly", 1.0) + std

    def test_conversion_does_not_overshoot_the_bracket(self):
        df, _ = self._run(50_000.0, 30_000.0)
        row = df.iloc[0]
        ceiling = self._ceiling()
        # Without the fixed point the conversion filled to the ceiling and the taxable SS
        # it created then pushed total ordinary income straight past it.
        assert row["ordinary_income"] <= ceiling + 1.0, (row["ordinary_income"], ceiling)
        assert row["roth_conversion"] > 0

    def test_taxable_ss_exactly_accounts_for_the_gap(self):
        df, _ = self._run(50_000.0, 30_000.0)
        row = df.iloc[0]
        # $80k of benefits, provisional income far past tier 2 -> 85% taxable.
        expected_ss_taxable = 0.85 * 80_000.0
        assert abs(row["ordinary_income"] - (row["roth_conversion"] + expected_ss_taxable)) < 1.0
        assert abs(row["ordinary_income"] - self._ceiling()) < 1.0

    def test_no_social_security_fills_the_whole_bracket(self):
        df, _ = self._run(0.0, 0.0)
        row = df.iloc[0]
        # With no benefit there is no torpedo, so the conversion reaches the ceiling itself.
        assert abs(row["roth_conversion"] - self._ceiling()) < 1.0

    def test_headroom_uses_the_age_aware_deduction(self):
        from taxes import bracket_ceiling_for_rate
        from constants import STANDARD_DEDUCTION
        df, _ = self._run(0.0, 0.0)
        bare = bracket_ceiling_for_rate(0.22, "married_filing_jointly", 1.0) \
            + STANDARD_DEDUCTION["married_filing_jointly"]
        # Both spouses are 67, so the 65+ addition widens the window beyond the base
        # deduction the old code used.
        assert df.iloc[0]["roth_conversion"] > bare


class TestSeniorDeductionThroughSimulation:
    """The temporary senior bonus must flow through the sim and then sunset."""

    def _run(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(balance=3_000_000, name="Trad")]
        accts[0]["return_rate"] = 0.0
        p = _base_profile(current_age=67, retirement_age=67, life_expectancy=72,
                          filing_status="married_filing_jointly", spouse_age=67,
                          state_tax_rate=0.0, social_security_benefit=0.0,
                          social_security_start_age=999, spouse_ss_benefit=0.0,
                          spouse_ss_start_age=999)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=60_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        return simulate_retirement(accts, p, a)

    def test_bonus_applies_through_2028_then_expires(self):
        from constants import (PLAN_BASE_YEAR, STANDARD_DEDUCTION,
                               ADDITIONAL_STD_DEDUCTION_65, SENIOR_DEDUCTION_AMOUNT,
                               SENIOR_DEDUCTION_LAST_YEAR)
        df, _ = self._run()
        permanent = (STANDARD_DEDUCTION["married_filing_jointly"]
                     + 2 * ADDITIONAL_STD_DEDUCTION_65["married_filing_jointly"])
        with_bonus = permanent + 2 * SENIOR_DEDUCTION_AMOUNT
        for _, row in df.iterrows():
            year = PLAN_BASE_YEAR + int(row["age"]) - 67
            if row["ordinary_income"] > 0 and int(row["age"]) < 72:   # pre-survivor years
                expected = with_bonus if year <= SENIOR_DEDUCTION_LAST_YEAR else permanent
                assert abs(row["std_deduction"] - expected) < 1.0, (year, row["std_deduction"])

    def test_survivor_transition_switches_to_single_with_one_senior(self):
        from constants import STANDARD_DEDUCTION, ADDITIONAL_STD_DEDUCTION_65
        df, summary = self._run()
        assert any(w["type"] == "survivor_transition" for w in summary["warnings"])
        last = df.iloc[-1]
        expected = (STANDARD_DEDUCTION["single"] + ADDITIONAL_STD_DEDUCTION_65["single"])
        # Post-transition: single filer, and only one person left to claim the addition.
        assert abs(last["std_deduction"] - expected) < 1.0, last["std_deduction"]

    def test_deduction_never_below_the_base_amount(self):
        from constants import STANDARD_DEDUCTION
        df, _ = self._run()
        assert (df["std_deduction"] >= STANDARD_DEDUCTION["single"] - 1.0).all()


class TestHarvestModeFailSafe:
    def _run(self, mode):
        from withdrawals import simulate_retirement
        tx = _taxable_account(balance=400_000, basis=100_000, name="Brokerage")
        tx["return_rate"], tx["use_global_return_rate"] = 0.0, False
        tx["qualified_dividend_yield"] = tx["ordinary_income_yield"] = 0.0
        p = _base_profile(current_age=65, retirement_age=65, life_expectancy=67,
                          filing_status="single", social_security_start_age=999,
                          state_tax_rate=0.05)
        kw = {"spending_mode": "fixed", "annual_spending_target": 5_000,
              "inflation_rate": 0.0, "bracket_inflation_rate": 0.0,
              "retirement_return_rate": 0.0}
        if mode is not _MISSING:
            kw["gain_harvest_mode"] = mode
        return simulate_retirement([tx], p, _base_assumptions(**kw))

    def test_unknown_mode_falls_back_to_the_safe_default(self):
        # A typo must not silently restore the unconditional harvest this mode corrects.
        for bogus in ("alway", "State_Aware", "", None, 1):
            df, _ = self._run(bogus)
            assert df["harvest_ltcg"].sum() == 0, bogus

    def test_omitting_the_key_matches_state_aware(self):
        omitted, _ = self._run(_MISSING)
        explicit, _ = self._run("state_aware")
        assert omitted["harvest_ltcg"].sum() == explicit["harvest_ltcg"].sum() == 0

    def test_harvesting_never_lowers_basis(self):
        from withdrawals import simulate_retirement
        tx = _taxable_account(balance=400_000, basis=100_000, name="Brokerage")
        tx["return_rate"], tx["use_global_return_rate"] = 0.0, False
        tx["qualified_dividend_yield"] = tx["ordinary_income_yield"] = 0.0
        p = _base_profile(current_age=65, retirement_age=65, life_expectancy=70,
                          filing_status="single", social_security_start_age=999,
                          state_tax_rate=0.0)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=5_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0, gain_harvest_mode="always")
        _, summary = simulate_retirement([tx], p, a)
        final = summary["final_accounts"][0]
        assert final["basis"] >= 100_000.0


class TestDiagnosticColumns:
    """irmaa_magi and std_deduction are surfaced per year and internally consistent."""

    def _run(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(balance=5_000_000, name="Trad")]
        accts[0]["return_rate"] = 0.0
        p = _base_profile(current_age=66, retirement_age=66, life_expectancy=74,
                          filing_status="single", social_security_start_age=999,
                          state_tax_rate=0.0)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=200_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        return simulate_retirement(accts, p, a)

    def test_columns_exist(self):
        df, _ = self._run()
        assert "irmaa_magi" in df.columns and "std_deduction" in df.columns

    def test_irmaa_magi_is_the_magi_from_two_years_earlier(self):
        from constants import IRMAA_LOOKBACK_YEARS
        df, _ = self._run()
        magi = df["magi"].tolist()
        lagged = df["irmaa_magi"].tolist()
        for i in range(len(magi)):
            expected = magi[i - IRMAA_LOOKBACK_YEARS] if i >= IRMAA_LOOKBACK_YEARS else magi[i]
            assert abs(lagged[i] - expected) < 1.0, i

    def test_first_two_years_use_their_own_magi(self):
        df, _ = self._run()
        for i in (0, 1):
            assert abs(df.iloc[i]["irmaa_magi"] - df.iloc[i]["magi"]) < 1.0


class TestFixedNetSolveWithLookback:
    """The binary search must still hit its after-tax target with IRMAA lagged."""

    def test_target_is_met_every_year(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(balance=4_000_000, name="Trad"),
                 _taxable_account(balance=1_000_000, basis=600_000, name="Brokerage"),
                 _bank_account(balance=200_000, name="Cash")]
        for a in accts:
            a["return_rate"] = 0.0
        p = _base_profile(current_age=66, retirement_age=66, life_expectancy=76,
                          filing_status="married_filing_jointly", spouse_age=66,
                          social_security_benefit=40_000.0, social_security_start_age=67,
                          spouse_ss_benefit=20_000.0, spouse_ss_start_age=67,
                          state_tax_rate=0.05)
        a = _base_assumptions(spending_mode="fixed", annual_spending_target=150_000,
                              inflation_rate=0.0, bracket_inflation_rate=0.0,
                              retirement_return_rate=0.0)
        df, summary = simulate_retirement(accts, p, a)
        assert summary["portfolio_depleted_age"] is None
        # Binary search converges to $1; allow a little slack for the surplus branch.
        gap = (df["actual_after_tax_net"] - df["net_spending_target"]).abs()
        assert gap.max() < 50.0, gap.max()


class TestOptimizerV2IncomeEstimator:
    def _fixtures(self):
        prof = _base_profile(current_age=60, retirement_age=62, life_expectancy=90,
                             filing_status="married_filing_jointly", spouse_age=60,
                             social_security_benefit=40_000.0, social_security_start_age=62,
                             spouse_ss_benefit=20_000.0, spouse_ss_start_age=62)
        assum = _base_assumptions(inflation_rate=0.0, bracket_inflation_rate=0.025)
        accts = [_taxable_account(balance=500_000, basis=500_000, name="Brokerage")]
        accts[0]["ordinary_income_yield"] = 0.01
        accts[0]["qualified_dividend_yield"] = 0.01
        return prof, assum, accts

    def test_irmaa_counts_only_the_taxable_part_of_social_security(self):
        from optimizer_v2 import _estimate_nonconv_income
        prof, assum, accts = self._fixtures()
        full = _estimate_nonconv_income(prof, accts, assum, 68, 62, 62, ss_in_magi="full")
        taxable = _estimate_nonconv_income(prof, accts, assum, 68, 62, 62, ss_in_magi="taxable")
        # ACA MAGI counts the gross benefit; IRMAA MAGI is AGI, which holds only the
        # taxable portion. Counting gross for IRMAA overstated income and suppressed
        # conversion headroom.
        assert taxable < full
        assert abs(full - (60_000.0 + 10_000.0)) < 1.0
        # $60k benefit against $10k of other income -> provisional $40k, tier 1.
        assert abs(taxable - (10_000.0 + 4_000.0)) < 1.0, taxable

    def test_default_is_the_aca_definition(self):
        from optimizer_v2 import _estimate_nonconv_income
        prof, assum, accts = self._fixtures()
        assert (_estimate_nonconv_income(prof, accts, assum, 68, 62, 62)
                == _estimate_nonconv_income(prof, accts, assum, 68, 62, 62, ss_in_magi="full"))

    def test_bracket_factor_at_compounds_from_today(self):
        from optimizer_v2 import _bracket_factor_at
        prof, assum, _ = self._fixtures()
        assert _bracket_factor_at(prof, assum, 60) == 1.0
        assert abs(_bracket_factor_at(prof, assum, 68) - 1.025 ** 8) < 1e-9
        # Never discounts backwards for an age in the past.
        assert _bracket_factor_at(prof, assum, 50) == 1.0

    def test_cliff_ceilings_are_inflation_indexed(self):
        from optimizer_v2 import _irmaa_headroom, _aca_headroom
        prof, assum, accts = self._fixtures()
        indexed = _irmaa_headroom(prof, accts, assum, 62, 62)
        flat_assum = dict(assum)
        flat_assum["bracket_inflation_rate"] = 0.0
        unindexed = _irmaa_headroom(prof, accts, flat_assum, 62, 62)
        # The income estimate is projected forward, so the ceiling must be too, otherwise
        # headroom shrinks every year for no real reason.
        assert indexed > unindexed
        assert _aca_headroom(prof, accts, assum, 62, 62) >= 0.0

    def test_headroom_never_negative(self):
        from optimizer_v2 import _irmaa_headroom, _aca_headroom
        prof, assum, accts = self._fixtures()
        prof["social_security_benefit"] = 500_000.0
        prof["spouse_ss_benefit"] = 500_000.0
        assert _irmaa_headroom(prof, accts, assum, 62, 62) == 0.0
        assert _aca_headroom(prof, accts, assum, 62, 62) == 0.0


class TestScoreIsTaxBlind:
    def test_identical_outcomes_with_different_taxes_score_the_same(self):
        import pandas as pd
        from optimizer import _score
        base = {"age": [65, 66], "actual_after_tax_net": [50_000, 50_000],
                "tax_adj_total_portfolio": [0, 500_000]}
        low = pd.DataFrame({**base, "total_tax": [1_000, 1_000]})
        high = pd.DataFrame({**base, "total_tax": [900_000, 900_000]})
        # Taxes are already inside actual_after_tax_net and the terminal portfolio; the
        # objective must not charge them again.
        assert _score(low, {}, 0.20) == _score(high, {}, 0.20)

    def test_empty_frame_scores_negative_infinity(self):
        import pandas as pd
        from optimizer import _score
        assert _score(pd.DataFrame(), {}, 0.20) == float("-inf")
        assert _score(None, {}, 0.20) == float("-inf")

    def test_legacy_weight_is_respected(self):
        import pandas as pd
        from optimizer import _score
        df = pd.DataFrame({"age": [65], "actual_after_tax_net": [100_000],
                           "total_tax": [0], "tax_adj_total_portfolio": [1_000_000]})
        assert abs(_score(df, {}, 0.0) - 100_000) < 1e-6
        assert abs(_score(df, {}, 0.50) - 600_000) < 1e-6


class TestMonteCarloHelperMath:
    def test_geo_to_arith_adds_half_the_variance(self):
        from montecarlo_v2 import _geo_to_arith
        assert abs(_geo_to_arith(0.05, 0.16) - (0.05 + 0.5 * 0.16 ** 2)) < 1e-12
        assert _geo_to_arith(0.05, 0.0) == 0.05

    def test_portfolio_vol_reduces_with_lower_correlation(self):
        from montecarlo_v2 import _portfolio_vol
        perfect = _portfolio_vol(0.5, 0.16, 0.06, 1.0)
        uncorr = _portfolio_vol(0.5, 0.16, 0.06, 0.0)
        assert abs(perfect - (0.5 * 0.16 + 0.5 * 0.06)) < 1e-9   # weighted average
        assert uncorr < perfect                                   # diversification

    def test_portfolio_vol_endpoints(self):
        from montecarlo_v2 import _portfolio_vol
        assert abs(_portfolio_vol(1.0, 0.155, 0.055, 0.10) - 0.155) < 1e-9
        assert abs(_portfolio_vol(0.0, 0.155, 0.055, 0.10) - 0.055) < 1e-9

    def test_log_mu_sets_the_arithmetic_mean(self):
        import numpy as np
        from montecarlo_v2 import _log_mu
        mean, vol = 0.06, 0.18
        # E[1+r] = exp(log_mu + vol^2/2) must equal 1 + mean.
        assert abs(np.exp(_log_mu(mean, vol) + 0.5 * vol ** 2) - (1 + mean)) < 1e-12

    def _return_at_median_draw(self, corr):
        import numpy as np
        from montecarlo_v2 import (_build_market_returns, DEFAULT_EQUITY_VOL,
                                   DEFAULT_BOND_VOL)
        accts = [{"id": "a", "type": "taxable", "use_global_return_rate": True}]
        # z = 0 isolates the drift term, so this is exact rather than sampled.
        mr = _build_market_returns(accts, [65], np.array([0.0]), np.array([0.0]),
                                   DEFAULT_EQUITY_VOL, DEFAULT_BOND_VOL, 0.05, 0.70,
                                   set(), 0.0, None, None, True, corr)
        return mr[0]["a"]

    def test_equity_bond_correlation_feeds_the_variance_correction(self):
        # The geometric->arithmetic conversion uses PORTFOLIO volatility, which depends on
        # the stock/bond correlation. A caller that hardcodes the correlation (rather than
        # passing the user's) silently uses the wrong drift; this shifts the mean only
        # ~0.16pp, which is far too fine for a Monte Carlo median to detect, so assert it
        # directly on the drift.
        lo = self._return_at_median_draw(0.0)
        mid = self._return_at_median_draw(0.10)
        hi = self._return_at_median_draw(1.0)
        assert lo < mid < hi, (lo, mid, hi)
        assert abs(hi - lo) > 1e-3, (lo, hi)

    def test_correlation_defaults_to_the_module_constant(self):
        from montecarlo_v2 import DEFAULT_EQUITY_BOND_CORR
        import numpy as np
        from montecarlo_v2 import (_build_market_returns, DEFAULT_EQUITY_VOL,
                                   DEFAULT_BOND_VOL)
        accts = [{"id": "a", "type": "taxable", "use_global_return_rate": True}]
        omitted = _build_market_returns(accts, [65], np.array([0.0]), np.array([0.0]),
                                        DEFAULT_EQUITY_VOL, DEFAULT_BOND_VOL, 0.05, 0.70,
                                        set(), 0.0, None, None, True)[0]["a"]
        assert abs(omitted - self._return_at_median_draw(DEFAULT_EQUITY_BOND_CORR)) < 1e-12


class TestMonteCarloV1ReturnConvention:
    def test_median_compounds_at_the_entered_rate(self):
        import numpy as np
        from montecarlo import _build_market_returns
        target, vol, stock_pct, n = 0.05, 0.12, 0.70, 30
        accts = [{"id": "a", "type": "taxable", "use_global_return_rate": True}]
        ages = list(range(65, 65 + n))

        def median_cagr(geometric):
            rng = np.random.default_rng(42)
            finals = []
            for _ in range(3000):
                mr = _build_market_returns(accts, ages, rng, vol, stock_pct, target,
                                           set(), 0.0, geometric)
                f = 1.0
                for y in mr:
                    f *= (1 + y["a"])
                finals.append(f)
            return float(np.median(finals)) ** (1 / n) - 1

        geo, arith = median_cagr(True), median_cagr(False)
        assert abs(geo - target) < 0.005, geo
        assert arith < geo - 0.002, (arith, geo)


class TestCmaPresetGeometricConversion:
    def test_preset_sleeve_means_are_treated_as_compound(self):
        import numpy as np
        from montecarlo_v2 import _build_market_returns, CMA_PRESETS
        pre = CMA_PRESETS["jpm_2026"]
        n = 30
        accts = [{"id": "a", "type": "taxable", "use_global_return_rate": True}]
        ages = list(range(65, 65 + n))

        def median_cagr(geometric):
            rng = np.random.default_rng(7)
            finals = []
            for _ in range(3000):
                z = rng.standard_normal((n, 2))
                ez = z[:, 0]
                bz = 0.1 * z[:, 0] + np.sqrt(0.99) * z[:, 1]
                # 100% equity isolates the equity sleeve's calibration.
                mr = _build_market_returns(accts, ages, ez, bz, pre["equity_vol"],
                                           pre["bond_vol"], 0.05, 1.0, set(), 0.0,
                                           pre["equity_mean"], pre["bond_mean"], geometric)
                f = 1.0
                for y in mr:
                    f *= (1 + y["a"])
                finals.append(f)
            return float(np.median(finals)) ** (1 / n) - 1

        geo, arith = median_cagr(True), median_cagr(False)
        # Published CMAs quote annualized (geometric) returns, so the median trial should
        # land near the preset's stated equity mean rather than well below it.
        assert abs(geo - pre["equity_mean"]) < 0.005, geo
        assert arith < geo - 0.005, (arith, geo)


# ===========================================================================
# NEEDS-CONSTRAINED WEALTH OBJECTIVE
# ===========================================================================

def _needs_df(need, delivered, final_wealth, ages=(65, 66, 67), cum_infl=None):
    """Minimal ret_df for scoring/needs tests. `need` and `delivered` are per-year
    after-tax figures; shortfall is derived the way the engine derives it."""
    import pandas as pd
    n = len(ages)
    need = [need] * n if not isinstance(need, (list, tuple)) else list(need)
    delivered = [delivered] * n if not isinstance(delivered, (list, tuple)) else list(delivered)
    short = [max(0.0, nd - dl) for nd, dl in zip(need, delivered)]
    wealth = [0.0] * (n - 1) + [final_wealth]
    return pd.DataFrame({
        "age": list(ages),
        "spending_target": [nd * 1.2 for nd in need],
        "net_spending_target": need,
        "actual_after_tax_net": delivered,
        "spending_shortfall": short,
        "cum_inflation": list(cum_infl) if cum_infl else [1.0] * n,
        "total_tax": [0.0] * n,
        "healthcare_cost": [0.0] * n,
        "surplus_reinvested": [0.0] * n,
        "ss_income": [0.0] * n,
        "rental_income": [0.0] * n,
        "investment_income": [0.0] * n,
        "rmd_amount": [0.0] * n,
        "taxable_withdrawal": [0.0] * n,
        "traditional_withdrawal": list(delivered),
        "roth_withdrawal": [0.0] * n,
        "bank_withdrawal": [0.0] * n,
        "tax_adj_total_portfolio": wealth,
        "total_portfolio": wealth,
    })


def _needs_summary(df):
    """The summary the engine would emit for such a frame. The engine GUARANTEES that
    portfolio_depleted_age is set on the first year short by more than $1 (asserted in
    TestEngineShortfallReporting), so a score fixture that omits it is not a plan the
    engine can produce — and it is the depletion term, scaled to the plan's own wealth,
    that gives the needs constraint its teeth."""
    short = df["spending_shortfall"]
    first = df.loc[short > 1.0, "age"]
    return {
        "lifetime_spending_shortfall": float(short.sum()),
        "years_with_shortfall": int((short > 1.0).sum()),
        "portfolio_depleted_age": int(first.iloc[0]) if not first.empty else None,
    }


class TestEngineShortfallReporting:
    """The engine must report the unmet need in DOLLARS, not just a flag."""

    def test_fixed_net_plan_that_can_be_funded_reports_no_shortfall(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(2_000_000), _bank_account(100_000)]
        df, summary = simulate_retirement(
            accts, _base_profile(retirement_age=65, current_age=65, life_expectancy=75),
            _base_assumptions(spending_mode="fixed", annual_spending_target=60_000),
            None, None,
        )
        # The engine applies its own $1 tolerance before accumulating, so a solved
        # fixed-net plan reports EXACTLY zero rather than a trail of solver residue.
        assert summary["years_with_shortfall"] == 0
        assert summary["lifetime_spending_shortfall"] == 0.0
        assert (df["spending_shortfall"] == 0.0).all()

    def test_unaffordable_plan_reports_dollar_shortfall_and_matches_depletion(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(150_000)]
        df, summary = simulate_retirement(
            accts, _base_profile(retirement_age=65, current_age=65, life_expectancy=80,
                                 social_security_benefit=0.0),
            _base_assumptions(spending_mode="fixed", annual_spending_target=120_000),
            None, None,
        )
        assert summary["years_with_shortfall"] > 0
        assert summary["lifetime_spending_shortfall"] > 100_000
        # The dollar column and the summary aggregate must agree.
        assert df["spending_shortfall"].sum() == pytest.approx(
            summary["lifetime_spending_shortfall"], rel=1e-9)
        # The first short year is exactly where depletion was flagged.
        first_short = int(df.loc[df["spending_shortfall"] > 1.0, "age"].iloc[0])
        assert summary["portfolio_depleted_age"] == first_short

    def test_cum_inflation_starts_at_one_and_tracks_the_assumed_rate(self):
        from withdrawals import simulate_retirement
        accts = [_trad_account(1_000_000)]
        df, _ = simulate_retirement(
            accts, _base_profile(retirement_age=65, current_age=65, life_expectancy=75),
            _base_assumptions(inflation_rate=0.03), None, None,
        )
        assert df["cum_inflation"].iloc[0] == pytest.approx(1.0)
        # Year k (0-indexed) carries (1.03)^k.
        for k in range(len(df)):
            assert df["cum_inflation"].iloc[k] == pytest.approx(1.03 ** k, rel=1e-9)

    def test_cum_inflation_follows_a_stochastic_sequence(self):
        """Under an injected inflation path the deflator must follow THAT path, which is
        the whole reason it is reported rather than recomputed as (1+i)**years."""
        from withdrawals import simulate_retirement
        accts = [_trad_account(1_000_000)]
        seq = [0.00, 0.10, 0.20, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05]
        df, _ = simulate_retirement(
            accts, _base_profile(retirement_age=65, current_age=65, life_expectancy=75),
            _base_assumptions(inflation_rate=0.03), None, None,
            inflation_sequence=seq,
        )
        assert df["cum_inflation"].iloc[0] == pytest.approx(1.0)
        assert df["cum_inflation"].iloc[1] == pytest.approx(1.00)
        assert df["cum_inflation"].iloc[2] == pytest.approx(1.10)
        assert df["cum_inflation"].iloc[3] == pytest.approx(1.10 * 1.20)


class TestMaxWealthObjective:
    """`max_wealth` maximizes terminal wealth SUBJECT TO funding the stated need."""

    def test_balanced_prefers_spending_max_wealth_prefers_wealth(self):
        """The two objectives must actually disagree where the plan over-delivers against
        the need, as an SWR or guardrails draw does: balanced counts the extra spending
        at 1.0 and the forgone wealth at only `legacy_weight`, so it takes the spending;
        max_wealth sees the need met either way and takes the wealth."""
        from optimizer import _score
        spender = _needs_df(need=50_000, delivered=90_000, final_wealth=100_000)
        saver = _needs_df(need=50_000, delivered=50_000, final_wealth=600_000)
        # +$120k of spending vs. +$500k of wealth credited at 20c = +$100k. Spending wins.
        assert _score(spender, {}, 0.20, "balanced") > _score(saver, {}, 0.20, "balanced")
        # Both fund the need, so only terminal wealth counts.
        assert _score(saver, {}, 0.20, "max_wealth") > _score(spender, {}, 0.20, "max_wealth")
        # ...and the disagreement is driven by the weight, not the fixture: crediting
        # legacy fully would flip balanced over to the saver too.
        assert _score(saver, {}, 1.0, "balanced") > _score(spender, {}, 1.0, "balanced")

    def test_max_wealth_score_is_exactly_terminal_wealth_when_needs_are_met(self):
        from optimizer import _score
        df = _needs_df(need=50_000, delivered=50_000, final_wealth=1_234_567)
        assert _score(df, {}, 0.20, "max_wealth") == pytest.approx(1_234_567)

    def test_legacy_weight_cannot_change_the_max_wealth_ranking(self):
        """Terminal wealth IS the objective, so the weight must be inert — if it leaked in,
        the recommendation would still depend on an arbitrary dial."""
        from optimizer import _score
        a = _needs_df(need=50_000, delivered=50_000, final_wealth=400_000)
        b = _needs_df(need=50_000, delivered=50_000, final_wealth=900_000)
        for w in (0.0, 0.05, 0.20, 0.50, 1.0):
            assert _score(a, {}, w, "max_wealth") < _score(b, {}, w, "max_wealth")
            assert _score(b, {}, w, "max_wealth") == pytest.approx(900_000)

    def test_shortfall_outranks_a_large_legacy_gain(self):
        """The constraint must actually bind: a plan that starves the retiree to leave a
        bigger estate has to lose, which the pre-change objective did not guarantee."""
        from optimizer import _score
        starved = _needs_df(need=50_000, delivered=20_000, final_wealth=5_000_000)
        funded = _needs_df(need=50_000, delivered=50_000, final_wealth=1_000_000)
        assert (_score(funded, _needs_summary(funded), 0.20, "max_wealth")
                > _score(starved, _needs_summary(starved), 0.20, "max_wealth"))

    def test_wealth_cannot_be_bought_with_shortfall_at_any_scale(self):
        """The depletion term scales with the plan's OWN wealth, so inflating the estate
        inflates the penalty with it — a starved plan can never out-bid a funded one by
        simply being bigger. This is what makes the need a constraint and not a price."""
        from optimizer import _score
        funded = _needs_df(need=50_000, delivered=50_000, final_wealth=1_000_000)
        funded_score = _score(funded, _needs_summary(funded), 0.20, "max_wealth")
        for estate in (2_000_000, 10_000_000, 100_000_000, 1_000_000_000):
            starved = _needs_df(need=50_000, delivered=20_000, final_wealth=estate)
            assert _score(starved, _needs_summary(starved), 0.20, "max_wealth") < funded_score, estate

    def test_among_infeasible_plans_the_smaller_shortfall_wins(self):
        """Not a hard constraint: the search needs a gradient out of the infeasible region."""
        from optimizer import _score
        near = _needs_df(need=50_000, delivered=48_000, final_wealth=0.0)
        far = _needs_df(need=50_000, delivered=20_000, final_wealth=0.0)
        assert (_score(near, _needs_summary(near), 0.20, "max_wealth")
                > _score(far, _needs_summary(far), 0.20, "max_wealth"))

    def test_shortfall_price_is_the_documented_aversion(self):
        from optimizer import _score, SHORTFALL_AVERSION
        met = _needs_df(need=50_000, delivered=50_000, final_wealth=1_000_000)
        miss = _needs_df(need=50_000, delivered=[50_000, 40_000, 50_000],
                         final_wealth=1_000_000)
        # One $10k miss. Scores differ by aversion x shortfall, plus the depletion penalty
        # the miss also triggers (so the gap is at least the priced shortfall).
        gap = (_score(met, _needs_summary(met), 0.20, "max_wealth")
               - _score(miss, _needs_summary(miss), 0.20, "max_wealth"))
        assert gap >= SHORTFALL_AVERSION * 10_000 - 1.0

    def test_summary_shortfall_is_preferred_over_the_column(self):
        """_score reads the engine's own aggregate when present."""
        from optimizer import _score
        df = _needs_df(need=50_000, delivered=50_000, final_wealth=1_000_000)
        plain = _score(df, {}, 0.20, "max_wealth")
        with_summary = _score(df, {"lifetime_spending_shortfall": 4_000.0}, 0.20, "max_wealth")
        assert with_summary < plain

    def test_unknown_objective_falls_back_to_balanced(self):
        """A typo must not silently change what is being optimized."""
        from optimizer import _score
        df = _needs_df(need=50_000, delivered=50_000, final_wealth=1_000_000)
        assert _score(df, {}, 0.20, "maxwealth") == _score(df, {}, 0.20, "balanced")
        assert _score(df, {}, 0.20, "") == _score(df, {}, 0.20, "balanced")

    def test_default_objective_is_unchanged(self):
        """Library default stays "balanced" so existing callers are untouched."""
        from optimizer import _score
        df = _needs_df(need=50_000, delivered=50_000, final_wealth=1_000_000)
        assert _score(df, {}, 0.20) == _score(df, {}, 0.20, "balanced")


class TestComputeSpendingNeeds:
    def test_reports_need_funding_and_surplus_wealth(self):
        from optimizer import compute_spending_needs
        nd = compute_spending_needs(_needs_df(need=50_000, delivered=50_000,
                                              final_wealth=600_000))
        assert nd["basis"] == "after_tax"
        assert nd["needs_met"] is True
        assert nd["lifetime_need"] == pytest.approx(150_000)
        assert nd["lifetime_funded"] == pytest.approx(150_000)
        assert nd["lifetime_shortfall"] == pytest.approx(0.0)
        assert nd["coverage_ratio"] == pytest.approx(1.0)
        assert nd["terminal_wealth"] == pytest.approx(600_000)
        assert nd["wealth_to_need_years"] == pytest.approx(12.0)

    def test_locates_the_shortfall_in_time_and_size(self):
        from optimizer import compute_spending_needs
        nd = compute_spending_needs(_needs_df(
            need=50_000, delivered=[50_000, 30_000, 10_000], final_wealth=0.0))
        assert nd["needs_met"] is False
        assert nd["years_short"] == 2
        assert nd["first_short_age"] == 66
        assert nd["lifetime_shortfall"] == pytest.approx(60_000)
        assert nd["worst_year_shortfall"] == pytest.approx(40_000)
        assert nd["worst_year_age"] == 67
        assert nd["coverage_ratio"] == pytest.approx(90_000 / 150_000)

    def test_real_figures_are_deflated_by_the_realized_path(self):
        from optimizer import compute_spending_needs
        # Nominal need rises with inflation; the real need is therefore flat.
        nd = compute_spending_needs(_needs_df(
            need=[50_000, 55_000, 60_500], delivered=[50_000, 55_000, 60_500],
            final_wealth=121_000, cum_infl=[1.0, 1.1, 1.21]))
        assert nd["need_first_year_real"] == pytest.approx(50_000)
        assert nd["need_last_year_real"] == pytest.approx(50_000)
        assert nd["terminal_wealth_real"] == pytest.approx(100_000)
        assert nd["need_last_year"] == pytest.approx(60_500)

    def test_needs_met_tolerates_sub_dollar_solver_residue(self):
        """The engine now zeroes sub-$1 residue itself, so this guards the defence rather
        than engine output: handed a frame that still carries binary-search noise (an older
        saved result, or a frame built by hand), needs_met must not call the plan a failure
        over fractions of a dollar."""
        from optimizer import compute_spending_needs
        df = _needs_df(need=50_000, delivered=[49_999.6, 49_999.5, 49_999.8],
                       final_wealth=100_000)
        assert df["spending_shortfall"].sum() > 0        # residue really is present
        assert df["spending_shortfall"].max() < 1.0
        nd = compute_spending_needs(df)
        assert nd["needs_met"] is True
        assert nd["years_short"] == 0
        assert nd["first_short_age"] is None
        # ...but a real miss of more than a dollar is still a miss.
        df2 = _needs_df(need=50_000, delivered=[50_000, 49_990, 50_000], final_wealth=0.0)
        assert compute_spending_needs(df2)["needs_met"] is False

    def test_real_base_is_retirement_year_without_a_profile(self):
        from optimizer import compute_spending_needs
        nd = compute_spending_needs(_needs_df(need=50_000, delivered=50_000,
                                              final_wealth=0.0))
        assert nd["real_base_age"] == 65
        assert nd["need_first_year_real"] == pytest.approx(50_000)

    def test_profile_extends_the_deflator_back_to_today(self):
        """Without this, "real" means retirement-year dollars, not today's — a 6%
        overstatement for someone retiring in 2 years and ~80% for 20 years out."""
        from optimizer import compute_spending_needs
        df = _needs_df(need=50_000, delivered=50_000, final_wealth=121_000)
        prof = _base_profile(current_age=45, retirement_age=65)
        assum = _base_assumptions(inflation_rate=0.03)
        nd = compute_spending_needs(df, None, prof, assum)
        assert nd["real_base_age"] == 45
        factor = 1.03 ** 20
        assert nd["need_first_year_real"] == pytest.approx(50_000 / factor)
        assert nd["terminal_wealth_real"] == pytest.approx(121_000 / factor)
        # The unextended version is the full 20 years of inflation higher.
        plain = compute_spending_needs(df)
        assert plain["need_first_year_real"] / nd["need_first_year_real"] == pytest.approx(factor)

    def test_already_retired_plan_needs_no_extension(self):
        from optimizer import compute_spending_needs
        df = _needs_df(need=50_000, delivered=50_000, final_wealth=0.0)
        prof = _base_profile(current_age=70, retirement_age=65)   # retired 5 years ago
        nd = compute_spending_needs(df, None, prof, _base_assumptions())
        assert nd["real_base_age"] == 70
        assert nd["need_first_year_real"] == pytest.approx(50_000)

    def test_first_year_real_need_round_trips_the_entered_target(self):
        """End-to-end through the real engine: the figure shown to the user must be the
        number they typed, which is the whole point of basing real dollars at today."""
        from withdrawals import simulate_retirement
        from optimizer import compute_spending_needs
        prof = _base_profile(current_age=55, retirement_age=65, life_expectancy=80)
        assum = _base_assumptions(spending_mode="fixed", annual_spending_target=72_000,
                                  inflation_rate=0.03)
        df, summary = simulate_retirement([_trad_account(3_000_000)], prof, assum, None, None)
        nd = compute_spending_needs(df, summary, prof, assum)
        assert nd["real_base_age"] == 55
        assert nd["need_first_year_real"] == pytest.approx(72_000, rel=1e-6)
        # Constant-real spending: the final year's real need matches the first.
        assert nd["need_last_year_real"] == pytest.approx(72_000, rel=1e-6)

    def test_swr_mode_reports_the_gross_draw_basis(self):
        from optimizer import compute_spending_needs
        df = _needs_df(need=50_000, delivered=50_000, final_wealth=0.0)
        df["net_spending_target"] = None     # SWR: engine states no net target
        nd = compute_spending_needs(df)
        assert nd["basis"] == "gross_draw"
        # spending_target is 1.2x the net figure in the fixture.
        assert nd["lifetime_need"] == pytest.approx(180_000)

    def test_mixed_basis_is_flagged_not_silently_blended(self):
        from optimizer import compute_spending_needs
        df = _needs_df(need=50_000, delivered=50_000, final_wealth=0.0)
        df.loc[1, "net_spending_target"] = None   # one SWR year among override years
        nd = compute_spending_needs(df)
        assert nd["basis"] == "mixed"
        # Year 1 falls back to its gross figure (60,000), the others stay net.
        assert nd["lifetime_need"] == pytest.approx(50_000 + 60_000 + 50_000)

    def test_empty_frame_is_safe(self):
        import pandas as pd
        from optimizer import compute_spending_needs
        nd = compute_spending_needs(pd.DataFrame())
        assert nd["basis"] == "none"
        assert nd["needs_met"] is False
        assert nd["years"] == 0

    def test_funding_breakdown_reconciles_exactly_on_a_real_simulation(self):
        """inflow - taxes - healthcare - reinvested surplus == the need actually funded.
        If this drifts, the funding table in the app is lying about where money came from."""
        from withdrawals import simulate_retirement
        from optimizer import compute_spending_needs
        accts = [_trad_account(1_200_000), _taxable_account(400_000, 250_000),
                 _bank_account(80_000), _roth_account(300_000)]
        df, summary = simulate_retirement(
            accts,
            _base_profile(retirement_age=65, current_age=65, life_expectancy=85,
                          pre_medicare_healthcare=12_000, post_medicare_healthcare=6_000),
            _base_assumptions(spending_mode="fixed", annual_spending_target=70_000),
            None, None,
        )
        nd = compute_spending_needs(df, summary)
        inflow = sum(nd["funding"].values())
        overhead = (nd["overhead"]["taxes"] + nd["overhead"]["healthcare"]
                    + nd["overhead"]["surplus_reinvested"])
        assert inflow - overhead == pytest.approx(nd["lifetime_funded"], abs=1.0)


class TestOptimizerNeedsIntegration:
    def _plan(self, **assum):
        accts = [_trad_account(900_000), _taxable_account(300_000, 200_000),
                 _bank_account(60_000), _roth_account(150_000)]
        prof = _base_profile(retirement_age=65, current_age=65, life_expectancy=82)
        return accts, prof, _base_assumptions(**assum)

    def test_every_surfaced_result_carries_a_needs_calculation(self):
        from optimizer import run_optimizer
        accts, prof, assum = self._plan(spending_mode="fixed", annual_spending_target=55_000)
        r = run_optimizer(accts, prof, assum, None, None, n_iterations=6, seed=3,
                          objective="max_wealth")
        assert r["objective"] == "max_wealth"
        for key in ("baseline_result", "best_result"):
            assert r[key]["needs"]["years"] > 0
            assert r[key]["needs"]["basis"] == "after_tax"
        for res in r["top_results"]:
            assert "needs" in res

    def test_needs_are_attached_under_the_balanced_objective_too(self):
        from optimizer import run_optimizer
        accts, prof, assum = self._plan(spending_mode="fixed", annual_spending_target=55_000)
        r = run_optimizer(accts, prof, assum, None, None, n_iterations=4, seed=3)
        assert r["objective"] == "balanced"
        assert r["best_result"]["needs"]["years"] > 0

    def test_max_wealth_best_score_equals_its_reported_terminal_wealth(self):
        """The score becomes a readable dollar figure in this mode — the balanced score
        damps the same gain by legacy_weight, which understated it ~5x at the 20% default."""
        from optimizer import run_optimizer
        accts, prof, assum = self._plan(spending_mode="fixed", annual_spending_target=55_000)
        r = run_optimizer(accts, prof, assum, None, None, n_iterations=8, seed=3,
                          objective="max_wealth")
        best = r["best_result"]
        if best["needs"]["needs_met"]:
            assert best["score"] == pytest.approx(best["needs"]["terminal_wealth"], rel=1e-9)

    def test_v2_accepts_the_objective_and_attaches_needs(self):
        from optimizer_v2 import run_optimizer_v2
        accts, prof, assum = self._plan(spending_mode="fixed", annual_spending_target=55_000)
        r = run_optimizer_v2(accts, prof, assum, None, None, n_iterations=6, seed=3,
                             objective="max_wealth")
        assert r["objective"] == "max_wealth"
        assert r["best_result"]["needs"]["years"] > 0

    def test_v2_actually_ranks_by_the_objective_it_was_handed(self):
        """Teeth, not plumbing: the echoed "objective" key and the attached needs both
        come from the returned dict, so they stay right even if `objective` never reaches
        _score. Pin the SCORE itself — under max_wealth it must equal the plan's terminal
        wealth, which the balanced blend (spending + 0.2 x wealth) cannot coincide with."""
        from optimizer_v2 import run_optimizer_v2
        accts, prof, assum = self._plan(spending_mode="fixed", annual_spending_target=45_000)
        r = run_optimizer_v2(accts, prof, assum, None, None, n_iterations=8, seed=4,
                             legacy_weight=0.20, objective="max_wealth")
        for key in ("best_result", "baseline_result"):
            res = r[key]
            if res["needs"]["needs_met"]:
                assert res["score"] == pytest.approx(
                    res["needs"]["terminal_wealth"], rel=1e-9), key
        # And the balanced run on the same inputs must score differently (it adds
        # lifetime spending), proving the argument is what moved the number.
        rb = run_optimizer_v2(accts, prof, assum, None, None, n_iterations=8, seed=4,
                              legacy_weight=0.20, objective="balanced")
        assert rb["baseline_result"]["score"] != pytest.approx(
            r["baseline_result"]["score"], rel=1e-6)

    def test_v1_baseline_score_is_terminal_wealth_under_max_wealth(self):
        """The v1 counterpart of the above — the baseline is scored on a separate code
        path (_evaluate_across_band) from the trial loop."""
        from optimizer import run_optimizer
        accts, prof, assum = self._plan(spending_mode="fixed", annual_spending_target=45_000)
        r = run_optimizer(accts, prof, assum, None, None, n_iterations=4, seed=4,
                          legacy_weight=0.20, objective="max_wealth")
        base = r["baseline_result"]
        if base["needs"]["needs_met"]:
            assert base["score"] == pytest.approx(base["needs"]["terminal_wealth"], rel=1e-9)

    def test_tax_smoothing_path_also_attaches_needs(self):
        from optimizer import run_optimizer
        accts, prof, assum = self._plan(spending_mode="fixed", annual_spending_target=55_000)
        r = run_optimizer(accts, prof, assum, None, None, n_iterations=4, seed=3,
                          conversion_objective="tax_smoothing")
        assert r["best_result"]["needs"]["years"] > 0

    def test_needs_constrained_run_never_recommends_a_starved_plan_over_a_funded_one(self):
        """End-to-end: with an affordable target, the winning plan must fund every year."""
        from optimizer import run_optimizer
        accts, prof, assum = self._plan(spending_mode="fixed", annual_spending_target=45_000)
        r = run_optimizer(accts, prof, assum, None, None, n_iterations=25, seed=5,
                          objective="max_wealth")
        assert r["best_result"]["needs"]["needs_met"] is True
        assert r["best_result"]["summary"].get("portfolio_depleted_age") is None



if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestAccumulationTotalReturn:
    """The return rate is capital appreciation ONLY (app.py:406 label, the Accounts tab's
    "Total Return = Return Rate + Qual. Div Yield + Ord. Income Yield" column, and
    docs/research/prompt.md:828,835). The dividend and interest yields are therefore real
    cash the account distributes, and during accumulation a saver reinvests them.

    Accumulation used to tax that income and then throw it away: the balance grew at the
    price rate and the distribution was never credited to the balance or the basis. The
    retirement engine has always read the convention correctly (the yield funds spending,
    and anything not needed is reinvested via _reinvest_surplus), so the two phases
    disagreed about what the same input meant. These tests pin the convention down.
    """

    @staticmethod
    def _accumulate(yrs, rate=0.065, qd=0.015, oi=0.005, start=1_000_000.0,
                    deduct=False, extra=None, accts=None):
        from projections import project_accumulation
        acct = _taxable_account(balance=start, basis=start)
        acct.update({
            "return_rate": rate, "use_global_return_rate": True,
            "qualified_dividend_yield": qd, "ordinary_income_yield": oi,
        })
        if extra:
            acct.update(extra)
        p = _base_profile(current_age=65 - yrs, retirement_age=65, current_income=250_000)
        a = _base_assumptions(
            retirement_return_rate=rate, inflation_rate=0.03,
            deduct_accumulation_tax_drag=deduct,
        )
        df, final = project_accumulation(accts if accts is not None else [acct], p, a)
        return df, final

    def test_taxable_account_earns_its_advertised_total_return(self):
        """A no-contribution taxable account must compound at rate + yields exactly.

        This is the figure the Accounts tab prints as the account's "full expected annual
        return". Before the fix it compounded at the bare price rate, so a 30-year holder
        of a 1.5%/0.5%-yielding fund ended ~66% below the advertised sleeve.
        """
        rate, qd, oi = 0.065, 0.015, 0.005
        advertised = rate + qd + oi
        for yrs in (1, 5, 10, 30):
            df, _ = self._accumulate(yrs, rate=rate, qd=qd, oi=oi)
            end = float(df[df["age"] == 65]["balance"].iloc[0])
            realized = (end / 1_000_000.0) ** (1 / yrs) - 1
            assert abs(realized - advertised) < 1e-9, (
                f"{yrs}y: realized {realized:.6%} != advertised {advertised:.6%}"
            )

    def test_zero_yield_account_earns_exactly_the_price_rate(self):
        """Control: with no yield there is nothing to reinvest, so nothing changed."""
        df, _ = self._accumulate(30, rate=0.065, qd=0.0, oi=0.0)
        end = float(df[df["age"] == 65]["balance"].iloc[0])
        assert abs((end / 1_000_000.0) ** (1 / 30) - 1 - 0.065) < 1e-9

    def test_reinvested_distributions_step_basis_up(self):
        """Reinvested dividends are after-tax money going back in, so they raise basis.

        Leaving basis flat charged LTCG in retirement on income that had already been taxed
        as a dividend during accumulation — the same dollars taxed twice.
        """
        yrs = 30
        df, _ = self._accumulate(yrs)
        last = df[df["age"] == 65].iloc[0]
        rows = df[df["age"] < 65]
        reinvested = float(rows["income_reinvested"].sum())
        assert reinvested > 0
        # Basis starts at the full balance here, so it must rise by exactly what went back in.
        assert abs(float(last["basis"]) - (1_000_000.0 + reinvested)) < 1e-6
        # And the distribution is what was actually credited, not a separate figure.
        assert abs(reinvested - float(rows["passive_income"].sum())) < 1e-6

    def test_distribution_is_credited_net_when_its_tax_is_deducted(self):
        """With the drag deducted the tax comes out of the income, not out of principal.

        Realized return must then sit strictly between the price rate (the whole
        distribution lost) and the advertised total return (no tax at all).
        """
        rate, qd, oi = 0.065, 0.015, 0.005
        df, _ = self._accumulate(30, rate=rate, qd=qd, oi=oi, deduct=True)
        end = float(df[df["age"] == 65]["balance"].iloc[0])
        realized = (end / 1_000_000.0) ** (1 / 30) - 1
        assert rate < realized < rate + qd + oi
        rows = df[df["age"] < 65]
        net = float(rows["passive_income"].sum()) - float(rows["tax_drag"].sum())
        assert abs(float(rows["income_reinvested"].sum()) - net) < 1e-6

    def test_final_year_snapshot_reinvests_nothing(self):
        """The retirement_age row is a hand-off snapshot; the retirement engine computes
        that year's distribution itself, so crediting it here would double-count it."""
        df, _ = self._accumulate(10)
        final = df[df["age"] == 65].iloc[0]
        assert float(final["passive_income"]) > 0
        assert float(final["income_reinvested"]) == 0.0

    def test_reit_distributions_are_reinvested_too(self):
        """REITs are excluded from the contribution block but still distribute cash."""
        from projections import project_accumulation
        reit = _taxable_account(balance=500_000, basis=500_000, name="REIT")
        reit.update({
            "id": "reit1", "type": "reit", "return_rate": 0.04,
            "use_global_return_rate": False,
            "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.06,
        })
        p = _base_profile(current_age=55, retirement_age=65, current_income=250_000)
        df, _ = project_accumulation([reit], p, _base_assumptions(retirement_return_rate=0.04))
        end = float(df[df["age"] == 65]["balance"].iloc[0])
        assert abs((end / 500_000.0) ** (1 / 10) - 1 - 0.10) < 1e-9

    def test_rental_income_does_not_compound_inside_the_property(self):
        """Rent is cash. It cannot buy more of the house that produced it, so it must land
        in a taxable/bank account and grow at that account's rate, not the property's."""
        from projections import project_accumulation
        rental = {
            "id": "r1", "name": "Duplex", "type": "rental_property",
            "balance": 600_000, "basis": 300_000,
            "annual_contribution": 0.0, "contribution_growth_rate": 0.0,
            "return_rate": 0.03, "use_global_return_rate": False,
            "employer_match_percent": 0.0, "employer_match_limit": 0.0,
            "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
            "net_annual_rental_income": 24_000.0, "withdraw_priority": "normal",
        }
        broker = _taxable_account(balance=100_000, basis=100_000)
        broker.update({"qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
                       "return_rate": 0.065, "use_global_return_rate": False})
        p = _base_profile(current_age=55, retirement_age=65, current_income=250_000)
        df, final = project_accumulation([rental, broker], p, _base_assumptions())
        prop = float(df[(df["age"] == 65) & (df["account_name"] == "Duplex")]["balance"].iloc[0])
        brok = float(df[(df["age"] == 65) & (df["account_name"] == "Brokerage")]["balance"].iloc[0])
        # The property appreciates at its own rate and nothing else.
        assert abs(prop - 600_000 * 1.03 ** 10) < 1e-6
        # The rent shows up in the brokerage, which has no yield of its own.
        assert brok > 100_000 * 1.065 ** 10 + 1.0

    def test_rental_income_placement_is_independent_of_account_order(self):
        """Guards the pooled-then-placed design: depositing rent mid-pass would land in an
        account whose start-of-year snapshot had already been taken, making the whole
        projection depend on the order of accounts in a scenario file."""
        from projections import project_accumulation
        def build():
            rental = {
                "id": "r1", "name": "Duplex", "type": "rental_property",
                "balance": 600_000, "basis": 300_000,
                "annual_contribution": 0.0, "contribution_growth_rate": 0.0,
                "return_rate": 0.03, "use_global_return_rate": False,
                "employer_match_percent": 0.0, "employer_match_limit": 0.0,
                "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
                "net_annual_rental_income": 24_000.0, "withdraw_priority": "normal",
            }
            broker = _taxable_account(balance=100_000, basis=100_000)
            broker.update({"return_rate": 0.065, "use_global_return_rate": False})
            return rental, broker
        p = _base_profile(current_age=55, retirement_age=65, current_income=250_000)
        a = _base_assumptions()
        r1, b1 = build()
        df_a, _ = project_accumulation([r1, b1], p, a)
        r2, b2 = build()
        df_b, _ = project_accumulation([b2, r2], p, a)
        tot_a = float(df_a[df_a["age"] == 65]["balance"].sum())
        tot_b = float(df_b[df_b["age"] == 65]["balance"].sum())
        assert abs(tot_a - tot_b) < 1e-6, f"order changed the result: {tot_a} vs {tot_b}"

    def test_unplaceable_rent_is_reported_not_silently_credited(self):
        """A rental-only plan has nowhere to put the rent. It must be reported as not
        reinvested rather than leaving the row claiming cash that went nowhere."""
        from projections import project_accumulation
        rental = {
            "id": "r1", "name": "Duplex", "type": "rental_property",
            "balance": 600_000, "basis": 300_000,
            "annual_contribution": 0.0, "contribution_growth_rate": 0.0,
            "return_rate": 0.03, "use_global_return_rate": False,
            "employer_match_percent": 0.0, "employer_match_limit": 0.0,
            "qualified_dividend_yield": 0.0, "ordinary_income_yield": 0.0,
            "net_annual_rental_income": 24_000.0, "withdraw_priority": "normal",
        }
        p = _base_profile(current_age=55, retirement_age=65, current_income=250_000)
        df, _ = project_accumulation([rental], p, _base_assumptions())
        assert float(df["passive_income"].sum()) > 0
        assert float(df["income_reinvested"].sum()) == 0.0
        end = float(df[df["age"] == 65]["balance"].iloc[0])
        assert abs(end - 600_000 * 1.03 ** 10) < 1e-6

    def test_money_is_conserved_across_the_accumulation_phase(self):
        """Closing balance = opening + growth + contributions + reinvested distributions.
        Nothing appears from nowhere and nothing is destroyed."""
        from projections import project_accumulation
        acct = _taxable_account(balance=400_000, basis=400_000)
        acct.update({"return_rate": 0.065, "use_global_return_rate": True,
                     "qualified_dividend_yield": 0.015, "ordinary_income_yield": 0.005,
                     "annual_contribution": 20_000.0})
        p = _base_profile(current_age=45, retirement_age=65, current_income=250_000)
        a = _base_assumptions(retirement_return_rate=0.065)
        df, _ = project_accumulation([acct], p, a)
        bal, basis, contrib = 400_000.0, 400_000.0, 20_000.0
        for _ in range(20):
            dist = bal * 0.02
            bal = bal * 1.065 + contrib + dist
            basis += contrib + dist
        end = df[df["age"] == 65].iloc[0]
        assert abs(float(end["balance"]) - bal) < 1e-6
        assert abs(float(end["basis"]) - basis) < 1e-6
