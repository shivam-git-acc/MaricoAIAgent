/**
 * What to offer, and the reason attached to each.
 *
 * Typed badge, explanation, reason codes, live stock and the distributor billing price.
 * The reason codes are on screen because they are the audit trail of the ranking: a
 * reviewer can see that REORDER_OVERDUE and HIGH_HISTORICAL_DEMAND put a line at the
 * top, rather than taking a score on trust.
 *
 * Suppressed while a read-back is outstanding, mirroring the backend: putting a new
 * offer in front of an operator mid-confirmation is how a retailer gets talked out of
 * an order they had already agreed to.
 *
 * A product the retailer refused on an earlier call is missing from the list, and the
 * footer says so. That is the point of the footer: an operator who expects to see Livon
 * and does not has found a bug as far as they can tell, whereas "declined twice, back
 * in 34 days" is a rule they can work with.
 */

import { useQuery } from '@tanstack/react-query'
import { api } from '../../shared/api/client'
import { Badge, Empty, Panel, Skeleton, StockChip } from '../../shared/components/ui'
import { OPPORTUNITY_TONE } from '../../shared/components/tone'
import { titleCase } from '../../shared/format'

export function Recommendations({
  retailerId,
  identityConfirmed,
  status,
}: {
  retailerId: string | null
  identityConfirmed: boolean
  status: string | null
}) {
  const enabled = retailerId != null && identityConfirmed
  const { data, isLoading } = useQuery({
    queryKey: ['recommendations', retailerId],
    queryFn: () => api.recommendations(retailerId!),
    enabled,
  })

  if (!identityConfirmed) {
    return (
      <Panel title="Recommendations" className="min-h-0">
        <Empty>Withheld until the retailer's identity is confirmed.</Empty>
      </Panel>
    )
  }

  if (status === 'AWAITING_ORDER_CONFIRMATION') {
    return (
      <Panel title="Recommendations" className="min-h-0">
        <Empty>
          Held back while a read-back is on the table — the same rule the agent follows.
        </Empty>
      </Panel>
    )
  }

  return (
    <Panel
      title="Recommendations"
      right={
        data ? (
          <span className="text-[11px] font-normal normal-case tracking-normal text-ink-400">
            as of {data.as_of_date}
          </span>
        ) : null
      }
      className="min-h-0"
    >
      {isLoading && <Skeleton rows={3} className="h-24" />}
      {data?.recommendations.length === 0 && (
        <Empty>Nothing to suggest — every regular line is either fresh or out of stock.</Empty>
      )}
      <ul className="divide-y divide-ink-200 dark:divide-ink-800">
        {(data?.recommendations ?? []).map((item) => (
          <li key={item.sku_id} className="p-2.5">
            <div className="flex items-baseline justify-between gap-2">
              <p className="truncate text-[13px] font-medium">{item.display_name}</p>
              <Badge tone={OPPORTUNITY_TONE[item.type] ?? 'neutral'}>
                {titleCase(item.type)}
              </Badge>
            </div>
            <p className="mt-1 text-[12px] leading-relaxed text-ink-600 dark:text-ink-400">
              {item.explanation}
            </p>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              <StockChip status={item.stock_status} units={item.available_stock_units} />
              <span className="num text-[11px] text-ink-500">
                {item.unit_price_inr} / {item.selling_unit}
              </span>
            </div>
            <div className="mt-1.5 flex flex-wrap gap-1">
              {item.reason_codes.map((code) => (
                <code
                  key={code}
                  className="rounded bg-ink-200/70 px-1 py-0.5 text-[10px] text-ink-600 dark:bg-ink-800 dark:text-ink-400"
                >
                  {code}
                </code>
              ))}
            </div>
          </li>
        ))}
      </ul>
      {(data?.resting ?? []).length > 0 && (
        <div className="border-t border-ink-200 px-2.5 py-2 dark:border-ink-800">
          <p className="text-[10px] font-medium uppercase tracking-wide text-ink-400">
            Resting — refused on an earlier call
          </p>
          <ul className="mt-1 space-y-0.5">
            {(data?.resting ?? []).map((item) => (
              <li
                key={item.sku_id}
                className="flex items-baseline justify-between gap-2 text-[11px] text-ink-500"
              >
                <span className="truncate">{item.product_name}</span>
                <span className="num shrink-0 text-ink-400">
                  back in {item.days_until_eligible}d
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  )
}
