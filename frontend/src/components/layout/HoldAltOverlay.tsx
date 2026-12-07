import { useEffect, useRef, useState } from 'react'
import { Kbd } from '../ui/Kbd'

const SHORTCUTS: Array<{ keys: string; label: string }> = [
  { keys: 'Alt+G', label: 'Go To' },
  { keys: 'Alt+4..9', label: 'Vouchers' },
  { keys: 'Alt+C', label: 'New Party' },
  { keys: 'Alt+Q', label: 'Edit Log' },
  { keys: 'Ctrl+E', label: 'Export' },
  { keys: 'F8', label: 'Columnar' },
]

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return (
    tag === 'INPUT' ||
    tag === 'TEXTAREA' ||
    tag === 'SELECT' ||
    target.isContentEditable
  )
}

export function HoldAltOverlay() {
  const [visible, setVisible] = useState(false)
  const timerRef = useRef<number | null>(null)

  useEffect(() => {
    const clearHoldTimer = () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current)
        timerRef.current = null
      }
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (
        event.key === 'Alt' &&
        !event.ctrlKey &&
        !event.metaKey &&
        !event.shiftKey
      ) {
        if (event.repeat || isEditableElement(event.target)) return
        clearHoldTimer()
        timerRef.current = window.setTimeout(() => {
          setVisible(true)
          timerRef.current = null
        }, 450)
        return
      }
      // Any other key cancels hold timer & hides immediately so Alt+G / Alt+4..9 fire unimpeded
      clearHoldTimer()
      setVisible(false)
    }

    const handleKeyUp = (event: KeyboardEvent) => {
      if (event.key === 'Alt') {
        clearHoldTimer()
        setVisible(false)
      }
    }

    const handleBlur = () => {
      clearHoldTimer()
      setVisible(false)
    }

    window.addEventListener('keydown', handleKeyDown, true)
    window.addEventListener('keyup', handleKeyUp, true)
    window.addEventListener('blur', handleBlur)
    return () => {
      clearHoldTimer()
      window.removeEventListener('keydown', handleKeyDown, true)
      window.removeEventListener('keyup', handleKeyUp, true)
      window.removeEventListener('blur', handleBlur)
    }
  }, [])

  if (!visible) return null

  return (
    <div
      role="status"
      aria-live="polite"
      className="pointer-events-none fixed bottom-4 left-1/2 z-[var(--z-modal)] hidden -translate-x-1/2 items-center gap-4 rounded-lg border border-border-strong bg-raised px-4 py-2.5 shadow-md transition-opacity duration-[var(--dur-fast)] motion-reduce:transition-none lg:flex print:hidden"
    >
      <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-text">
        Quick Keys
      </span>
      <div className="flex items-center gap-3.5">
        {SHORTCUTS.map((sc) => (
          <div key={sc.keys} className="flex items-center gap-1.5 text-[12px]">
            <Kbd>{sc.keys}</Kbd>
            <span className="font-medium text-primary-text">{sc.label}</span>
          </div>
        ))}
      </div>
    </div>
  )
}
