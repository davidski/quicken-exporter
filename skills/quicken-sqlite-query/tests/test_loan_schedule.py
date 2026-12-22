"""Tests for the loan amortization helper."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "loan_schedule.py"
SPEC = importlib.util.spec_from_file_location("loan_schedule", SCRIPT)
assert SPEC and SPEC.loader
loan_schedule = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(loan_schedule)


class LoanScheduleTests(unittest.TestCase):
    """Check amortization math against known results."""

    def test_textbook_mortgage(self):
        """200,000 at 6% monthly over 30 years: payment 1,199.11 (rounded up), 360 payments."""
        rate = loan_schedule.period_rate(6.0, "monthly", 12)
        rows = list(loan_schedule.amortize(20_000_000, rate, 119_911))
        self.assertEqual(rows[0][1], 100_000)  # first month's interest
        self.assertEqual(len(rows), 360)
        self.assertEqual(rows[-1][3], 0)
        interest = sum(r[1] for r in rows)
        self.assertAlmostEqual(interest / 100, 231_676, delta=20)

    def test_extra_principal_shortens(self):
        """Extra principal pays the loan off sooner."""
        rate = loan_schedule.period_rate(6.0, "monthly", 12)
        base = list(loan_schedule.amortize(20_000_000, rate, 119_911))
        extra = list(loan_schedule.amortize(20_000_000, rate, 119_911, 20_000))
        self.assertLess(len(extra), len(base))

    def test_semi_annual_compounding_is_lower_than_monthly(self):
        """Semi-annual compounding gives a lower period rate."""
        self.assertLess(
            loan_schedule.period_rate(6.0, "semi-annually", 12),
            loan_schedule.period_rate(6.0, "monthly", 12),
        )

    def test_payment_below_interest_raises(self):
        """A payment below the interest never pays off."""
        with self.assertRaises(ValueError):
            list(loan_schedule.amortize(20_000_000, 0.005, 50_000))


if __name__ == "__main__":
    unittest.main()
