/**
 * What the calls produced.
 *
 * A call with no order is not a failed call, and this strip is where that shows: a
 * callback, an escalation or a market insight is a recorded outcome with the same
 * standing as an order. The OMS tab carries the structured record the downstream order
 * management system would consume, copyable as it stands.
 */

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, ClipboardCopy } from 'lucide-react'
import clsx from 'clsx'
import { api } from '../../shared/api/client'
import { Badge, Empty, Panel, Spinner } from '../../shared/components/ui'
import { clockTime, titleCase } from '../../shared/format'

type Tab = 'oms' | 'callbacks' | 'escalations' | 'insights' | 'tools'

const TABS: { id: Tab; label: string }[] = [
  { id: 'oms', label: 'OMS record' },
  { id: 'callbacks', label: 'Callbacks' },
  { id: 'escalations', label: 'Escalations' },
  { id: 'insights', label: 'Market insights' },
  { id: 'tools', label: 'Agent tools' },
]

export function OutcomeTabs({ orderId }: { orderId: string | null }) {
  const [tab, setTab] = useState<Tab>('oms')

  return (
    <Panel
      title={
        <nav className="flex gap-1">
          {TABS.map((item) => (
            <button
              key={item.id}
              onClick={() => setTab(item.id)}
              className={clsx(
                'rounded px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wider transition-colors',
                tab === item.id
                  ? 'bg-teal-500/15 text-teal-700 dark:text-teal-300'
                  : 'text-ink-500 hover:text-ink-800 dark:hover:text-ink-200',
              )}
            >
              {item.label}
            </button>
          ))}
        </nav>
      }
      className="min-h-0"
    >
      {tab === 'oms' && <OmsRecord orderId={orderId} />}
      {tab === 'callbacks' && <Callbacks />}
      {tab === 'escalations' && <Escalations />}
      {tab === 'insights' && <Insights />}
      {tab === 'tools' && <Tools />}
    </Panel>
  )
}

function OmsRecord({ orderId }: { orderId: string | null }) {
  const [copied, setCopied] = useState(false)
  const { data, isLoading, error } = useQuery({
    queryKey: ['oms', orderId],
    queryFn: () => api.omsRecord(orderId!),
    enabled: orderId != null,
    staleTime: 0,
  })

  if (orderId == null) return <Empty>No order on this call yet.</Empty>
  if (isLoading) return <Spinner />
  if (error != null) {
    return <Empty>The record is produced once the order is submitted.</Empty>
  }

  const json = JSON.stringify(data, null, 2)
  return (
    <div className="relative">
      <button
        onClick={() => {
          void navigator.clipboard.writeText(json)
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        }}
        className="absolute right-2 top-2 flex items-center gap-1 rounded bg-white/90 px-1.5 py-0.5 text-[11px] text-ink-600 shadow-sm dark:bg-ink-850/90 dark:text-ink-300"
      >
        {copied ? <Check className="size-3" /> : <ClipboardCopy className="size-3" />}
        {copied ? 'copied' : 'copy'}
      </button>
      <pre className="overflow-auto p-3 text-[11px] leading-relaxed">{json}</pre>
    </div>
  )
}

function Callbacks() {
  const { data, isLoading } = useQuery({ queryKey: ['callbacks'], queryFn: api.callbacks, staleTime: 0 })
  if (isLoading) return <Spinner />
  if (!data?.items.length) return <Empty>No callback has been scheduled.</Empty>
  return (
    <ul className="divide-y divide-ink-200 dark:divide-ink-800">
      {data.items.map((item) => (
        <li key={item.callback_id} className="px-3 py-2">
          <div className="flex items-baseline justify-between gap-2">
            <span className="num text-[12px] font-medium">{item.retailer_id}</span>
            <Badge tone="teal">{item.status.toLowerCase()}</Badge>
          </div>
          <p className="text-[12px] text-ink-600 dark:text-ink-400">
            {item.scheduled_for
              ? new Date(item.scheduled_for).toLocaleString()
              : item.requested_time_text ?? 'time not stated'}
          </p>
          {item.note && <p className="mt-0.5 text-[11px] text-ink-500">{item.note}</p>}
        </li>
      ))}
    </ul>
  )
}

function Escalations() {
  const { data, isLoading } = useQuery({ queryKey: ['escalations'], queryFn: api.escalations, staleTime: 0 })
  if (isLoading) return <Spinner />
  if (!data?.items.length) return <Empty>Nothing escalated.</Empty>
  return (
    <ul className="divide-y divide-ink-200 dark:divide-ink-800">
      {data.items.map((item) => (
        <li key={item.escalation_id} className="px-3 py-2">
          <div className="flex items-baseline justify-between gap-2">
            <span className="num text-[12px] font-medium">{item.retailer_id}</span>
            <Badge tone="red">{titleCase(item.reason)}</Badge>
          </div>
          <p className="mt-0.5 text-[12px] text-ink-600 dark:text-ink-400">{item.summary}</p>
          <p className="mt-0.5 text-[10px] text-ink-400">
            {item.status.toLowerCase()} · {clockTime(item.created_at)}
          </p>
        </li>
      ))}
    </ul>
  )
}

function Insights() {
  const { data, isLoading } = useQuery({ queryKey: ['insights'], queryFn: api.insights, staleTime: 0 })
  if (isLoading) return <Spinner />
  if (!data?.items.length) {
    return (
      <Empty>
        Nothing recorded yet. A stocked-up retailer who mentions a competitor's scheme is
        still a useful call.
      </Empty>
    )
  }
  return (
    <ul className="divide-y divide-ink-200 dark:divide-ink-800">
      {data.items.map((item) => (
        <li key={item.insight_id} className="px-3 py-2">
          <div className="flex items-baseline justify-between gap-2">
            <span className="num text-[12px] font-medium">{item.retailer_id}</span>
            <Badge tone="violet">{titleCase(item.category)}</Badge>
          </div>
          <p className="mt-0.5 text-[12px] text-ink-600 dark:text-ink-400">{item.note}</p>
          {item.mentioned_brands.length > 0 && (
            <p className="mt-0.5 flex flex-wrap gap-1">
              {item.mentioned_brands.map((brand) => (
                <code key={brand} className="rounded bg-ink-200/70 px-1 text-[10px] dark:bg-ink-800">
                  {brand}
                </code>
              ))}
            </p>
          )}
        </li>
      ))}
    </ul>
  )
}

function Tools() {
  const { data, isLoading } = useQuery({ queryKey: ['tools'], queryFn: api.tools })
  if (isLoading) return <Spinner />
  return (
    <>
      <p className="px-3 pt-2 text-[11px] leading-relaxed text-ink-500 dark:text-ink-400">
        The agent's entire capability surface: {data?.count ?? 0} allowlisted tools. There
        is no SQL, shell, filesystem or generic HTTP tool, no tool that sets a price, and
        no tool that confirms an order on the retailer's behalf.
      </p>
      <ul className="mt-1 divide-y divide-ink-200 dark:divide-ink-800">
        {(data?.tools ?? []).map((tool) => (
          <li key={tool.name} className="px-3 py-1.5">
            <div className="flex items-baseline justify-between gap-2">
              <code className="text-[12px] font-medium">{tool.name}</code>
              <span className="flex shrink-0 gap-1">
                {tool.writes && <Badge tone="amber">writes</Badge>}
                {tool.requires_identity && <Badge tone="neutral">needs identity</Badge>}
              </span>
            </div>
            <p className="mt-0.5 text-[11px] leading-relaxed text-ink-500 dark:text-ink-400">
              {tool.description}
            </p>
          </li>
        ))}
      </ul>
    </>
  )
}
