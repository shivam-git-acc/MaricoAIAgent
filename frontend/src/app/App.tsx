/**
 * The telecaller console.
 *
 * Three columns, in the order the work happens: who to call and why, the call itself,
 * what the call is producing. The layout is dense and calm on purpose -- an operator
 * runs calls back to back, and the challenge is explicit that a pretty UI does not
 * compensate for a weak agent. So the UI's job here is to *expose* the agent: the
 * conversation state, the tool trace, the reason codes behind each suggestion, and the
 * order version that consent is bound to.
 *
 * Nothing in this tree computes a business figure. Every price, total, stock number,
 * score and read-back line comes from the backend.
 */

import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Activity, Check, Moon, Phone, Store, Sun } from 'lucide-react'
import { api } from '../shared/api/client'
import { Badge, Button } from '../shared/components/ui'
import { CallQueue } from '../features/retailer/CallQueue'
import { WhyNow } from '../features/retailer/WhyNow'
import { LiveCall } from '../features/conversation/LiveCall'
import { ToolTrace } from '../features/conversation/ToolTrace'
import { DraftOrderPanel } from '../features/cart/DraftOrder'
import { Recommendations } from '../features/recommendations/Recommendations'
import { OutcomeTabs } from '../features/ops/OutcomeTabs'
import { useCall } from '../features/conversation/useCall'
import type { RetailerListItem } from '../shared/api/types'

export default function App() {
  const [retailer, setRetailer] = useState<RetailerListItem | null>(null)
  const [dark, setDark] = useState(true)
  const call = useCall()

  const { data: health } = useQuery({
    queryKey: ['health'],
    queryFn: api.health,
    refetchInterval: 30_000,
  })

  // Quota is the one operational fact that can end a live demo mid-sentence, and the
  // free tier meters it per day per project -- not per key -- so it cannot be reset by
  // pasting a new one. Showing the running count makes the ceiling visible while there
  // is still room to act on it.
  const quota = health?.agent_quota?.length
    ? {
        rows: health.agent_quota,
        spent: health.agent_quota.reduce((total, row) => total + row.requests_this_process, 0),
        muted: health.agent_quota.filter((row) => row.muted),
      }
    : null

  const toggleTheme = () => {
    setDark(!dark)
    document.documentElement.classList.toggle('dark', !dark)
  }

  const session = call.session
  const callOpen =
    session != null && !['COMPLETED', 'ABANDONED', 'BLOCKED'].includes(session.status)

  // While a call is open the retailer's side may be answering from the shopkeeper
  // window, so this one cannot rely on its own turn responses alone: it re-reads the
  // call from the server. Skipped while a turn of its own is in flight, so a poll
  // never lands between a send and its reply.
  const { busy, refresh } = call
  useEffect(() => {
    if (!callOpen) return
    const timer = setInterval(() => {
      if (!busy) void refresh()
    }, 2000)
    return () => clearInterval(timer)
  }, [callOpen, busy, refresh])

  return (
    <div className="flex h-dvh flex-col gap-2 p-2">
      <header className="appbar">
        <h1 className="flex min-w-0 shrink-0 items-center gap-2.5">
          <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-teal-600 text-white shadow-sm dark:bg-teal-500">
            <Phone className="size-3.5" />
          </span>
          <span className="flex flex-col leading-none">
            <span className="text-[14px] font-semibold tracking-tight">
              Marico Telecaller
            </span>
            <span className="mt-0.5 text-[10px] uppercase tracking-[0.1em] text-ink-400">
              General Trade console
            </span>
          </span>
        </h1>

        <span className="flex min-w-0 flex-wrap items-center gap-1.5">
          <Badge
            tone={health?.status === 'ok' ? 'green' : 'red'}
            title={`Database ${health?.database ?? 'unknown'}`}
          >
            <Activity className="size-3" /> {health?.status ?? 'connecting'}
          </Badge>
          <Badge
            tone={health?.agent_provider === 'mock' ? 'neutral' : 'teal'}
            title={
              health?.agent_note ??
              'The agent provider behind AgentPort. The business layer is identical either way.'
            }
          >
            agent: {health?.agent_provider ?? '–'}
            {health?.agent_model ? ` · ${health.agent_model}` : ''}
          </Badge>
          {health?.data_as_of_date && (
            <Badge
              tone="neutral"
              title="The dataset's own today. Reorder-due and stock freshness are judged against this date, not the wall clock."
            >
              data as of {health.data_as_of_date}
            </Badge>
          )}
          {quota && (
            <Badge
              tone={quota.muted.length > 0 ? 'amber' : 'neutral'}
              title={
                `Requests sent per model since the API started.\n` +
                `The free tier's binding limit is a daily one, scoped per project ` +
                `per model, so a new key does not reset it.\n\n` +
                quota.rows
                  .map(
                    (row) =>
                      `${row.model}: ${row.requests_this_process}` +
                      (row.muted
                        ? ` — out of quota, retrying in ${Math.ceil(row.cooldown_seconds_left / 60)}m`
                        : ''),
                  )
                  .join('\n')
              }
            >
              {quota.spent} LLM {quota.spent === 1 ? 'call' : 'calls'}
              {quota.muted.length > 0 && ` · ${quota.muted.length} out of quota`}
            </Badge>
          )}
          {health?.agent_note && <Badge tone="amber">{health.agent_note}</Badge>}
        </span>

        <span className="ml-auto flex shrink-0 items-center gap-2">
          {session && (
            <>
              <ShopkeeperLink sessionId={session.session_id} />
              <Button
                variant="default"
                onClick={() => { void call.refresh() }}
                title="Re-read the transcript, trace and order from the server"
              >
                Refresh
              </Button>
              {callOpen ? (
                <Button variant="danger" onClick={() => { void call.end('ABANDONED') }}>
                  End call
                </Button>
              ) : (
                <Button variant="default" onClick={call.reset}>
                  Clear
                </Button>
              )}
            </>
          )}
          <Button variant="ghost" onClick={toggleTheme} title="Light or dark">
            {dark ? <Sun className="size-4" /> : <Moon className="size-4" />}
          </Button>
        </span>
      </header>

      <main className="grid min-h-0 flex-1 grid-cols-[minmax(240px,19rem)_minmax(0,1fr)_minmax(280px,23rem)] gap-2">
        <div className="flex min-h-0 flex-col gap-2">
          <CallQueue
            selectedId={retailer?.retailer_id ?? null}
            onSelect={(item) => {
              setRetailer(item)
              if (!callOpen) call.reset()
            }}
          />
          <WhyNow
            retailer={retailer}
            starting={call.busy && call.session == null}
            callOpen={callOpen}
            onStart={(options) => {
              if (!retailer) return
              void call.start(retailer.retailer_id, options)
            }}
          />
        </div>

        <div className="flex min-h-0 flex-col gap-2">
          <LiveCall call={call} />
          <div className="grid min-h-0 shrink-0 basis-[38%] grid-cols-2 gap-2">
            <ToolTrace events={call.trace} />
            <OutcomeTabs orderId={call.order?.order_id ?? session?.current_order_id ?? null} />
          </div>
        </div>

        <div className="flex min-h-0 flex-col gap-2">
          <DraftOrderPanel order={call.order} status={session?.status ?? null} />
          <Recommendations
            retailerId={retailer?.retailer_id ?? null}
            identityConfirmed={session?.identity_confirmed ?? false}
            status={session?.status ?? null}
          />
        </div>
      </main>
    </div>
  )
}

/** The link that puts the person answering the call in their own window.
 *
 *  Worth its place in the header: a demo where one person types both sides proves the
 *  agent works, not that the call does. Two windows let the retailer hear the read-back
 *  without seeing the stock figures behind it. */
function ShopkeeperLink({ sessionId }: { sessionId: string }) {
  const [copied, setCopied] = useState(false)
  const url = `${window.location.origin}/?shop=${sessionId}`

  return (
    <Button
      variant="default"
      title={`Open the retailer's side of this call: ${url}`}
      onClick={() => {
        window.open(url, '_blank', 'noopener')
        void navigator.clipboard?.writeText(url).then(
          () => {
            setCopied(true)
            setTimeout(() => setCopied(false), 1800)
          },
          () => undefined,
        )
      }}
    >
      {copied ? <Check className="size-4" /> : <Store className="size-4" />}
      {copied ? 'Link copied' : 'Shopkeeper view'}
    </Button>
  )
}
