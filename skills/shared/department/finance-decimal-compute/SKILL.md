---
name: finance-decimal-compute
description: Perform Finance amounts, taxes, totals, rates and reconciliations using Python standard-library decimal.Decimal through the already-authorized isolated execute_code tool; never trust model mental arithmetic for finance.
version: 1.0.0
author: Enterprise AI Office
metadata:
  hermes:
    tags: [finance, decimal, office-compute]
---

# Finance numerical computation — built-in Decimal

This Skill is **procedure, never new execution authority**. For authorized Finance
arithmetic, use the existing native `execute_code` tool (toolset
`code_execution`) in its isolated disposable offline Docker backend.
**Never use host Terminal or MCP `tool_search` to look for the native tool**.
MCP tool_search only discovers MCP tools, not `execute_code`.

## Mandatory workflow

1. Separate input facts from assumptions. Check tax rate, tax inclusive/exclusive
   basis, per-line vs invoice-total rounding, currency minor units, and the
   applicable rounding rule. Do not invent missing finance policy or FX rates.
2. Call `execute_code` **directly** and use Python's mature standard-library
   `decimal.Decimal`. Parse money/rates using `Decimal("123.45")` or
   `Decimal(str_value)` when str_value is an original string. **Never**
   construct monetary values using floats (`Decimal(0.1)`, `float()`),
   or do intermediate monetary arithmetic in binary float.
3. Use `quantize` with an explicit currency scale, rounding mode and
   rounding stage. `ROUND_HALF_UP` for two-decimal money is illustrative,
   not a universal legal/accounting rule. Use the actual approved policy
   (possibly `ROUND_HALF_EVEN` or other currency precision).
4. **Require successful tool output before reporting verified numbers.**
   If the native tool is missing or fails, explain the blocker; do not
   silently replace it with guessed mental arithmetic.
5. Report all units, rates, assumptions, rounding basis and intermediate
   reconciliations. Do not mutate business documents, post ledger entries,
   call Terminal, query the host filesystem or persist sensitive figures.

## Example: synthetic amounts, specified 13% tax on total

Run this code in **native** `execute_code`; change decimal string inputs and
rounding policy to the authorized actual values.

```python
from decimal import Decimal, ROUND_HALF_UP, localcontext

with localcontext() as ctx:
    ctx.prec = 34
    amounts = [Decimal(s) for s in ("128.40", "276.60", "95.00")]
    rate = Decimal("0.13")
    unit = Decimal("0.01")
    net = sum(amounts, Decimal("0"))
    tax = (net * rate).quantize(unit, rounding=ROUND_HALF_UP)
    gross = net + tax
    print({"net": str(net.quantize(unit)), "tax": str(tax),
           "gross": str(gross.quantize(unit)),
           "tax_rate": str(rate), "rounding": "ROUND_HALF_UP",
           "rounding_stage": "invoice_total", "currency_scale": str(unit)})
```

Expected **tool-confirmed** values are 500.00 / 65.00 / 565.00.

## Precision and accounting cautions

- `Decimal("0.1") + Decimal("0.2") == Decimal("0.3")`; binary float
  `0.1 + 0.2` is inappropriate for finance.
- Under `ROUND_HALF_UP`, `Decimal("1.005")` at `0.01` becomes `1.01`;
  under `ROUND_HALF_EVEN` it becomes `1.00`. Select the policy explicitly.
- Preserve signed corrections and credits. Per-line tax quantization and
  invoice-total tax quantization can differ, even when both use Decimal.
- Decimal ensures arithmetic precision, **not** the truth of source figures,
  accounting judgments, exchange rates, or legal compliance.
