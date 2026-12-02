import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import { Check, ChevronDown, Plus, X } from 'lucide-react'
import { cn } from '../../lib/cn'
import { toScaledInt } from '../../lib/decimal'
import { formatCurrency } from '../../lib/format'
import type { LedgerDTO } from '../../lib/api'
import { Kbd } from './Kbd'

export interface LedgerComboboxProps {
  ledgers: LedgerDTO[]
  value: number | string | null
  valueField?: 'id' | 'code'
  onChange: (value: number | string | null, ledger: LedgerDTO | null) => void
  placeholder?: string
  id?: string
  ariaLabel?: string
  disabled?: boolean
  error?: string
  compact?: boolean
  className?: string
  allowClear?: boolean
  onCreateNew?: (initialName: string) => void
  createNewLabel?: string
}

interface PopupCoords {
  left: number
  width: number
  top?: number
  bottom?: number
  maxListHeight: number
  flipped: boolean
}

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function renderHighlightedText(text: string, query: string): ReactNode {
  const trimmed = query.trim()
  if (!trimmed) return text
  const regex = new RegExp(`(${escapeRegExp(trimmed)})`, 'gi')
  const parts = text.split(regex)
  if (parts.length <= 1) return text

  return parts.map((part, idx) =>
    part.toLowerCase() === trimmed.toLowerCase() ? (
      <mark
        key={`${idx}-${part}`}
        className="rounded-[2px] bg-accent/15 px-[1px] font-semibold text-accent"
      >
        {part}
      </mark>
    ) : (
      part
    ),
  )
}

function getRelevanceTier(ledger: LedgerDTO, q: string): number | null {
  const nameLower = ledger.name.toLowerCase()
  const codeLower = ledger.code.toLowerCase()
  const groupLower = ledger.group_name.toLowerCase()
  const gstinLower = (ledger.party_gstin ?? '').toLowerCase()

  if (nameLower.startsWith(q)) return 1

  const words = nameLower.split(/[\s\-_/&.,()]+/).filter(Boolean)
  if (words.some((w) => w.startsWith(q))) return 2

  if (nameLower.includes(q)) return 3
  if (codeLower.startsWith(q)) return 4
  if (codeLower.includes(q)) return 5
  if (groupLower.includes(q) || gstinLower.includes(q)) return 6
  return null
}

function computePopupCoords(anchorEl: HTMLElement | null): PopupCoords {
  if (!anchorEl) {
    return { left: 8, width: 320, top: 64, maxListHeight: 260, flipped: false }
  }
  const rect = anchorEl.getBoundingClientRect()
  const viewportW = window.innerWidth
  const viewportH = window.innerHeight
  const margin = 8
  const footerReserve = 46

  const width = Math.min(Math.max(rect.width, 320), viewportW - margin * 2)
  const left = Math.max(margin, Math.min(rect.left, viewportW - width - margin))

  const spaceBelow = viewportH - rect.bottom - margin
  const spaceAbove = rect.top - margin
  const flipped = spaceBelow < 260 && spaceAbove > spaceBelow
  const available = flipped ? spaceAbove : spaceBelow
  const maxListHeight = Math.max(120, Math.min(280, available - footerReserve))

  if (flipped) {
    return {
      left,
      width,
      bottom: viewportH - rect.top + 4,
      maxListHeight,
      flipped: true,
    }
  }
  return {
    left,
    width,
    top: rect.bottom + 4,
    maxListHeight,
    flipped: false,
  }
}

export function LedgerCombobox({
  ledgers,
  value,
  valueField = 'id',
  onChange,
  placeholder = 'Search ledger by name, code, group, or GSTIN...',
  id,
  ariaLabel,
  disabled = false,
  error,
  compact = false,
  className,
  allowClear = false,
  onCreateNew,
  createNewLabel,
}: LedgerComboboxProps) {
  const autoId = useId()
  const inputId = id ?? `ledger-combobox-${autoId}`
  const listboxId = `${inputId}-listbox`

  const containerRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const listboxRef = useRef<HTMLDivElement>(null)
  const navModeRef = useRef<'keyboard' | 'pointer'>('keyboard')

  const [isOpen, setIsOpen] = useState(false)
  const [hasTyped, setHasTyped] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const [coords, setCoords] = useState<PopupCoords>(() => ({
    left: 8,
    width: 320,
    top: 64,
    maxListHeight: 260,
    flipped: false,
  }))

  const selectedLedger = useMemo(() => {
    if (value === null || value === undefined || value === '') return null
    if (valueField === 'code') {
      const target = String(value).trim().toUpperCase()
      return ledgers.find((l) => l.code.trim().toUpperCase() === target) ?? null
    }
    const num = typeof value === 'number' ? value : Number(value)
    if (!Number.isFinite(num) || num <= 0) return null
    return ledgers.find((l) => l.id === num) ?? null
  }, [ledgers, value, valueField])

  const selectedLabel = selectedLedger
    ? `${selectedLedger.code} · ${selectedLedger.name}`
    : ''

  const activeSearch = isOpen && hasTyped ? query : ''

  const rankedLedgers = useMemo(() => {
    const q = activeSearch.trim().toLowerCase()
    if (!q) return ledgers

    const scored: Array<{ ledger: LedgerDTO; tier: number; index: number }> = []
    ledgers.forEach((ledger, index) => {
      const tier = getRelevanceTier(ledger, q)
      if (tier !== null) {
        scored.push({ ledger, tier, index })
      }
    })
    scored.sort((a, b) => a.tier - b.tier || a.index - b.index)
    return scored.map((entry) => entry.ledger)
  }, [ledgers, activeSearch])

  const totalOptionsCount = rankedLedgers.length + (onCreateNew ? 1 : 0)
  const clampedActiveIndex =
    totalOptionsCount === 0
      ? -1
      : Math.max(0, Math.min(activeIndex, totalOptionsCount - 1))

  const activeOptionId =
    isOpen && clampedActiveIndex >= 0
      ? `${listboxId}-opt-${clampedActiveIndex}`
      : undefined

  const closePopup = useCallback(() => {
    setIsOpen(false)
    setHasTyped(false)
    setQuery('')
  }, [])

  const openPopup = useCallback(
    (selectText: boolean) => {
      if (disabled) return
      setCoords(computePopupCoords(containerRef.current))
      setIsOpen(true)
      setHasTyped(false)
      setQuery('')

      const selIdx = selectedLedger
        ? ledgers.findIndex((l) => l.id === selectedLedger.id)
        : -1
      setActiveIndex(selIdx >= 0 ? selIdx : 0)

      if (selectText) {
        window.requestAnimationFrame(() => {
          inputRef.current?.select()
        })
      }
    },
    [disabled, ledgers, selectedLedger],
  )

  // Keep fixed portal aligned on window/container scroll or resize while open
  useEffect(() => {
    if (!isOpen) return
    const updatePosition = () => {
      setCoords(computePopupCoords(containerRef.current))
    }
    window.addEventListener('scroll', updatePosition, { capture: true, passive: true })
    window.addEventListener('resize', updatePosition, { passive: true })
    return () => {
      window.removeEventListener('scroll', updatePosition, { capture: true })
      window.removeEventListener('resize', updatePosition)
    }
  }, [isOpen])

  // Keep active keyboard option scrolled into view
  useEffect(() => {
    if (!isOpen || navModeRef.current !== 'keyboard' || clampedActiveIndex < 0) return
    const optEl = document.getElementById(`${listboxId}-opt-${clampedActiveIndex}`)
    optEl?.scrollIntoView({ block: 'nearest' })
  }, [isOpen, clampedActiveIndex, listboxId])

  const handleSelectLedger = useCallback(
    (ledger: LedgerDTO) => {
      const nextValue = valueField === 'code' ? ledger.code : ledger.id
      onChange(nextValue, ledger)
      closePopup()
    },
    [valueField, onChange, closePopup],
  )

  const handleTriggerCreate = useCallback(() => {
    if (!onCreateNew) return
    const typed = activeSearch.trim()
    closePopup()
    onCreateNew(typed)
  }, [onCreateNew, activeSearch, closePopup])

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (disabled) return

    if (event.key === 'ArrowDown') {
      event.preventDefault()
      navModeRef.current = 'keyboard'
      if (!isOpen) {
        openPopup(false)
        return
      }
      if (totalOptionsCount > 0) {
        setActiveIndex((prev) => (prev + 1) % totalOptionsCount)
      }
      return
    }

    if (event.key === 'ArrowUp') {
      event.preventDefault()
      navModeRef.current = 'keyboard'
      if (!isOpen) {
        openPopup(false)
        return
      }
      if (totalOptionsCount > 0) {
        setActiveIndex((prev) => (prev - 1 + totalOptionsCount) % totalOptionsCount)
      }
      return
    }

    if (event.key === 'Enter') {
      if (isOpen) {
        event.preventDefault()
        if (clampedActiveIndex >= 0 && clampedActiveIndex < rankedLedgers.length) {
          handleSelectLedger(rankedLedgers[clampedActiveIndex])
        } else if (onCreateNew && clampedActiveIndex === rankedLedgers.length) {
          handleTriggerCreate()
        }
      }
      return
    }

    if (event.key === 'Escape') {
      if (isOpen) {
        event.preventDefault()
        event.stopPropagation()
        closePopup()
        window.requestAnimationFrame(() => {
          inputRef.current?.select()
        })
      }
      return
    }

    if (event.key === 'Tab') {
      if (isOpen) {
        closePopup()
      }
    }
  }

  const displayValue = isOpen && hasTyped ? query : selectedLabel
  const createRowIndex = rankedLedgers.length

  return (
    <div ref={containerRef} className={cn('relative w-full', className)}>
      <div className="relative flex items-center">
        <input
          ref={inputRef}
          id={inputId}
          type="text"
          role="combobox"
          aria-expanded={isOpen}
          aria-controls={listboxId}
          aria-autocomplete="list"
          aria-activedescendant={activeOptionId}
          aria-label={ariaLabel}
          aria-invalid={error ? true : undefined}
          autoComplete="off"
          disabled={disabled}
          placeholder={placeholder}
          value={displayValue}
          onFocus={() => {
            if (!isOpen) {
              openPopup(true)
            }
          }}
          onClick={() => {
            if (!isOpen) {
              openPopup(true)
            }
          }}
          onChange={(e) => {
            const nextVal = e.target.value
            if (!isOpen) {
              setCoords(computePopupCoords(containerRef.current))
              setIsOpen(true)
            }
            setHasTyped(true)
            setQuery(nextVal)
            navModeRef.current = 'keyboard'
            setActiveIndex(0)
          }}
          onBlur={(e) => {
            const related = e.relatedTarget as Node | null
            if (related && listboxRef.current?.contains(related)) return
            closePopup()
          }}
          onKeyDown={handleKeyDown}
          className={cn(
            'w-full rounded-sm border bg-surface pl-3 text-primary-text placeholder:text-disabled-text',
            'transition-[border-color,background-color] duration-[var(--dur-fast)] ease-[var(--ease-out)]',
            'hover:border-border-strong disabled:cursor-not-allowed disabled:bg-muted disabled:text-disabled-text',
            compact ? 'h-9 text-[13px]' : 'h-[var(--control-h)] text-[13.5px]',
            allowClear && selectedLedger ? 'pr-14' : 'pr-8',
            error ? 'border-danger' : 'border-border-input',
          )}
        />

        <div className="pointer-events-none absolute right-2 top-1/2 flex -translate-y-1/2 items-center gap-1">
          {allowClear && selectedLedger && !disabled ? (
            <button
              type="button"
              tabIndex={-1}
              aria-label="Clear selected ledger"
              onMouseDown={(e) => {
                e.preventDefault()
                e.stopPropagation()
                onChange(null, null)
                setHasTyped(false)
                setQuery('')
                setActiveIndex(0)
              }}
              className="pointer-events-auto flex h-6 w-6 items-center justify-center rounded-sm text-muted-text hover:bg-muted hover:text-primary-text cursor-pointer"
            >
              <X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            </button>
          ) : null}
          <ChevronDown
            className={cn(
              'h-4 w-4 text-muted-text transition-transform duration-[var(--dur-fast)]',
              isOpen && 'rotate-180',
            )}
            strokeWidth={1.75}
            aria-hidden="true"
          />
        </div>
      </div>

      {isOpen && typeof document !== 'undefined'
        ? createPortal(
            <div
              ref={listboxRef}
              id={listboxId}
              role="listbox"
              aria-label={ariaLabel ?? 'Ledger options'}
              style={{
                position: 'fixed',
                left: coords.left,
                width: coords.width,
                top: coords.top,
                bottom: coords.bottom,
              }}
              className="z-[calc(var(--z-modal)+20)] overflow-hidden rounded-md border border-border-strong bg-raised text-primary-text shadow-md print:hidden"
            >
              <div
                style={{ maxHeight: coords.maxListHeight }}
                className="overflow-y-auto p-1"
              >
                {rankedLedgers.length === 0 ? (
                  <div className="px-3 py-4 text-center text-[12.5px] text-muted-text">
                    No ledgers match &ldquo;{activeSearch.trim()}&rdquo;.
                  </div>
                ) : (
                  rankedLedgers.map((ledger, idx) => {
                    const isActive = idx === clampedActiveIndex
                    const isSelected = selectedLedger?.id === ledger.id
                    const isZeroBalance = toScaledInt(ledger.closing_balance) === 0n

                    return (
                      <div
                        key={ledger.id}
                        id={`${listboxId}-opt-${idx}`}
                        role="option"
                        aria-selected={isActive}
                        onMouseEnter={() => {
                          navModeRef.current = 'pointer'
                          setActiveIndex(idx)
                        }}
                        onMouseDown={(e) => {
                          e.preventDefault()
                          handleSelectLedger(ledger)
                        }}
                        className={cn(
                          'flex items-center justify-between gap-3 rounded-sm px-2.5 py-2 text-left transition-colors duration-[var(--dur-fast)] cursor-pointer',
                          isActive
                            ? 'bg-row-selected shadow-[inset_2px_0_0_0_var(--accent-primary)]'
                            : 'hover:bg-row-hover',
                        )}
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            {isSelected ? (
                              <Check
                                className="h-3.5 w-3.5 shrink-0 text-accent"
                                strokeWidth={2}
                                aria-hidden="true"
                              />
                            ) : null}
                            <p className="truncate text-[13.5px] font-medium text-primary-text">
                              {renderHighlightedText(ledger.name, activeSearch)}
                            </p>
                          </div>
                          <p className="mt-0.5 truncate text-[11.5px] text-muted-text">
                            <span className="code-mono">
                              {renderHighlightedText(ledger.code, activeSearch)}
                            </span>
                            <span> · {ledger.group_name}</span>
                            {ledger.party_gstin ? (
                              <span className="code-mono"> · {ledger.party_gstin}</span>
                            ) : null}
                          </p>
                        </div>

                        <div className="shrink-0 text-right">
                          {isZeroBalance ? (
                            <span className="code-mono text-[12px] text-disabled-text">0.00</span>
                          ) : (
                            <span className="code-mono text-[12.5px] font-medium text-primary-text">
                              {formatCurrency(ledger.closing_balance, { showSymbol: false })}
                              <span className="ml-1 text-[11px] font-medium text-muted-text">
                                {ledger.closing_dr_cr === 'DR' ? 'Dr' : 'Cr'}
                              </span>
                            </span>
                          )}
                        </div>
                      </div>
                    )
                  })
                )}
              </div>

              {onCreateNew ? (
                <div className="border-t border-border-subtle bg-muted/60 p-1">
                  <div
                    id={`${listboxId}-opt-${createRowIndex}`}
                    role="option"
                    aria-selected={clampedActiveIndex === createRowIndex}
                    onMouseEnter={() => {
                      navModeRef.current = 'pointer'
                      setActiveIndex(createRowIndex)
                    }}
                    onMouseDown={(e) => {
                      e.preventDefault()
                      handleTriggerCreate()
                    }}
                    className={cn(
                      'flex items-center justify-between gap-2 rounded-sm px-2.5 py-2 text-[13px] font-medium cursor-pointer transition-colors duration-[var(--dur-fast)]',
                      clampedActiveIndex === createRowIndex
                        ? 'bg-row-selected text-accent shadow-[inset_2px_0_0_0_var(--accent-primary)]'
                        : 'text-accent hover:bg-row-hover',
                    )}
                  >
                    <span className="inline-flex min-w-0 items-center gap-1.5">
                      <Plus className="h-3.5 w-3.5 shrink-0" strokeWidth={2} aria-hidden="true" />
                      <span className="truncate">
                        {activeSearch.trim()
                          ? `Create "${activeSearch.trim()}"`
                          : (createNewLabel ?? 'Create New Ledger')}
                      </span>
                    </span>
                    <Kbd>Alt+C</Kbd>
                  </div>
                </div>
              ) : null}
            </div>,
            document.body,
          )
        : null}
    </div>
  )
}
