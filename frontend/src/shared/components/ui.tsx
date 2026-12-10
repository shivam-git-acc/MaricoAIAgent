/**
 * The small set of primitives the console is built from.
 *
 * Semantic colour is assigned here and nowhere else, so a red chip means the same
 * thing in the cart as it does in the queue: red is a hard stop (out of stock, do not
 * call, a blocked state), amber is "orderable but constrained", teal is the accent for
 * the thing the operator is meant to act on, and everything else stays neutral.
 */

import { useEffect, useState, type ReactNode } from 'react'
import clsx from 'clsx'
import { TONES, type Tone } from './tone'

export type { Tone }

export function Badge({
  tone = 'neutral',
  children,
  className,
  title,
}: {
  tone?: Tone
  children: ReactNode
  className?: string
  title?: string
}) {
  return (
    <span
      title={title}
      className={clsx(
        'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium',
        'whitespace-nowrap',
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  )
}

export function Panel({
  title,
  right,
  children,
  className,
  bodyClassName,
}: {
  title?: ReactNode
  right?: ReactNode
  children: ReactNode
  className?: string
  bodyClassName?: string
}) {
  return (
    <section className={clsx('panel flex min-h-0 flex-col', className)}>
      {title != null && (
        <header className="panel-head flex items-center justify-between gap-2">
          <span className="truncate">{title}</span>
          {right}
        </header>
      )}
      <div className={clsx('min-h-0 flex-1 overflow-auto', bodyClassName)}>{children}</div>
    </section>
  )
}

export function Button({
  children,
  onClick,
  variant = 'default',
  disabled,
  title,
  type = 'button',
  className,
}: {
  children: ReactNode
  onClick?: () => void
  variant?: 'default' | 'primary' | 'danger' | 'ghost'
  disabled?: boolean
  title?: string
  type?: 'button' | 'submit'
  className?: string
}) {
  const variants = {
    default:
      'bg-white border border-ink-300 text-ink-800 hover:bg-ink-100 ' +
      'dark:bg-ink-850 dark:border-ink-700 dark:text-ink-200 dark:hover:bg-ink-800',
    primary:
      'bg-teal-600 text-white hover:bg-teal-700 border border-teal-700 ' +
      'dark:bg-teal-600 dark:hover:bg-teal-500 dark:border-teal-500',
    danger:
      'bg-white border border-red-300 text-red-700 hover:bg-red-50 ' +
      'dark:bg-ink-850 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950/40',
    ghost:
      'text-ink-600 hover:bg-ink-200/60 dark:text-ink-400 dark:hover:bg-ink-800',
  }
  return (
    <button
      type={type}
      title={title}
      disabled={disabled}
      onClick={onClick}
      className={clsx(
        'inline-flex items-center justify-center gap-1.5 rounded-md px-2.5 py-1.5',
        'text-[13px] font-medium transition-colors',
        'disabled:cursor-not-allowed disabled:opacity-45',
        variants[variant],
        className,
      )}
    >
      {children}
    </button>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <p className="px-3 py-6 text-center text-[13px] text-ink-500 dark:text-ink-500">
      {children}
    </p>
  )
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-0.5">
      <dt className="text-[12px] text-ink-500 dark:text-ink-500">{label}</dt>
      <dd className="stat text-right text-ink-900 dark:text-ink-100">{children}</dd>
    </div>
  )
}

export function Spinner({ label }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 px-3 py-6 text-[13px] text-ink-500">
      <span className="size-3 animate-spin rounded-full border-2 border-ink-400 border-t-transparent" />
      {label ?? 'Loading'}
    </div>
  )
}

/** A row that is coming, drawn at the size it will be.
 *
 *  Preferred to a centred spinner wherever the shape of the result is already known:
 *  the panel keeps its height, so the layout does not jump when the data lands, and
 *  the operator can see *what* is loading rather than only that something is.
 */
export function Skeleton({
  rows = 4,
  className,
}: {
  rows?: number
  className?: string
}) {
  return (
    <div className="space-y-px p-2" aria-hidden>
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className={clsx(
            'shimmer rounded-md bg-ink-200/60 text-ink-700 dark:bg-ink-800/70 dark:text-ink-300',
            className ?? 'h-11',
          )}
          style={{ animationDelay: `${index * 90}ms` }}
        />
      ))}
    </div>
  )
}

/** The agent composing a reply.
 *
 *  A live turn can take twenty seconds -- the model thinks, calls a tool, reads the
 *  result, thinks again. A static line of text for that long reads as a hang. This
 *  sits where the reply itself will appear, so the wait happens in the right place,
 *  and it counts the seconds once they become long enough to worry about rather than
 *  from the start, which would only draw attention to a wait that is usually short.
 */
export function Thinking() {
  // The component is mounted only while the turn is in flight, so the effect firing
  // *is* the start of the wait. Reading the clock there rather than during render
  // keeps the render pure -- and counting from a locally held start means nothing
  // outside has to remember to reset it between turns.
  const [elapsed, setElapsed] = useState(0)

  useEffect(() => {
    const started = Date.now()
    const id = setInterval(
      () => setElapsed(Math.floor((Date.now() - started) / 1000)),
      250,
    )
    return () => clearInterval(id)
  }, [])

  return (
    <div className="rise flex justify-start pl-8">
      <div className="flex items-center gap-2 rounded-2xl rounded-bl-md bg-ink-100 px-3.5 py-3 ring-1 ring-ink-200/70 dark:bg-ink-850 dark:ring-ink-800">
        <span className="flex gap-1" aria-hidden>
          {[0, 1, 2].map((dot) => (
            <span
              key={dot}
              className="size-1.5 rounded-full bg-ink-500 dark:bg-ink-400"
              style={{ animation: `thinking 1.2s ${dot * 0.16}s infinite ease-in-out` }}
            />
          ))}
        </span>
        <span className="sr-only">The agent is composing a reply</span>
        {elapsed >= 4 && (
          <span className="num text-[11px] tabular-nums text-ink-500">{elapsed}s</span>
        )}
      </div>
    </div>
  )
}

/** Stock is the figure an operator is most likely to repeat aloud, so its colour is
 *  fixed by status rather than chosen per component. */
export function StockChip({
  status,
  units,
}: {
  status: string | null | undefined
  units: number | null | undefined
}) {
  const tone: Tone =
    status === 'OUT_OF_STOCK' ? 'red'
      : status === 'LOW_STOCK' ? 'amber'
        : status === 'AVAILABLE' ? 'green'
          : 'neutral'
  const label =
    status === 'OUT_OF_STOCK' ? 'Out of stock'
      : status === 'LOW_STOCK' ? (units == null ? 'Low stock' : `Low stock: ${units}`)
        : status === 'AVAILABLE' ? (units == null ? 'Available' : `${units} available`)
          : 'Stock unknown'
  return <Badge tone={tone}>{label}</Badge>
}
