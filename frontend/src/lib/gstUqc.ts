/**
 * Canonical GSTN / NIC Unit Quantity Code (UQC) Master (47 official codes)
 * Mirrored from backend `app/modules/tax_india/uqc_master.py`.
 * Zero floating-point math is used anywhere in quantity formatting.
 */

export type GstUqcCategory =
  | 'Count / Packaging'
  | 'Weight'
  | 'Length / Area'
  | 'Volume'
  | 'Other / Services';

export interface GstUqcEntry {
  code: string;
  label: string;
  category: GstUqcCategory;
  defaultDecimals: number;
}

export const GST_UQC_CATEGORIES: readonly GstUqcCategory[] = [
  'Count / Packaging',
  'Weight',
  'Length / Area',
  'Volume',
  'Other / Services',
];

export const GST_UQC_CATALOG: readonly GstUqcEntry[] = [
  // Count / Packaging (24)
  { code: 'NOS', label: 'Numbers', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'PCS', label: 'Pieces', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'PAC', label: 'Packs', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'BOX', label: 'Box', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'CTN', label: 'Cartons', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'BAG', label: 'Bags', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'BAL', label: 'Bale', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'BDL', label: 'Bundles', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'BKL', label: 'Buckles', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'BTL', label: 'Bottles', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'BUN', label: 'Bunches', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'CAN', label: 'Cans', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'DRM', label: 'Drums', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'DOZ', label: 'Dozens', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'GRS', label: 'Gross', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'GGK', label: 'Great Gross', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'PRS', label: 'Pairs', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'ROL', label: 'Rolls', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'SET', label: 'Sets', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'TBS', label: 'Tablets', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'THD', label: 'Thousands', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'TUB', label: 'Tubes', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'UNT', label: 'Units', category: 'Count / Packaging', defaultDecimals: 0 },
  { code: 'BOU', label: 'Billions of Units', category: 'Count / Packaging', defaultDecimals: 0 },
  // Weight (7)
  { code: 'KGS', label: 'Kilograms', category: 'Weight', defaultDecimals: 3 },
  { code: 'GMS', label: 'Grams', category: 'Weight', defaultDecimals: 2 },
  { code: 'TGM', label: 'Ten Grams', category: 'Weight', defaultDecimals: 2 },
  { code: 'QTL', label: 'Quintal', category: 'Weight', defaultDecimals: 3 },
  { code: 'TON', label: 'Tonnes', category: 'Weight', defaultDecimals: 3 },
  { code: 'MTS', label: 'Metric Ton', category: 'Weight', defaultDecimals: 3 },
  { code: 'CRT', label: 'Carat', category: 'Weight', defaultDecimals: 2 },
  // Length / Area (8)
  { code: 'MTR', label: 'Meters', category: 'Length / Area', defaultDecimals: 2 },
  { code: 'CMS', label: 'Centimeters', category: 'Length / Area', defaultDecimals: 2 },
  { code: 'KME', label: 'Kilometre', category: 'Length / Area', defaultDecimals: 3 },
  { code: 'YDS', label: 'Yards', category: 'Length / Area', defaultDecimals: 2 },
  { code: 'GYD', label: 'Gross Yards', category: 'Length / Area', defaultDecimals: 2 },
  { code: 'SQF', label: 'Square Feet', category: 'Length / Area', defaultDecimals: 2 },
  { code: 'SQM', label: 'Square Meters', category: 'Length / Area', defaultDecimals: 2 },
  { code: 'SQY', label: 'Square Yards', category: 'Length / Area', defaultDecimals: 2 },
  // Volume (6)
  { code: 'LTR', label: 'Litres', category: 'Volume', defaultDecimals: 3 },
  { code: 'MLT', label: 'Millilitre', category: 'Volume', defaultDecimals: 2 },
  { code: 'KLR', label: 'Kilolitre', category: 'Volume', defaultDecimals: 3 },
  { code: 'CBM', label: 'Cubic Meters', category: 'Volume', defaultDecimals: 3 },
  { code: 'CCM', label: 'Cubic Centimeters', category: 'Volume', defaultDecimals: 2 },
  { code: 'UGS', label: 'US Gallons', category: 'Volume', defaultDecimals: 3 },
  // Other / Services (2)
  { code: 'OTH', label: 'Others', category: 'Other / Services', defaultDecimals: 2 },
  { code: 'NA', label: 'Not Applicable - Services/SAC', category: 'Other / Services', defaultDecimals: 0 },
];

export const GST_UQC_BY_CODE: Record<string, GstUqcEntry> = Object.fromEntries(
  GST_UQC_CATALOG.map((entry) => [entry.code, entry]),
);

function formatIndianInteger(digits: string): string {
  if (digits.length <= 3) return digits;
  const lastThree = digits.slice(-3);
  const rest = digits.slice(0, -3);
  return `${rest.replace(/\B(?=(\d{2})+(?!\d))/g, ',')},${lastThree}`;
}

/**
 * Formats a decimal quantity string with exact precision (preserving significant
 * non-zero decimals, padded to at least `decimals`) without binary floats.
 */
export function formatDecimalQty(
  qty: string | number | null | undefined,
  decimals?: number,
): string {
  const raw = String(qty ?? '0').trim();
  const match = raw.match(/^([+-])?(\d+)(?:\.(\d+))?$/);
  if (!match) return raw || '0';

  const sign = match[1] === '-' ? '-' : '';
  const intPart = match[2].replace(/^0+(?=\d)/, '') || '0';
  const rawFrac = match[3] ?? '';
  const targetDp = Math.max(0, Math.min(4, decimals ?? 0));
  const sigFrac = rawFrac.replace(/0+$/, '');
  const finalFrac =
    sigFrac.length > targetDp ? sigFrac : sigFrac.padEnd(targetDp, '0');

  const formattedInt = formatIndianInteger(intPart);
  return finalFrac ? `${sign}${formattedInt}.${finalFrac}` : `${sign}${formattedInt}`;
}

export function formatQtyWithUnit(
  qty: string | number | null | undefined,
  symbolOrUqc?: string | null,
  decimals?: number,
): string {
  const upper = symbolOrUqc?.trim().toUpperCase() ?? '';
  const inferredDecimals =
    decimals ?? (upper ? GST_UQC_BY_CODE[upper]?.defaultDecimals : undefined) ?? 2;
  const numStr = formatDecimalQty(qty, inferredDecimals);
  const unitLabel = symbolOrUqc?.trim();
  return unitLabel ? `${numStr} ${unitLabel}` : numStr;
}
