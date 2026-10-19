"""Numerical and design regression for finance Decimal Skill: stdlib only."""
import ast
import re
import unittest
from decimal import Decimal, ROUND_HALF_UP, ROUND_HALF_EVEN
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "SKILL.md"


class FinanceDecimalContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = SKILL.read_text(encoding="utf-8")
        match = re.search(r"```python\n(.*?)\n```", cls.doc, re.DOTALL)
        assert match, "Missing executable code sample"
        cls.sample = match.group(1)

    def test_registered_and_tool_boundary(self):
        for item in ("name: finance-decimal-compute", "execute_code",
                     "tool_search", "ROUND_HALF_UP", "ROUND_HALF_EVEN",
                     "Decimal", "quantize", "currency_scale"):
            self.assertIn(item, self.doc)
        self.assertNotIn("pip install", self.doc)

    def test_code_contains_no_float_constants(self):
        tree = ast.parse(self.sample)
        self.assertFalse(any(isinstance(n, ast.Constant) and isinstance(n.value, float)
                             for n in ast.walk(tree)))
        self.assertNotIn("Decimal(0.13)", self.sample)

    def test_code_sample_outputs_expected_amounts(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            exec(compile(self.sample, str(SKILL), "exec"), {})
        output = buf.getvalue()
        for item in ("'500.00'", "'65.00'", "'565.00'", "invoice_total"):
            self.assertIn(item, output)

    def test_decimal_precision_and_policy(self):
        self.assertEqual(Decimal("0.1") + Decimal("0.2"), Decimal("0.3"))
        unit = Decimal("0.01")
        self.assertEqual(Decimal("1.005").quantize(unit, rounding=ROUND_HALF_UP), Decimal("1.01"))
        self.assertEqual(Decimal("1.005").quantize(unit, rounding=ROUND_HALF_EVEN), Decimal("1.00"))
        self.assertEqual(Decimal("-1.005").quantize(unit, rounding=ROUND_HALF_UP), Decimal("-1.01"))
        self.assertEqual(Decimal("2.675").quantize(unit, rounding=ROUND_HALF_UP), Decimal("2.68"))


if __name__ == "__main__":
    unittest.main()
