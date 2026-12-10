/**
 * Who to call, and why them now.
 *
 * The queue is not a list of names: it is the "when to call" half of the business case,
 * made visible. Each row carries the language the call will be in, the retailer's own
 * preferred window, and a do-not-call badge that disables the call outright. Selecting
 * a retailer loads the server's own priority explanation -- the console does not rank
 * anyone itself.
 */

import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { PhoneOff, Search } from 'lucide-react'
import clsx from 'clsx'
import { api } from '../../shared/api/client'
import { Badge, Empty, Panel, Skeleton } from '../../shared/components/ui'
import type { RetailerListItem } from '../../shared/api/types'

export function CallQueue({
  selectedId,
  onSelect,
}: {
  selectedId: string | null
  onSelect: (retailer: RetailerListItem) => void
}) {
  const [query, setQuery] = useState('')
  const [hideDnc, setHideDnc] = useState(false)

  const { data, isLoading, error } = useQuery({
    queryKey: ['retailers'],
    queryFn: () => api.retailers({ limit: 200 }),
  })

  const rows = useMemo(() => {
    const items = data?.items ?? []
    const needle = query.trim().toLowerCase()
    return items.filter((item) => {
      if (hideDnc && item.do_not_call) return false
      if (!needle) return true
      return (
        item.name.toLowerCase().includes(needle) ||
        item.retailer_id.toLowerCase().includes(needle) ||
        item.city.toLowerCase().includes(needle) ||
        item.preferred_language.toLowerCase().includes(needle)
      )
    })
  }, [data, query, hideDnc])

  const dncCount = (data?.items ?? []).filter((item) => item.do_not_call).length

  return (
    <Panel
      title={`Call queue${data ? ` · ${rows.length} of ${data.total}` : ''}`}
      right={
        dncCount > 0 ? (
          <Badge tone="red" title="Retailers carrying the do-not-call flag">
            <PhoneOff className="size-3" /> {dncCount} DNC
          </Badge>
        ) : null
      }
      className="h-full"
      bodyClassName="flex flex-col"
    >
      <div className="sticky top-0 z-10 space-y-2 border-b border-ink-200 bg-white/95 p-2 backdrop-blur dark:border-ink-800 dark:bg-ink-900/95">
        <label className="relative block">
          <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-ink-400" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Name, city, language or ID"
            className="w-full rounded-md border border-ink-300 bg-white py-1.5 pl-7 pr-2 text-[13px] placeholder:text-ink-400 dark:border-ink-700 dark:bg-ink-850"
          />
        </label>
        <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-ink-500 dark:text-ink-400">
          <input
            type="checkbox"
            checked={hideDnc}
            onChange={(event) => setHideDnc(event.target.checked)}
            className="accent-teal-600"
          />
          Hide do-not-call retailers
        </label>
      </div>

      {isLoading && <Skeleton rows={8} />}
      {error != null && (
        <Empty>
          The backend did not answer. Start it with
          <code className="mx-1 rounded bg-ink-200 px-1 dark:bg-ink-800">uvicorn app.main:app</code>
          and reload.
        </Empty>
      )}
      {!isLoading && rows.length === 0 && <Empty>No retailer matches that.</Empty>}

      <ul className="divide-y divide-ink-200 dark:divide-ink-800">
        {rows.map((item) => (
          <li key={item.retailer_id}>
            <button
              onClick={() => onSelect(item)}
              className={clsx(
                'w-full px-3 py-2.5 text-left transition-colors',
                'hover:bg-ink-100 dark:hover:bg-ink-850',
                selectedId === item.retailer_id && 'row-selected',
              )}
            >
              <div className="flex items-baseline justify-between gap-2">
                <span className="truncate text-[13.5px] font-medium tracking-tight">{item.name}</span>
                {item.do_not_call ? (
                  <Badge tone="red">
                    <PhoneOff className="size-3" /> DNC
                  </Badge>
                ) : (
                  <span className="num shrink-0 text-[11px] text-ink-400">
                    {item.retailer_id}
                  </span>
                )}
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-ink-500 dark:text-ink-400">
                <span>{item.city}</span>
                <span className="text-ink-300 dark:text-ink-700">·</span>
                <span>{item.preferred_language}</span>
                <span className="text-ink-300 dark:text-ink-700">·</span>
                <span>{item.distributor_id}</span>
                {item.preferred_calling_window && (
                  <>
                    <span className="text-ink-300 dark:text-ink-700">·</span>
                    <span className="num">{item.preferred_calling_window}</span>
                  </>
                )}
              </div>
            </button>
          </li>
        ))}
      </ul>
    </Panel>
  )
}
