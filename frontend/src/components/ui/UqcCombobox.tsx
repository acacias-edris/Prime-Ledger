import React, {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown } from 'lucide-react';
import { GST_UQC_BY_CODE, GST_UQC_CATALOG, type GstUqcEntry } from '../../lib/gstUqc';

export interface UqcComboboxProps {
  value: string | null | undefined;
  onChange: (code: string, entry: GstUqcEntry) => void;
  catalog?: readonly GstUqcEntry[];
  placeholder?: string;
  id?: string;
  ariaLabel?: string;
  disabled?: boolean;
  error?: string;
  compact?: boolean;
  className?: string;
  excludeNA?: boolean;
}

interface RankedUqc {
  entry: GstUqcEntry;
  rank: number;
}

function rankUqc(entry: GstUqcEntry, rawQuery: string): number | null {
  const q = rawQuery.trim().toLowerCase();
  if (!q) return 0;

  const code = entry.code.toLowerCase();
  const label = entry.label.toLowerCase();
  const category = entry.category.toLowerCase();

  if (code === q) return 0;
  if (code.startsWith(q)) return 1;
  if (label.startsWith(q)) return 2;
  if (label.split(/[\s/\-()]+/).some((w) => w.startsWith(q))) return 3;
  if (label.includes(q)) return 4;
  if (code.includes(q)) return 5;
  if (category.includes(q)) return 6;
  return null;
}

function HighlightMatch({ text, query }: { text: string; query: string }) {
  const trimmed = query.trim();
  if (!trimmed) return <>{text}</>;
  const idx = text.toLowerCase().indexOf(trimmed.toLowerCase());
  if (idx === -1) return <>{text}</>;

  const before = text.slice(0, idx);
  const match = text.slice(idx, idx + trimmed.length);
  const after = text.slice(idx + trimmed.length);

  return (
    <>
      {before}
      <mark className="bg-accent/15 text-accent font-semibold rounded-[2px] px-0.5">
        {match}
      </mark>
      {after}
    </>
  );
}

interface PopupCoords {
  top: number;
  bottom: number;
  left: number;
  width: number;
  openUpward: boolean;
}

export const UqcCombobox: React.FC<UqcComboboxProps> = ({
  value,
  onChange,
  catalog = GST_UQC_CATALOG,
  placeholder = 'Search GST UQC (e.g. NOS, KGS, BOX)...',
  id,
  ariaLabel = 'GST UQC Unit',
  disabled = false,
  error,
  compact = false,
  className = '',
  excludeNA = false,
}) => {
  const generatedId = useId();
  const inputId = id ?? `uqc-combobox-${generatedId}`;
  const listboxId = `uqc-listbox-${generatedId}`;

  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const [coords, setCoords] = useState<PopupCoords | null>(null);

  const wrapperRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const normalizedValue = (value ?? '').trim().toUpperCase();

  const availableCatalog = useMemo(
    () => (excludeNA ? catalog.filter((entry) => entry.code !== 'NA') : catalog),
    [catalog, excludeNA],
  );

  const selectedEntry = useMemo(() => {
    if (!normalizedValue) return null;
    return (
      availableCatalog.find((e) => e.code === normalizedValue) ??
      GST_UQC_BY_CODE[normalizedValue] ??
      null
    );
  }, [availableCatalog, normalizedValue]);

  const selectedDisplay = selectedEntry
    ? `${selectedEntry.code} — ${selectedEntry.label}`
    : normalizedValue;

  const filtered = useMemo(() => {
    const ranked: RankedUqc[] = [];
    for (const entry of availableCatalog) {
      const r = rankUqc(entry, query);
      if (r !== null) {
        ranked.push({ entry, rank: r });
      }
    }
    ranked.sort((a, b) => {
      if (a.rank !== b.rank) return a.rank - b.rank;
      return a.entry.code.localeCompare(b.entry.code);
    });
    return ranked.map((r) => r.entry);
  }, [availableCatalog, query]);

  const safeActiveIndex =
    filtered.length > 0 ? Math.min(activeIndex, filtered.length - 1) : -1;

  const updatePosition = useCallback(() => {
    const el = wrapperRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom;
    const openUpward = spaceBelow < 260 && rect.top > spaceBelow;
    const width = Math.max(rect.width, 336);
    const maxLeft = Math.max(8, window.innerWidth - width - 8);
    const left = Math.min(rect.left, maxLeft);

    setCoords({
      top: rect.bottom + 4,
      bottom: window.innerHeight - rect.top + 4,
      left,
      width,
      openUpward,
    });
  }, []);

  useLayoutEffect(() => {
    if (!isOpen) return;
    const frameId = window.requestAnimationFrame(updatePosition);
    const handleScrollOrResize = () => updatePosition();
    window.addEventListener('resize', handleScrollOrResize);
    window.addEventListener('scroll', handleScrollOrResize, true);
    return () => {
      window.cancelAnimationFrame(frameId);
      window.removeEventListener('resize', handleScrollOrResize);
      window.removeEventListener('scroll', handleScrollOrResize, true);
    };
  }, [isOpen, updatePosition]);

  useEffect(() => {
    if (!isOpen) return;
    const handleOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        wrapperRef.current?.contains(target) ||
        listRef.current?.contains(target)
      ) {
        return;
      }
      setIsOpen(false);
      setQuery('');
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || safeActiveIndex < 0) return;
    const optEl = document.getElementById(
      `${listboxId}-opt-${safeActiveIndex}`,
    );
    optEl?.scrollIntoView({ block: 'nearest' });
  }, [isOpen, safeActiveIndex, listboxId]);

  const openPopup = useCallback(() => {
    if (disabled) return;
    setIsOpen(true);
    setQuery('');
    const currentIdx = normalizedValue
      ? availableCatalog.findIndex((e) => e.code === normalizedValue)
      : 0;
    setActiveIndex(currentIdx >= 0 ? currentIdx : 0);
  }, [availableCatalog, disabled, normalizedValue]);

  const commitSelection = useCallback(
    (entry: GstUqcEntry) => {
      setIsOpen(false);
      setQuery('');
      onChange(entry.code, entry);
    },
    [onChange],
  );

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (disabled) return;

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (!isOpen) {
        openPopup();
        return;
      }
      if (filtered.length === 0) return;
      setActiveIndex((prev) => (prev + 1) % filtered.length);
      return;
    }

    if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (!isOpen) {
        openPopup();
        return;
      }
      if (filtered.length === 0) return;
      setActiveIndex((prev) => (prev - 1 + filtered.length) % filtered.length);
      return;
    }

    if (e.key === 'Enter') {
      if (isOpen) {
        e.preventDefault();
        const chosen = filtered[safeActiveIndex] ?? filtered[0];
        if (chosen) {
          commitSelection(chosen);
        }
      }
      return;
    }

    if (e.key === 'Escape') {
      if (isOpen) {
        e.preventDefault();
        e.stopPropagation();
        setIsOpen(false);
        setQuery('');
      }
      return;
    }

    if (e.key === 'Tab') {
      if (isOpen) {
        setIsOpen(false);
        setQuery('');
      }
    }
  };

  const activeDescendantId =
    isOpen && safeActiveIndex >= 0
      ? `${listboxId}-opt-${safeActiveIndex}`
      : undefined;

  const heightCls = compact
    ? 'h-9 text-[12.5px] px-2.5'
    : 'h-[var(--control-h)] text-[13.5px] px-3';

  return (
    <div ref={wrapperRef} className={`relative w-full ${className}`}>
      <div className="relative flex items-center">
        <input
          ref={inputRef}
          id={inputId}
          type="text"
          role="combobox"
          aria-label={ariaLabel}
          aria-expanded={isOpen}
          aria-controls={listboxId}
          aria-autocomplete="list"
          aria-activedescendant={activeDescendantId}
          aria-invalid={error ? true : undefined}
          disabled={disabled}
          value={isOpen ? query : selectedDisplay}
          placeholder={placeholder}
          autoComplete="off"
          onFocus={(e) => {
            openPopup();
            e.currentTarget.select();
          }}
          onClick={(e) => {
            if (!isOpen) {
              openPopup();
              e.currentTarget.select();
            }
          }}
          onChange={(e) => {
            if (!isOpen) setIsOpen(true);
            setQuery(e.target.value);
            setActiveIndex(0);
          }}
          onKeyDown={handleKeyDown}
          className={`w-full rounded-sm border bg-surface pr-7 text-primary-text placeholder:text-disabled-text transition-colors duration-[var(--dur-fast)] ease-[var(--ease-out)] focus:outline-none focus:ring-2 ${
            error
              ? 'border-danger focus:border-danger focus:ring-danger/20'
              : 'border-border-input hover:border-border-strong focus:border-accent focus:ring-ring-focus/20'
          } ${disabled ? 'cursor-not-allowed bg-muted text-disabled-text' : ''} ${heightCls}`}
        />
        <button
          type="button"
          tabIndex={-1}
          disabled={disabled}
          aria-label={isOpen ? 'Close UQC list' : 'Open UQC list'}
          onMouseDown={(e) => {
            e.preventDefault();
            if (disabled) return;
            if (isOpen) {
              setIsOpen(false);
              setQuery('');
            } else {
              inputRef.current?.focus();
              openPopup();
            }
          }}
          className="absolute right-1.5 flex h-6 w-6 items-center justify-center rounded-sm text-muted-text hover:text-primary-text"
        >
          <ChevronDown
            className={`h-3.5 w-3.5 transition-transform duration-[var(--dur-fast)] ${
              isOpen ? 'rotate-180 text-accent' : ''
            }`}
          />
        </button>
      </div>

      {error && (
        <p className="mt-1 text-[11.5px] font-medium text-danger">{error}</p>
      )}

      {isOpen &&
        coords &&
        createPortal(
          <div
            ref={listRef}
            id={listboxId}
            role="listbox"
            aria-label={ariaLabel}
            style={{
              position: 'fixed',
              left: `${coords.left}px`,
              width: `${coords.width}px`,
              ...(coords.openUpward
                ? { bottom: `${coords.bottom}px` }
                : { top: `${coords.top}px` }),
            }}
            className="z-[calc(var(--z-modal)+20)] overflow-hidden rounded-md border border-border-strong bg-raised text-primary-text shadow-md print:hidden"
          >
            <div className="max-h-64 overflow-y-auto p-1">
              {filtered.length === 0 ? (
                <div className="px-3 py-4 text-center text-[12.5px] text-muted-text">
                  No GST UQC matches &ldquo;{query.trim()}&rdquo;
                </div>
              ) : (
                filtered.map((entry, idx) => {
                  const isActive = idx === safeActiveIndex;
                  const isSelected = entry.code === normalizedValue;
                  return (
                    <div
                      key={entry.code}
                      id={`${listboxId}-opt-${idx}`}
                      role="option"
                      aria-selected={isSelected}
                      onMouseEnter={() => setActiveIndex(idx)}
                      onMouseDown={(e) => {
                        e.preventDefault();
                        commitSelection(entry);
                      }}
                      className={`flex cursor-pointer items-center justify-between gap-2 rounded-sm px-2.5 py-1.5 transition-colors duration-[var(--dur-fast)] ${
                        isActive
                          ? 'bg-row-selected shadow-[inset_2px_0_0_0_var(--accent-primary)] text-primary-text'
                          : 'hover:bg-row-hover text-primary-text'
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="code-mono inline-flex min-w-[42px] items-center justify-center rounded-sm border border-border-subtle bg-muted px-1.5 py-0.5 text-[11.5px] font-semibold text-primary-text">
                          <HighlightMatch text={entry.code} query={query} />
                        </span>
                        <span className="truncate text-[13px] font-medium">
                          <HighlightMatch text={entry.label} query={query} />
                        </span>
                        {isSelected && (
                          <Check className="h-3.5 w-3.5 shrink-0 text-accent" />
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-1.5 text-[11px] text-muted-text">
                        <span>{entry.category}</span>
                        <span className="code-mono rounded bg-muted px-1 py-0.5 text-[10.5px]">
                          {entry.defaultDecimals}d
                        </span>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
            <div className="flex items-center justify-between border-t border-border-subtle bg-muted px-3 py-1.5 text-[11px] text-muted-text">
              <span>{filtered.length} of {availableCatalog.length} GSTN UQC codes</span>
              <span className="code-mono">↑↓ · Enter · Esc</span>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
};

export default UqcCombobox;
