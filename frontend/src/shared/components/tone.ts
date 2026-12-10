/**
 * Semantic colour, decided once.
 *
 * Kept out of the component file so the tone map can be imported anywhere without
 * breaking fast refresh, and so there is exactly one answer to "what colour is a
 * trade-up?".
 */

export type Tone = 'neutral' | 'teal' | 'amber' | 'red' | 'green' | 'violet'

export const TONES: Record<Tone, string> = {
  neutral: 'bg-ink-200/70 text-ink-700 dark:bg-ink-800 dark:text-ink-300',
  teal: 'bg-teal-500/15 text-teal-700 dark:text-teal-300',
  amber: 'bg-amber-500/15 text-amber-700 dark:text-amber-300',
  red: 'bg-red-500/15 text-red-700 dark:text-red-300',
  green: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  violet: 'bg-violet-500/15 text-violet-700 dark:text-violet-300',
}

/** Replenishment, cross-sell and trade-up are three different sales motions, so they
 *  do not share a colour. */
export const OPPORTUNITY_TONE: Record<string, Tone> = {
  REPLENISHMENT: 'teal',
  CROSS_SELL: 'violet',
  TRADE_UP: 'amber',
  NONE: 'neutral',
}
