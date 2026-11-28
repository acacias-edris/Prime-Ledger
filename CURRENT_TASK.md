

## Top 5 Measurable Adjustments

**1. Split-pane ratio is starving the ledger list — rebalance to 58/42 with a narration floor**
Desktop currently splits roughly 50/50, which forces `NARRATION & REF` (the column users actually scan) to truncate ("IMPS-P2A/630911223344/KALYAN...", "UPI/CR/628812345678/WESTERN ..."). Per the spec's 12-column analytical split at `1280–1440px`:
- Set left pane to `minmax(640px, 58%)`, right voucher drawer to a fixed `440px` (within the drawer's own `560–720px` range only when it's modal, not inline-split).
- Inside the table, give `Narration & Ref` `flex: 1 1 320px` and cap `Status/Match` to a fixed `96px` — it only needs to fit a one-word pill.

**2. Collapse the double-badge pattern — one chip per row, not two**
Each row currently stacks a transaction-type pill (`IMPS`/`UPI`/`CHEQUE`) *and* a status pill (`Suggested`/`New`) as two separately-bordered boxes, plus the header area already carries `6 Pending` + `Matched ₹0.00` badges. That's 4+ pill shapes competing on screen at once — the opposite of the spec's "restrained ink-and-emerald semantic cues" directive.
- Demote the transaction-type tag to plain `11px` uppercase `--text-muted` label (no border, no fill) sitting inline before the reference number.
- Keep only the status pill as a true `--radius-sm` chip (`var(--status-warning-bg)` for Suggested, `--bg-muted` for New), padding `2px 8px`, so each row carries exactly one bordered pill.

**3. Currency columns aren't honoring the mono/tabular-nums contract — fix numeric scannability**
Section 2/7 mandates every monetary figure in `JetBrains Mono` with `tabular-nums`, strictly right-aligned. In the screenshots, `Withdrawal`/`Deposit` figures (`1,18,100.00`, `1,25,000.50`) read in the same proportional face as body text — decimals don't align vertically across rows, which is exactly the scannability failure the token exists to prevent.
- Apply `font-family: var(--font-mono); font-variant-numeric: tabular-nums; font-weight: 500;` to all withdrawal/deposit/offset-amount cells.
- Widen each numeric column to a fixed `112px` with `16px` right padding so the decimal point lands on a consistent vertical guide across all 6 rows.

**4. Header row is noisy — sort affordance on every column at once**
All five column headers (`DATE`, `NARRATION & REF`, `WITHDRAWAL`, `DEPOSIT`, `STATUS/MATCH`) show both sort arrows simultaneously at `11px`, which reads as visual static rather than the single "eyebrow" treatment the spec intends for table headers.
- Show the sort indicator only on hover or the currently-active sort column; inactive columns get the label only.
- Standardize row height to the spec's `44px` comfortable row (current rows read closer to `60–64px` from the stacked chip+text layout) — use `12px` vertical padding and a `4px` gap between the narration line and its reference chip to tighten without cramping.

**5. Mobile segmented filter tabs overflow with no scroll affordance**
On the `390px` mobile capture, the `Unreconciled / Partial / Reconciled / Ignored` tab row is clipped mid-label ("Ign...") at the viewport edge with zero visual cue that it scrolls — this is the mobile-usability friction the guardrails explicitly warn against (no page/control should dead-end at the edge without an affordance).
- Wrap the tab row in `overflow-x-auto` with `scroll-snap-type: x mandatory` and add a `24px` trailing fade gradient (`linear-gradient(to right, transparent, var(--bg-surface))`) so users see it's scrollable.
- Bump each tab's touch target to the spec's mandatory `44px` height (current chips measure closer to `36px`) with `16px` horizontal padding per chip.

---

These five map directly to clauses already in `DESIGN_SYSTEM.md` §§2–7, so Gemini 4 Hydrogen can implement them as token-compliance fixes rather than new design decisions — nothing here invents a new color, radius, or spacing value outside the existing scale.
