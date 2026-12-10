/**
 * The shopkeeper's handset.
 *
 * A deliberately plain, single-column view for the person answering the call. It shows
 * what a retailer on a phone would have: who is calling, what was said, and a way to
 * answer. It shows none of what the console shows -- no stock numbers, no
 * recommendation scores, no tool trace, no order version -- because a retailer cannot
 * see those, and a demo where the person answering can read the agent's inventory data
 * is not testing the conversation.
 *
 * The one thing it does share with the console is the mic: speech recognition runs in
 * the call's *active* language, so answering in Hindi works the way the real thing
 * would.
 */

import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Mic, MicOff, PhoneCall, PhoneOff, Send, Volume2, VolumeX } from 'lucide-react'
import clsx from 'clsx'
import { api } from '../../shared/api/client'
import { Button, Spinner, Thinking } from '../../shared/components/ui'
import { clockTime } from '../../shared/format'
import { useVoice } from '../voice/useVoice'
import { useRetailerLine } from './useRetailerLine'

/** Taken from the URL: ?shop=<session id>. Empty means "ask for one". */
function sessionIdFromUrl(): string {
  const value = new URLSearchParams(window.location.search).get('shop')
  return value && value !== 'true' ? value : ''
}

export default function ShopkeeperView() {
  const [sessionId, setSessionId] = useState(sessionIdFromUrl)
  const [draft, setDraft] = useState('')
  const [handsFree, setHandsFree] = useState(false)
  const [autoSpeak, setAutoSpeak] = useState(true)
  const bottom = useRef<HTMLDivElement>(null)
  const spoken = useRef<string | null>(null)

  const line = useRetailerLine(sessionId || null)
  const language = line.session?.active_language ?? 'Hindi'

  const voice = useVoice({
    language,
    onFinal: (text) => { void line.say(text) },
  })

  // The shop's own identity. A shopkeeper knows which shop they are; the agent still
  // has to establish it over the phone, which is the point of the first exchange.
  const { data: retailers } = useQuery({
    queryKey: ['retailers', 'all'],
    queryFn: () => api.retailers({ limit: 200 }),
    enabled: line.session != null,
  })
  const shop = retailers?.items.find(
    (item) => item.retailer_id === line.session?.retailer_id,
  )

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [line.messages.length, line.pending, voice.interim])

  // Say the caller's latest line out loud, once. On this side of the call that is not
  // a convenience: hearing the read-back is how a retailer knows what they agreed to.
  const latest = line.messages[line.messages.length - 1]
  useEffect(() => {
    if (!autoSpeak || !latest || latest.speaker !== 'agent') return
    if (spoken.current === latest.message_id) return
    spoken.current = latest.message_id
    voice.speak(latest.text)
  }, [latest, autoSpeak]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!handsFree || line.waiting || voice.speaking || voice.listening) return
    if (!line.session || terminalStatus(line.session.status)) return
    const timer = setTimeout(() => voice.listen(), 350)
    return () => clearTimeout(timer)
  }, [handsFree, line.waiting, voice.speaking, voice.listening, line.session?.status]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!sessionId) {
    return <JoinPrompt onJoin={setSessionId} />
  }

  if (line.loading) {
    return (
      <div className="grid h-dvh place-items-center">
        <Spinner label="Picking up…" />
      </div>
    )
  }

  if (!line.session) {
    return (
      <JoinPrompt
        onJoin={setSessionId}
        problem={
          line.error?.code === 'SESSION_NOT_FOUND'
            ? `There is no call ${sessionId}. Start one in the console first.`
            : line.error?.message
        }
      />
    )
  }

  const session = line.session
  const over = terminalStatus(session.status)

  const submit = () => {
    const text = draft.trim()
    if (!text) return
    setDraft('')
    void line.say(text)
  }

  return (
    <div className="mx-auto flex h-dvh max-w-2xl flex-col gap-2 p-3">
      <header className="flex shrink-0 items-center gap-3 rounded-lg border border-ink-200 bg-white px-3 py-2 dark:border-ink-800 dark:bg-ink-900">
        <span
          className={clsx(
            'grid size-9 shrink-0 place-items-center rounded-full',
            over ? 'bg-ink-200 dark:bg-ink-800' : 'bg-teal-600/15 text-teal-700 dark:text-teal-300',
          )}
        >
          {over ? <PhoneOff className="size-4" /> : <PhoneCall className="size-4" />}
        </span>
        <span className="min-w-0">
          <p className="truncate text-[14px] font-semibold">
            {over ? 'Call ended' : 'Marico distributor desk'}
          </p>
          <p className="truncate text-[11.5px] text-ink-500 dark:text-ink-400">
            {shop
              ? `You are answering as ${shop.name}, ${shop.city}`
              : `You are answering as ${session.retailer_id}`}
            {' · '}
            <span title="The language the caller is speaking right now. The microphone follows it.">
              {language}
            </span>
          </p>
        </span>
      </header>

      <div className="flex min-h-0 flex-1 flex-col overflow-auto rounded-lg border border-ink-200 bg-white p-3 dark:border-ink-800 dark:bg-ink-900">
        <div className="flex-1 space-y-2">
          {line.messages.length === 0 && (
            <p className="text-[12.5px] text-ink-500">The line is open. Nobody has spoken yet.</p>
          )}

          {line.messages
            .filter((message) => message.speaker !== 'system' && message.text?.trim())
            .map((message) => (
              <div
                key={message.message_id}
                className={clsx(
                  'flex',
                  message.speaker === 'agent' ? 'justify-start' : 'justify-end',
                )}
              >
                <div
                  className={clsx(
                    'max-w-[80%] rounded-2xl px-3.5 py-2 text-[14px] leading-relaxed',
                    message.speaker === 'agent'
                      ? 'bg-ink-100 text-ink-900 dark:bg-ink-850 dark:text-ink-100'
                      : 'bg-teal-600 text-white',
                  )}
                >
                  <p className="whitespace-pre-wrap">{message.text}</p>
                  <p
                    className={clsx(
                      'mt-1 text-[10px]',
                      message.speaker === 'agent' ? 'text-ink-400' : 'text-teal-100/80',
                    )}
                  >
                    {message.speaker === 'agent' ? 'Caller' : 'You'} ·{' '}
                    {clockTime(message.created_at)}
                  </p>
                </div>
              </div>
            ))}

          {line.pending && (
            <div className="flex justify-end">
              <p className="max-w-[80%] rounded-2xl bg-teal-600/60 px-3.5 py-2 text-[14px] text-white">
                {line.pending}
              </p>
            </div>
          )}

          {voice.interim && !line.pending && (
            <div className="flex justify-end">
              <p className="max-w-[80%] rounded-2xl border border-dashed border-teal-500/60 px-3.5 py-2 text-[14px] italic text-ink-500 dark:text-ink-400">
                {voice.interim}
              </p>
            </div>
          )}

          {line.waiting && <Thinking />}

          {line.error && line.error.code !== 'SESSION_NOT_FOUND' && (
            <p className="rounded-md bg-amber-500/10 p-2 text-[12px] text-amber-700 dark:text-amber-300">
              {line.error.message}
              <button onClick={line.dismissError} className="ml-2 underline">dismiss</button>
            </p>
          )}
        </div>
        <div ref={bottom} />
      </div>

      <div className="shrink-0 space-y-2 rounded-lg border border-ink-200 bg-white p-2 dark:border-ink-800 dark:bg-ink-900">
        {voice.error && (
          <p className="flex items-center justify-between gap-2 rounded bg-amber-500/10 px-2 py-1 text-[12px] text-amber-700 dark:text-amber-300">
            {voice.error}
            <button onClick={voice.clearError} className="underline">dismiss</button>
          </p>
        )}
        {!voice.supported && !over && (
          <p className="rounded bg-ink-200/60 px-2 py-1 text-[11px] text-ink-600 dark:bg-ink-850 dark:text-ink-400">
            {voice.tag === null
              ? `This browser has no speech recognition for ${language}. Type your answer instead.`
              : 'Speech recognition needs Chrome. Typing works everywhere.'}
          </p>
        )}

        <div className="flex items-end gap-2">
          <Button
            variant={voice.listening ? 'danger' : 'default'}
            disabled={over || line.waiting || !voice.supported}
            onClick={() => (voice.listening ? voice.stop() : voice.listen())}
          >
            {voice.listening ? <MicOff className="size-4" /> : <Mic className="size-4" />}
            {voice.listening ? 'Listening' : 'Speak'}
          </Button>

          <textarea
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                submit()
              }
            }}
            rows={1}
            disabled={over}
            placeholder={over ? 'The call is over.' : 'Answer the caller…'}
            className="min-h-[38px] flex-1 resize-y rounded-md border border-ink-300 bg-white px-2 py-2 text-[14px] placeholder:text-ink-400 disabled:opacity-60 dark:border-ink-700 dark:bg-ink-850"
          />

          <Button
            variant="primary"
            disabled={over || line.waiting || !draft.trim()}
            onClick={submit}
          >
            <Send className="size-4" /> Say
          </Button>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px] text-ink-500 dark:text-ink-400">
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              checked={handsFree}
              disabled={!voice.supported}
              onChange={(event) => setHandsFree(event.target.checked)}
              className="accent-teal-600"
            />
            Hands-free
          </label>
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              checked={autoSpeak}
              onChange={(event) => setAutoSpeak(event.target.checked)}
              className="accent-teal-600"
            />
            Hear the caller
          </label>
          {voice.speaking ? (
            <button onClick={voice.hush} className="flex items-center gap-1 underline">
              <VolumeX className="size-3" /> stop
            </button>
          ) : (
            <span className="flex items-center gap-1">
              <Volume2 className="size-3" /> {voice.tag ?? 'no voice'}
            </span>
          )}
          <code className="num ml-auto text-[10px] text-ink-400">{session.session_id}</code>
        </div>
      </div>
    </div>
  )
}

function terminalStatus(status: string): boolean {
  return ['COMPLETED', 'ABANDONED', 'BLOCKED'].includes(status)
}

function JoinPrompt({
  onJoin,
  problem,
}: {
  onJoin: (sessionId: string) => void
  problem?: string
}) {
  const [value, setValue] = useState('')
  return (
    <div className="grid h-dvh place-items-center p-6">
      <div className="w-full max-w-md space-y-3 rounded-lg border border-ink-200 bg-white p-4 dark:border-ink-800 dark:bg-ink-900">
        <h1 className="flex items-center gap-2 text-[15px] font-semibold">
          <PhoneCall className="size-4 text-teal-600 dark:text-teal-400" />
          Answer a call
        </h1>
        <p className="text-[12.5px] text-ink-500 dark:text-ink-400">
          Start a call in the telecaller console, then open the shopkeeper link it
          shows. Or paste the call's id here.
        </p>
        {problem && (
          <p className="rounded-md bg-amber-500/10 p-2 text-[12px] text-amber-700 dark:text-amber-300">
            {problem}
          </p>
        )}
        <div className="flex gap-2">
          <input
            value={value}
            onChange={(event) => setValue(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && value.trim()) onJoin(value.trim())
            }}
            placeholder="sess_…"
            className="num min-h-[36px] flex-1 rounded-md border border-ink-300 bg-white px-2 text-[13px] dark:border-ink-700 dark:bg-ink-850"
          />
          <Button
            variant="primary"
            disabled={!value.trim()}
            onClick={() => onJoin(value.trim())}
          >
            Pick up
          </Button>
        </div>
        <p className="text-[11.5px] text-ink-500 dark:text-ink-400">
          <a href="/" className="underline">Open the telecaller console instead</a>
        </p>
      </div>
    </div>
  )
}
