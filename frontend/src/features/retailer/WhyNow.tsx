/**
 * "Why this retailer now", straight from the server.
 *
 * Every figure here -- the due count, the due ratio, the value at stake, the window
 * warning -- is computed by the recommendation and eligibility rules against the
 * dataset's own as-of date. The panel's job is to show the reasoning, including the
 * parts that argue against calling.
 */

import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, PhoneOff, TrendingUp } from 'lucide-react'
import { api } from '../../shared/api/client'
import { Badge, Button, Empty, Field, Panel, Skeleton, StockChip } from '../../shared/components/ui'
import type { RetailerListItem } from '../../shared/api/types'

export function WhyNow({
  retailer,
  onStart,
  starting,
  callOpen,
}: {
  retailer: RetailerListItem | null
  onStart: (options?: { overrideReason?: string }) => void
  starting: boolean
  callOpen: boolean
}) {
  const { data, isLoading } = useQuery({
    queryKey: ['context', retailer?.retailer_id],
    queryFn: () => api.retailerContext(retailer!.retailer_id),
    enabled: retailer != null,
  })

  if (retailer == null) {
    return (
      <Panel title="Why this retailer" className="shrink-0">
        <Empty>Pick a retailer from the queue.</Empty>
      </Panel>
    )
  }

  const priority = data?.call_priority
  const profile = data?.profile

  return (
    <Panel
      title="Why this retailer"
      right={
        priority ? (
          <Badge tone="teal" title="Priority score from the server's own ranking">
            <TrendingUp className="size-3" /> {priority.priority_score.toFixed(2)}
          </Badge>
        ) : null
      }
      className="shrink-0"
      bodyClassName="p-3 space-y-3"
    >
      {isLoading && <Skeleton rows={4} className="h-5" />}

      {retailer.do_not_call && (
        <p className="flex items-start gap-2 rounded-md bg-red-500/10 p-2 text-[12px] text-red-700 dark:text-red-300">
          <PhoneOff className="mt-0.5 size-3.5 shrink-0" />
          This retailer has asked not to be contacted. Starting a call is blocked by the
          backend, not just by this button.
        </p>
      )}

      {priority && (
        <>
          <p className="text-[13px] leading-relaxed text-ink-700 dark:text-ink-300">
            {priority.explanation}
          </p>
          <dl className="divide-y divide-ink-200 dark:divide-ink-800">
            <Field label="Lines at or past due">
              {priority.orderable_due_count} of {priority.reorder_due_count}
            </Field>
            <Field label="Highest due ratio">{priority.max_due_ratio.toFixed(2)}×</Field>
            <Field label="Typical order value">{priority.value_at_stake_display}</Field>
            <Field label="Reorders roughly every">
              {profile?.purchase_frequency_days ?? '–'} days
            </Field>
            {profile?.opportunity_note && (
              <Field label="Flagged opportunity">
                <Badge tone="amber">{profile.opportunity_kind}</Badge>
              </Field>
            )}
          </dl>
          {profile?.opportunity_note && (
            <p className="text-[12px] text-ink-500 dark:text-ink-400">
              {profile.opportunity_note}
            </p>
          )}
          {priority.warnings.map((warning) => (
            <p
              key={warning}
              className="flex items-start gap-2 rounded-md bg-amber-500/10 p-2 text-[12px] text-amber-700 dark:text-amber-300"
            >
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
              {warning}
            </p>
          ))}
        </>
      )}

      {data?.purchase_summary && data.purchase_summary.length > 0 && (
        <details className="group">
          <summary className="cursor-pointer text-[12px] font-medium text-ink-600 hover:text-ink-900 dark:text-ink-400 dark:hover:text-ink-200">
            What they buy ({data.purchase_summary.length} lines)
          </summary>
          <ul className="mt-2 space-y-1.5">
            {data.purchase_summary.slice(0, 6).map((line) => (
              <li key={line.sku_id} className="flex items-center justify-between gap-2">
                <span className="truncate text-[12px]">{line.product}</span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <span className="num text-[11px] text-ink-500">
                    {line.days_since_last_order}d · {line.due_ratio.toFixed(1)}×
                  </span>
                  <StockChip status={line.stock_status} units={line.available_stock_units} />
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-[11px] leading-relaxed text-ink-500 dark:text-ink-500">
            These are distributor billings, not shelf stock. The agent asks about
            sell-through rather than asserting it.
          </p>
        </details>
      )}

      <div className="flex items-center gap-2 pt-1">
        <Button
          variant="primary"
          disabled={retailer.do_not_call || starting || callOpen}
          onClick={() => onStart()}
          title={
            retailer.do_not_call
              ? 'Blocked: this retailer carries the do-not-call flag'
              : callOpen
                ? 'A call is already open'
                : undefined
          }
        >
          {starting ? 'Starting…' : callOpen ? 'Call in progress' : 'Start call'}
        </Button>
        {retailer.do_not_call && (
          <Button
            variant="danger"
            disabled={starting || callOpen}
            onClick={() =>
              onStart({
                overrideReason:
                  'Demonstrating the do-not-call override path; recorded in dnc_audit.',
              })
            }
            title="Calls anyway, with a reason recorded against the session"
          >
            Override with reason
          </Button>
        )}
      </div>
    </Panel>
  )
}
