/**
 * Presentation only.
 *
 * Note what is *not* here: no money arithmetic, no stock comparison, no scoring. Money
 * arrives from the server already formatted ("Rs 2,112") because it is computed in
 * integer paise server-side, and re-deriving it in the browser would create a second
 * source of truth for the figure an operator reads out to a retailer.
 */

export function relativeTime(iso: string): string {
  const then = new Date(iso).getTime()
  const seconds = Math.round((Date.now() - then) / 1000)
  if (!Number.isFinite(seconds)) return ''
  if (seconds < 5) return 'now'
  if (seconds < 60) return `${seconds}s ago`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

export function clockTime(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

/** "AWAITING_ORDER_CONFIRMATION" -> "Awaiting order confirmation" */
export function humanise(token: string): string {
  const spaced = token.replace(/_/g, ' ').toLowerCase()
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

export function titleCase(token: string): string {
  return token
    .replace(/_/g, ' ')
    .toLowerCase()
    .replace(/\b\w/g, (character) => character.toUpperCase())
}

/** The one number the console does compute, and it is a label, not a figure. */
export function stockLabel(
  status: string | null | undefined,
  units: number | null | undefined,
): string {
  if (status === 'OUT_OF_STOCK') return 'Out of stock'
  if (status === 'UNKNOWN' || status == null) return 'Stock unknown'
  if (status === 'LOW_STOCK') return units == null ? 'Low stock' : `Low stock: ${units}`
  return units == null ? 'Available' : `${units} available`
}

export function initials(name: string): string {
  return name
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part.charAt(0).toUpperCase())
    .join('')
}
