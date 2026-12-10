/**
 * The order as the backend holds it, plus the read-back the retailer was given.
 *
 * Three things here are not cosmetic:
 *
 * The **order version** (the snapshot hash) is shown. Consent is bound to one exact
 * version, so when a quantity changes the hash changes and the earlier agreement is
 * void. Showing it is what makes that visible rather than magical.
 *
 * The **conversion note** is shown per line. "10 litres" becoming ten one-litre packs
 * is a rule applied to the retailer's words, and the operator can see which rule.
 *
 * And a **blocking validation failure** is shown as it is: the order cannot be placed,
 * with the actual available number. The console never offers to trim a quantity.
 */

import { Check, Hash, ShieldCheck, TriangleAlert } from 'lucide-react'
import { Badge, Empty, Panel, StockChip } from '../../shared/components/ui'
import type { DraftOrder as Order } from '../../shared/api/types'

export function DraftOrderPanel({
  order,
  status,
}: {
  order: Order | null
  status: string | null
}) {
  const awaiting = status === 'AWAITING_ORDER_CONFIRMATION'

  if (!order || order.items.length === 0) {
    return (
      <Panel title="Draft order" className="min-h-0">
        <Empty>Nothing in the order yet.</Empty>
      </Panel>
    )
  }

  const validation = order.validation
  const blocked = validation != null && !validation.ok
  const byLine = new Map((validation?.lines ?? []).map((line) => [line.sku_id, line]))

  return (
    <Panel
      title={`Draft order · ${order.items.length} line${order.items.length === 1 ? '' : 's'}`}
      right={
        <span className="flex items-center gap-1.5">
          {order.has_valid_confirmation ? (
            <Badge tone="green" title="The retailer agreed to this exact version">
              <ShieldCheck className="size-3" /> confirmed
            </Badge>
          ) : (
            <Badge tone="neutral">{order.status.replace(/_/g, ' ').toLowerCase()}</Badge>
          )}
        </span>
      }
      className="min-h-0"
    >
      <table className="w-full text-[12px]">
        <thead className="text-[10px] uppercase tracking-wider text-ink-400">
          <tr className="border-b border-ink-200 dark:border-ink-800">
            <th className="px-2 py-1 text-left font-semibold">Line</th>
            <th className="px-2 py-1 text-right font-semibold">Qty</th>
            <th className="px-2 py-1 text-right font-semibold">Rate</th>
            <th className="px-2 py-1 text-right font-semibold">Total</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-ink-200 dark:divide-ink-800">
          {order.items.map((item) => {
            const check = byLine.get(item.sku_id)
            return (
              <tr key={item.sku_id} className="align-top">
                <td className="px-2 py-1.5">
                  <p className="font-medium">{item.display_name}</p>
                  <p className="mt-0.5 flex flex-wrap items-center gap-1.5">
                    <span className="num text-[10px] text-ink-400">{item.sku_id}</span>
                    <StockChip
                      status={check?.stock_status}
                      units={check?.available_units}
                    />
                  </p>
                  {item.conversion_note && (
                    <p className="mt-0.5 text-[10px] text-ink-500 dark:text-ink-500">
                      {item.conversion_note}
                    </p>
                  )}
                  {check && !check.ok && (
                    <p className="mt-0.5 text-[10px] text-red-600 dark:text-red-400">
                      {check.error_code}: {check.message}
                    </p>
                  )}
                </td>
                <td className="num px-2 py-1.5 text-right whitespace-nowrap">
                  {item.quantity_units}
                  <span className="ml-1 text-[10px] text-ink-400">{item.selling_unit}</span>
                </td>
                <td className="num px-2 py-1.5 text-right whitespace-nowrap text-ink-600 dark:text-ink-400">
                  {item.unit_price_inr}
                </td>
                <td className="num px-2 py-1.5 text-right font-medium whitespace-nowrap">
                  {item.line_total_inr}
                </td>
              </tr>
            )
          })}
        </tbody>
        <tfoot>
          <tr className="border-t border-ink-300 dark:border-ink-700">
            <td className="px-2 py-1.5 text-[11px] uppercase tracking-wider text-ink-500" colSpan={3}>
              Total · {order.total_units} units
            </td>
            <td className="num px-2 py-1.5 text-right text-[13px] font-semibold">
              {order.subtotal_inr}
            </td>
          </tr>
        </tfoot>
      </table>

      {blocked && (
        <p className="m-2 flex items-start gap-2 rounded-md bg-red-500/10 p-2 text-[12px] text-red-700 dark:text-red-300">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0" />
          This order cannot be placed as it stands ({validation!.blocking_codes.join(', ')}).
          The agent states the true availability and asks; it never reduces a quantity on
          the retailer's behalf.
        </p>
      )}

      <div className="m-2 rounded-md border border-ink-200 p-2 dark:border-ink-800">
        <p className="mb-1.5 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-ink-500">
          <Hash className="size-3" />
          Order version
          <code className="num font-mono normal-case tracking-normal text-ink-600 dark:text-ink-400">
            {order.snapshot_hash_short ?? '–'}
          </code>
        </p>
        <p className="text-[11px] leading-relaxed text-ink-500 dark:text-ink-500">
          Consent is bound to this version. Change a quantity and the version changes,
          which voids the agreement and forces a fresh read-back.
        </p>
      </div>

      {awaiting && (
        <div className="m-2 rounded-md border border-amber-500/40 bg-amber-500/5 p-2">
          <p className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-400">
            Read back to the retailer
          </p>
          <ul className="space-y-0.5">
            {order.readback_lines.map((line) => (
              <li key={line} className="flex items-start gap-1.5 text-[12px]">
                <Check className="mt-0.5 size-3 shrink-0 text-amber-600 dark:text-amber-400" />
                {line}
              </li>
            ))}
          </ul>
          <p className="num mt-1.5 border-t border-amber-500/30 pt-1.5 text-[12px] font-semibold">
            Total {order.subtotal_inr}
          </p>
          <p className="mt-1.5 text-[11px] leading-relaxed text-ink-600 dark:text-ink-400">
            {order.has_valid_confirmation
              ? 'The retailer has agreed to this exact version. The agent may now place it.'
              : 'Waiting for a clear yes from the retailer. Consent is read from their own words, server-side — the agent cannot supply it.'}
          </p>
        </div>
      )}
    </Panel>
  )
}
