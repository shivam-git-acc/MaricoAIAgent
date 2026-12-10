/**
 * Every tool the agent called, with its arguments and what came back.
 *
 * This is the most important panel in the console for judging the system rather than
 * the conversation. It is what makes a claim checkable: if the agent said "only 13
 * available", the trace shows the inventory call that returned 13. An agent with an
 * empty trace and a confident answer is hallucinating, and here that is visible.
 *
 * A failed call is not hidden. Refusals -- INSUFFICIENT_STOCK, AMBIGUOUS_PRODUCT,
 * TOOL_NOT_ALLOWED -- are the system working, and reading them in order is how the
 * business logic can be reviewed without a debugger.
 */

import { useState } from 'react'
import { ChevronRight, Database, Pencil } from 'lucide-react'
import clsx from 'clsx'
import { Badge, Empty, Panel } from '../../shared/components/ui'
import { clockTime } from '../../shared/format'
import type { TraceEvent } from '../../shared/api/types'

const WRITING = new Set([
  'confirm_retailer_identity', 'add_order_item', 'update_order_item', 'remove_order_item',
  'request_order_confirmation', 'submit_confirmed_order', 'schedule_callback',
  'create_escalation', 'record_market_insight', 'set_do_not_call', 'end_call',
])

function prettify(summary: string | null): string {
  if (!summary) return ''
  try {
    return JSON.stringify(JSON.parse(summary), null, 2)
  } catch {
    return summary
  }
}

export function ToolTrace({ events }: { events: TraceEvent[] }) {
  const [open, setOpen] = useState<string | null>(null)

  return (
    <Panel
      title={`MCP tool trace · ${events.length}`}
      right={
        <span className="text-[11px] font-normal normal-case tracking-normal text-ink-400">
          every claim's source
        </span>
      }
      className="min-h-0"
    >
      {events.length === 0 && <Empty>No tool has been called yet.</Empty>}
      <ol className="divide-y divide-ink-200 dark:divide-ink-800">
        {events.map((event) => {
          const expanded = open === event.event_id
          return (
            <li key={event.event_id}>
              <button
                onClick={() => setOpen(expanded ? null : event.event_id)}
                className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left hover:bg-ink-100 dark:hover:bg-ink-850"
              >
                <ChevronRight
                  className={clsx(
                    'size-3.5 shrink-0 text-ink-400 transition-transform',
                    expanded && 'rotate-90',
                  )}
                />
                {WRITING.has(event.tool_name) ? (
                  <Pencil className="size-3 shrink-0 text-amber-600 dark:text-amber-400" />
                ) : (
                  <Database className="size-3 shrink-0 text-ink-400" />
                )}
                <code className="truncate text-[12px] font-medium">{event.tool_name}</code>
                <span className="ml-auto flex shrink-0 items-center gap-1.5">
                  {event.latency_ms != null && (
                    <span className="num text-[11px] text-ink-400">{event.latency_ms}ms</span>
                  )}
                  {event.success ? (
                    <Badge tone="green">ok</Badge>
                  ) : (
                    <Badge tone="red" title={event.error_code ?? undefined}>
                      {event.error_code ?? 'error'}
                    </Badge>
                  )}
                </span>
              </button>
              {expanded && (
                <div className="space-y-2 bg-ink-100/60 px-3 py-2 dark:bg-ink-950/60">
                  <div>
                    <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-500">
                      Arguments · iteration {event.iteration} · {clockTime(event.created_at)}
                    </p>
                    <pre className="overflow-x-auto rounded bg-white p-2 text-[11px] leading-relaxed dark:bg-ink-900">
{JSON.stringify(event.arguments, null, 2)}
                    </pre>
                  </div>
                  <div>
                    <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-500">
                      Result
                    </p>
                    <pre className="max-h-56 overflow-auto rounded bg-white p-2 text-[11px] leading-relaxed dark:bg-ink-900">
{prettify(event.result_summary)}
                    </pre>
                  </div>
                </div>
              )}
            </li>
          )
        })}
      </ol>
    </Panel>
  )
}
