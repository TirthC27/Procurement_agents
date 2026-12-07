# Financial calculation specification

The authoritative implementation is `backend/financial.py`. Every other module calls it; the frontend formats its results and does not recompute them.

## Units and representation

| Quantity | Stored as | Notes |
|---|---|---|
| Money | integer paise (`*_paise`) | 1 rupee = 100 paise. Converted from rupees exactly once (`rupees_to_paise`). |
| Arithmetic | `decimal.Decimal` | Built from `str(value)`, so `0.1` stays `0.1`. NaN, infinity, `None` and `bool` are rejected (`to_decimal`). |
| Tender estimate (`tenders.amount`) | rupees | An estimated value, not a mandatory ceiling. Its tax basis is not recorded. |
| Quantities | catalogue units (`m`, `pc`, `kg`) | Converted once from the quoted unit with an exact factor. |
| Percentages | float, rounded for display | Computed from integers or Decimals; the denominator is always stated below. |

Rounding is `ROUND_HALF_UP` everywhere (`round_paise`, `round_half_up`, `percentage`). Python's built-in `round()` (half to even) is no longer used for any procurement value.

## Quotation line (`line_amounts`)

Inputs: quantity and unit price in the quoted unit, GST rate in percent, GST basis (`True` inclusive / `False` exclusive, never unknown), conversion factor quoted unit → catalogue unit.

- GST-exclusive: `net = round(q × p × 100)`, `gross = round(q × p × 100 × (1 + r/100))`.
- GST-inclusive: `gross = round(q × p × 100)`, `net = round(gross_exact ÷ (1 + r/100))`.
- `gst = gross − net`, so `net + gst = gross` holds exactly.
- `net_unit_paise = round(net unit price ÷ factor)` (per catalogue unit, for display and history comparison only).
- Rejected: quantity ≤ 0, negative price, rate outside 0–100, unknown GST basis, factor ≤ 0.

Quote totals are the sums of rounded line totals (`quote_totals`). A line with unknown GST basis, rate, quantity or price produces no total; the quote needs clarification.

Zero unit price: flagged `zero_price` (clarify). Fractional piece quantities: flagged `fractional_quantity` (clarify).

### Printed totals

`printed_total_check` compares the supplier's printed total (rupees → paise) with the computed gross. Both values and the difference are kept in the `quote_arithmetic` flag evidence; the extracted `total_inr` is never overwritten. Tolerance: policy `arithmetic_tolerance_paise` (100 paise).

### Freight, charges and discounts

`financial.apply_charges` applies explicitly stated charges and discounts after the line totals. The rules and clarification cases are in `backend/tests/test_mathematics.py` §3. No tax treatment is assumed.

### Mandatory budget ceilings

`ceiling_mentions`, `resolve_ceiling`, `ceiling_compliance` and `budget_gate` implement the rules in `backend/tests/test_mathematics.py` §1. Live negotiation positions come from `negotiation_position` (§2).

## Units (`demo_workflow.unit_factor`)

| Quoted | Catalogue | Factor |
|---|---|---|
| m, metre(s), meter(s), mtr(s), मीटर | m | 1 |
| km | m | 1000 |
| cm | m | 0.01 |
| mm | m | 0.001 |
| g | kg | 0.001 |
| t, tonne(s), ton(s) | kg | 1000 |
| pc, pcs, nos, unit(s), each, नग | pc | 1 |

Unknown units, boxes, packs, rolls and coils return `None` (pack size unknown) and the line is held (`unit_mismatch`). `MT` is refused because it can mean metric tonne or metre.

A number immediately followed by a dimension or rating (`4 sq mm`, `20 mm`, `18 W`, `32 A`, `वर्ग`, `मिली`) is never grounded as an ordered quantity (`quantity_numbers`, `voice_intelligence.grounded_quantity`).

## Days

Delivery and payment days ground only when the source states calendar days (`N days`, `N calendar days`, `N दिन`, `N din`, or `net N` for payment). Weeks, months, years, working days and business days are not converted; the field stays missing and the supplier is asked to clarify. Rows that mention validity (`validity`, `valid`, `वैधता`) never ground a delivery or payment period, so a 90-day bid validity cannot become a 90-day delivery.

Tender duration limits in `tender_evidence.tender_evaluation` convert weeks × 7 and months × 31 (upper bound); a month-based limit is reported as "unknown" unless the offer exceeds 31 × months, so no exact date is invented.

Frontend `daysUntil` counts calendar dates in the viewer's time zone (`0` = today) instead of rounding up elapsed 24-hour periods.

## Budget

`budget_limits(budget, quantity, gst, budget_includes_gst)`:

- max gross unit = gross budget ÷ quantity; max net unit = net budget ÷ quantity (exact Decimal).
- two-decimal limits are rounded down, then stepped down by ₹0.01 until the computed line total fits, so rounding cannot admit an over-budget quotation.
- Example: ₹15,000 incl. 18% for 100 m → ₹150 gross, ₹127.1186440678 net, ₹127.11 conservative (gross ₹14,998.98; ₹127.12 would give ₹15,000.16).

`budget_check(estimate, net, gross)` compares a quotation with the tender's estimated value: `within` (gross ≤ estimate), `depends_on_tax_basis` (net ≤ estimate < gross), `exceeds` (net > estimate). It always reports `estimate_is_ceiling: false`. An absent or zero estimate gives no comparison. Served by `GET /submissions/<id>` as `budget_check`.

## Negotiation

### Price basis (`financial.price_basis`)

Each spoken offer gets `price_basis`:

- `unit`: explicit per-unit wording (`per metre`, `/m`, `प्रति`, `each`) or a rate word alone (`rate`, `दर`, `रेट`).
- `total`: explicit total wording (`total`, `कुल`, `overall`, `lump sum`) or `for 100 metres` alone.
- `unknown`: conflicting or no wording.

`per_unit_price`: a `unit` amount is used as the unit price; a `total` amount becomes total ÷ grounded quantity only when exact to the paisa; an `unknown` amount is never used. A binding amount without a usable unit price raises the `price_basis` clarification flag, so no revision, saving or award can be built on it.

### Counteroffer checks (`counteroffer_warnings`)

Buyer proposals never become commitments. A buyer unit proposal ≥ the supplier's latest unit price is reported (`buyer_proposal_not_lower`); one ≥ half the order total at the supplier's rate is reported as a likely total/unit confusion (`buyer_total_as_unit`); a buyer amount without basis is reported (`buyer_amount_basis`). The live Vapi buyer prompt now requires every amount to carry its basis, forbids the buyer from converting totals and requires proposals to be per unit and below the supplier's latest unit rate.

### Savings (`negotiation_savings`)

Opening and revised offers each need net and gross paise on a confirmed tax basis and the same quantity in catalogue units.

- `savings_net = opening_net − revised_net`
- `savings_gross = opening_gross − revised_gross` (difference of rounded totals, so the invariant holds exactly)
- `reduction_pct = savings_net ÷ opening_net × 100`, 1 dp, half up
- `direction`: `reduction`, `increase` (negative savings) or `unchanged`

No savings are computed (status `not_comparable`, with a reason) when the opening price is missing, the revised offer is tentative or conditional, quantities differ, the tax basis is unknown or the opening amount is zero. With a linked submission the opening amounts are the evaluated line amounts of that submission; with no submission they come from the spoken opening offer.

Fixture (test only): 100 m, ₹125 → ₹108 excl. 18% GST → net ₹12,500 → ₹10,800, GST ₹2,250 → ₹1,944, gross ₹14,750 → ₹12,744, savings ₹1,700 pre-tax, ₹2,006 incl. GST, 13.6%.

## Award and ERP

One amount flows end to end: evaluated quotation `gross_paise` → recommendation `total_paise` → pricing `total_paise` → award `amount_paise` → receipt `total_paise` → ERP order `total_paise`. `award_checks` refuses an award when the evaluated total differs from the approval amount, or when finalized pricing belongs to another evaluation or another total. ERP reads the receipt amount and never recalculates it.

## Generated explanations

Policy explanations are discarded when they contain a figure absent from the decision evidence (existing check) or when an amount that the evidence gives as a total is followed by per-unit wording (`misstates_totals`). The decision itself never changes; a discarded explanation is replaced by no explanation.
