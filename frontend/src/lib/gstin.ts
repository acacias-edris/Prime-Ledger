export const INDIA_GST_STATE_CODES: Record<string, string> = {
  '01': 'Jammu & Kashmir',
  '02': 'Himachal Pradesh',
  '03': 'Punjab',
  '04': 'Chandigarh',
  '05': 'Uttarakhand',
  '06': 'Haryana',
  '07': 'Delhi',
  '08': 'Rajasthan',
  '09': 'Uttar Pradesh',
  '10': 'Bihar',
  '11': 'Sikkim',
  '12': 'Arunachal Pradesh',
  '13': 'Nagaland',
  '14': 'Manipur',
  '15': 'Mizoram',
  '16': 'Tripura',
  '17': 'Meghalaya',
  '18': 'Assam',
  '19': 'West Bengal',
  '20': 'Jharkhand',
  '21': 'Odisha',
  '22': 'Chhattisgarh',
  '23': 'Madhya Pradesh',
  '24': 'Gujarat',
  '26': 'Dadra & Nagar Haveli and Daman & Diu',
  '27': 'Maharashtra',
  '29': 'Karnataka',
  '30': 'Goa',
  '31': 'Lakshadweep',
  '32': 'Kerala',
  '33': 'Tamil Nadu',
  '34': 'Puducherry',
  '35': 'Andaman & Nicobar Islands',
  '36': 'Telangana',
  '37': 'Andhra Pradesh',
  '38': 'Ladakh',
  '97': 'Other Territory',
  '99': 'Centre Jurisdiction',
}

export const PAN_REGEX = /^[A-Z]{5}[0-9]{4}[A-Z]$/
const GSTIN_STRUCTURE_REGEX = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/
const MOD36_ALPHABET = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'

const PAN_ENTITY_TYPES: Record<string, string> = {
  P: 'Individual/Proprietor',
  C: 'Company',
  F: 'Firm/LLP',
  H: 'HUF',
  T: 'Trust',
  A: 'AOP',
  B: 'BOI',
  G: 'Govt',
  L: 'Local Authority',
}

export interface GstinParseResult {
  isValid: boolean
  error?: string
  stateCode: string | null
  stateName: string | null
  pan: string | null
  entityType: string | null
}

/**
 * Computes the 15th GSTN Luhn Mod-36 check character from the first 14 GSTIN characters.
 */
export function computeGstinCheckChar(prefix14: string): string | null {
  const normalized = prefix14.trim().toUpperCase()
  if (normalized.length !== 14) return null

  let total = 0
  for (let idx = 0; idx < 14; idx += 1) {
    const val = MOD36_ALPHABET.indexOf(normalized[idx])
    if (val < 0) return null
    const factor = idx % 2 === 0 ? 1 : 2
    const product = val * factor
    const quotient = Math.floor(product / 36)
    const remainder = product % 36
    total += quotient + remainder
  }

  const check = (36 - (total % 36)) % 36
  return MOD36_ALPHABET[check]
}

/**
 * Validates and parses a 15-character Indian GSTIN using structural regex,
 * active GST state/UT codes, and GSTN Luhn Mod-36 checksum verification.
 */
export function validateAndParseGstin(raw: string): GstinParseResult {
  const normalized = raw.trim().toUpperCase()
  if (normalized.length !== 15) {
    return {
      isValid: false,
      error: 'GSTIN must be exactly 15 characters.',
      stateCode: null,
      stateName: null,
      pan: null,
      entityType: null,
    }
  }

  if (!GSTIN_STRUCTURE_REGEX.test(normalized)) {
    return {
      isValid: false,
      error: 'Invalid GSTIN format (expected 2-digit state + 10-char PAN + entity + Z + check digit).',
      stateCode: null,
      stateName: null,
      pan: null,
      entityType: null,
    }
  }

  const stateCode = normalized.slice(0, 2)
  const stateName = Object.prototype.hasOwnProperty.call(INDIA_GST_STATE_CODES, stateCode)
    ? INDIA_GST_STATE_CODES[stateCode]
    : null
  const pan = normalized.slice(2, 12)
  const entityType = PAN_ENTITY_TYPES[pan[3]] ?? null

  if (!stateName) {
    return {
      isValid: false,
      error: `Invalid GST state code "${stateCode}".`,
      stateCode,
      stateName: null,
      pan,
      entityType,
    }
  }

  const expectedCheck = computeGstinCheckChar(normalized.slice(0, 14))
  if (!expectedCheck || normalized[14] !== expectedCheck) {
    return {
      isValid: false,
      error: expectedCheck
        ? `Invalid GSTIN checksum (expected check character "${expectedCheck}").`
        : 'Invalid GSTIN checksum.',
      stateCode,
      stateName,
      pan,
      entityType,
    }
  }

  return {
    isValid: true,
    stateCode,
    stateName,
    pan,
    entityType,
  }
}
