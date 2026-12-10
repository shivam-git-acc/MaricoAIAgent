/**
 * The call itself: transcript, microphone, and the state the agent is in.
 *
 * The transcript is the record, so nothing is rendered here that the backend did not
 * say. Interim speech is shown separately and in a muted style, because a partial
 * transcript is a guess and must not look like something the retailer said.
 */

import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Globe, Mic, MicOff, Phone, Send, Store, Volume2, VolumeX } from 'lucide-react'
import clsx from 'clsx'
import { Badge, Button, Empty, Panel, Thinking } from '../../shared/components/ui'
import { clockTime } from '../../shared/format'
import { StatePill } from './StatePill'
import { useVoice } from '../voice/useVoice'
import type { Call } from './useCall'
import type { Message } from '../../shared/api/types'

const LANGUAGES = [
  'Hindi', 'English', 'Tamil', 'Telugu', 'Marathi', 'Gujarati',
  'Kannada', 'Bengali', 'Malayalam', 'Odia', 'Assamese',
]

export function LiveCall({ call }: { call: Call }) {
  const [draft, setDraft] = useState('')
  const [handsFree, setHandsFree] = useState(false)
  const [autoSpeak, setAutoSpeak] = useState(true)
  const bottom = useRef<HTMLDivElement>(null)

  const language = call.session?.active_language ?? 'Hindi'
  const spoken = useRef<string | null>(null)

  const voice = useVoice({
    language,
    onFinal: (text) => { void call.say(text) },
  })

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [call.messages.length, voice.interim, call.busy])


  // Read the agent's latest line aloud, once. Keyed on the message id so a re-render
  // never repeats a line the retailer has already heard.
  const latest = call.messages[call.messages.length - 1]
  useEffect(() => {
    if (!autoSpeak || !latest || latest.speaker !== 'agent') return
    if (spoken.current === latest.message_id) return
    spoken.current = latest.message_id
    voice.speak(latest.text)
  }, [latest, autoSpeak]) // eslint-disable-line react-hooks/exhaustive-deps

  // Hands-free: reopen the microphone once the agent has finished speaking.
  useEffect(() => {
    if (!handsFree || call.busy || voice.speaking || voice.listening) return
    if (!call.session || call.session.status === 'COMPLETED') return
    const timer = setTimeout(() => voice.listen(), 350)
    return () => clearTimeout(timer)
  }, [handsFree, call.busy, voice.speaking, voice.listening, call.session?.status]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!call.session) {
    return (
      <Panel title="Live call" className="min-h-0 flex-1">
        <Empty>
          No call is open. Choose a retailer and start one — the agent opens in their
          preferred language.
        </Empty>
      </Panel>
    )
  }

  const session = call.session
  const terminal = ['COMPLETED', 'ABANDONED', 'BLOCKED'].includes(session.status)

  const submit = () => {
    const text = draft.trim()
    if (!text) return
    setDraft('')
    void call.say(text)
  }

  return (
    <Panel
      title={
        <span className="flex items-center gap-2">
          {!terminal && (
            // Breathing while the line is open, still once it is closed. Someone
            // glancing at the screen from across a desk can tell which it is.
            <span className="pulse relative inline-flex size-1.5 rounded-full bg-teal-500 text-teal-500" />
          )}
          Live call
          <code className="num text-[11px] font-normal normal-case tracking-normal text-ink-400">
            {session.session_id}
          </code>
        </span>
      }
      right={
        <span className="flex items-center gap-1.5">
          {call.lastTurn?.consent_signal && call.lastTurn.consent_signal !== 'NONE' && (
            <Badge
              tone={
                call.lastTurn.consent_signal === 'AFFIRMED' ? 'green'
                  : call.lastTurn.consent_signal === 'REFUSED' ? 'red' : 'amber'
              }
              title="How the retailer's own words were read, server-side"
            >
              consent: {call.lastTurn.consent_signal.toLowerCase()}
            </Badge>
          )}
          <LanguageChip
            active={session.active_language}
            preferred={session.preferred_language}
            switched={call.lastTurn?.language_switched ?? false}
            disabled={terminal || call.busy}
            onPick={(next) => { void call.say(`Please speak in ${next}`, next) }}
          />
          <StatePill status={session.status} />
        </span>
      }
      className="min-h-0 flex-1"
      bodyClassName="flex flex-col"
    >
      <div className="flex-1 space-y-3 overflow-auto p-3">
        {!session.identity_confirmed && (
          <p className="rounded-md bg-amber-500/10 p-2 text-[12px] text-amber-700 dark:text-amber-300">
            Identity is not confirmed. Purchase history, brands and past orders are
            withheld from the agent until the person says they are from this outlet.
          </p>
        )}

        {call.messages.filter((message) => message.text?.trim()).map((message) => (
          <div
            key={message.message_id}
            className={clsx(
              'rise flex items-end gap-2',
              message.speaker === 'agent' ? 'justify-start' : 'flex-row-reverse',
            )}
          >
            {/* Who is speaking, readable without reading. On a call being watched by
                a room, the alternation of the two marks is what makes the transcript
                legible from a distance. */}
            <span
              className={clsx(
                'mb-4 grid size-6 shrink-0 place-items-center rounded-full text-[10px] font-semibold',
                message.speaker === 'agent'
                  ? 'bg-teal-600 text-white dark:bg-teal-500'
                  : 'bg-ink-200 text-ink-600 dark:bg-ink-800 dark:text-ink-300',
              )}
              aria-hidden
            >
              {message.speaker === 'agent' ? <Phone className="size-3" /> : <Store className="size-3" />}
            </span>
            <div
              className={clsx(
                'max-w-[76%] rounded-2xl px-3.5 py-2.5 text-[13.5px] leading-[1.65]',
                // A squared corner on the speaker's side, so the two voices are
                // distinguishable at a glance without reading the label under each.
                message.speaker === 'agent' ? 'rounded-bl-md' : 'rounded-br-md',
                message.speaker === 'agent'
                  ? 'bg-ink-100 text-ink-900 ring-1 ring-ink-200/70 dark:bg-ink-850 dark:text-ink-100 dark:ring-ink-800'
                  : 'bg-teal-600 text-white shadow-sm',
              )}
            >
              <p className="whitespace-pre-wrap">{message.text}</p>
              <p
                className={clsx(
                  'mt-1 text-[10px]',
                  message.speaker === 'agent' ? 'text-ink-400' : 'text-teal-100/80',
                )}
              >
                {message.speaker === 'agent' ? 'Agent' : 'Retailer'} ·{' '}
                {clockTime(message.created_at)}
                {message.language ? ` · ${message.language}` : ''}
                {message.speaker === 'agent' && author(message) && (
                  <span title={authorTitle(message)}> · {author(message)}</span>
                )}
              </p>
            </div>
          </div>
        ))}

        {voice.interim && (
          <div className="flex justify-end">
            <p className="max-w-[78%] rounded-lg border border-dashed border-teal-500/60 px-3 py-2 text-[13px] italic text-ink-500 dark:text-ink-400">
              {voice.interim}
            </p>
          </div>
        )}

        {call.busy && <Thinking />}

        {call.lastTurn?.hit_iteration_limit && (
          <p className="flex items-start gap-2 rounded-md bg-red-500/10 p-2 text-[12px] text-red-700 dark:text-red-300">
            <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
            The agent hit its tool-iteration limit on that turn and said so rather than
            inventing an answer.
          </p>
        )}

        {call.lastTurn?.status_refusal && (
          <p className="rounded-md bg-red-500/10 p-2 text-[12px] text-red-700 dark:text-red-300">
            The state machine refused the agent's proposed state change:{' '}
            {call.lastTurn.status_refusal}
          </p>
        )}

        {call.error && (
          <p className="flex items-start gap-2 rounded-md bg-red-500/10 p-2 text-[12px] text-red-700 dark:text-red-300">
            <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
            <span>
              <code className="font-semibold">{call.error.code}</code> — {call.error.message}
              <button onClick={call.dismissError} className="ml-2 underline">
                dismiss
              </button>
            </span>
          </p>
        )}

        <div ref={bottom} />
      </div>

      <div className="space-y-2 border-t border-ink-200 p-2 dark:border-ink-800">
        {voice.error && (
          <p className="flex items-center justify-between gap-2 rounded bg-amber-500/10 px-2 py-1 text-[12px] text-amber-700 dark:text-amber-300">
            {voice.error}
            <button onClick={voice.clearError} className="underline">dismiss</button>
          </p>
        )}
        {!voice.supported && (
          <p className="rounded bg-ink-200/60 px-2 py-1 text-[11px] text-ink-600 dark:bg-ink-850 dark:text-ink-400">
            {voice.tag === null
              ? `No browser speech recognition exists for ${language} — this is the gap the server-side SpeechPort is there to close. Type instead.`
              : 'This browser has no speech recognition. Chrome does; typing works everywhere.'}
          </p>
        )}

        <div className="flex items-end gap-2">
          <Button
            variant={voice.listening ? 'danger' : 'default'}
            disabled={terminal || call.busy || !voice.supported}
            onClick={() => (voice.listening ? voice.stop() : voice.listen())}
            title={voice.listening ? 'Stop listening' : 'Push to talk'}
          >
            {voice.listening ? <MicOff className="size-4" /> : <Mic className="size-4" />}
            {voice.listening ? 'Listening' : 'Talk'}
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
            disabled={terminal}
            placeholder={terminal ? 'This call is closed.' : 'Type what the retailer says…'}
            className="min-h-[36px] flex-1 resize-y rounded-md border border-ink-300 bg-white px-2 py-1.5 text-[13px] placeholder:text-ink-400 disabled:opacity-60 dark:border-ink-700 dark:bg-ink-850"
          />

          <Button variant="primary" disabled={terminal || call.busy || !draft.trim()} onClick={submit}>
            <Send className="size-4" /> Send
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
            Speak replies
          </label>
          {voice.speaking ? (
            <button onClick={voice.hush} className="flex items-center gap-1 underline">
              <VolumeX className="size-3" /> stop speaking
            </button>
          ) : (
            <span
              className="flex items-center gap-1"
              /* The voice's own name, not just the language tag. A browser that falls
                 back to its default can read Hindi in a Chinese voice, and the only
                 way to see that had been to listen to it. */
              title={voice.voiceName ? `Voice: ${voice.voiceName}` : undefined}
            >
              <Volume2 className="size-3" />
              {voice.tag ?? 'no voice'}
              {voice.voiceName && (
                <span className="truncate text-ink-400"> · {voice.voiceName}</span>
              )}
            </span>
          )}
          <span className="ml-auto">
            {call.lastTurn ? `${call.lastTurn.iterations} tool iteration(s) last turn` : ''}
          </span>
        </div>
      </div>
    </Panel>
  )
}

/** Which agent produced a line.
 *
 *  Worth a word on every agent bubble: a call is answered turn by turn, and when the
 *  model fails the deterministic agent takes that one turn. The two do not sound
 *  alike, so a transcript that does not say which spoke cannot be read honestly. */
function author(message: Message): string | null {
  const meta = message.metadata
  if (!meta?.provider) return null
  if (meta.fallback) return `${meta.fallback} fallback`
  return meta.provider
}

function authorTitle(message: Message): string {
  const meta = message.metadata ?? {}
  if (meta.fallback) {
    return (
      `${meta.provider ?? 'the model'} did not answer this turn ` +
      `(${meta.fallback_reason ?? 'unknown'}), so the deterministic agent said this.`
    )
  }
  return `Produced by ${meta.provider}${meta.model ? ` (${meta.model})` : ''}.`
}

function LanguageChip({
  active,
  preferred,
  switched,
  disabled,
  onPick,
}: {
  active: string
  preferred: string
  switched: boolean
  disabled: boolean
  onPick: (language: string) => void
}) {
  const [open, setOpen] = useState(false)
  return (
    <span className="relative">
      <button
        disabled={disabled}
        onClick={() => setOpen(!open)}
        title={
          active === preferred
            ? `Speaking the retailer's preferred language (${preferred})`
            : `Switched from ${preferred} mid-call; the cart and state are unchanged`
        }
        className={clsx(
          'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium',
          switched || active !== preferred
            ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
            : 'bg-ink-200/70 text-ink-700 dark:bg-ink-800 dark:text-ink-300',
          'disabled:opacity-50',
        )}
      >
        <Globe className="size-3" />
        {active}
        {active !== preferred && <span className="opacity-70">← {preferred}</span>}
      </button>
      {open && (
        <ul className="absolute right-0 z-20 mt-1 max-h-60 w-40 overflow-auto rounded-md border border-ink-200 bg-white py-1 shadow-lg dark:border-ink-700 dark:bg-ink-850">
          {LANGUAGES.map((option) => (
            <li key={option}>
              <button
                onClick={() => { setOpen(false); onPick(option) }}
                className="block w-full px-2 py-1 text-left text-[12px] hover:bg-ink-100 dark:hover:bg-ink-800"
              >
                {option}
                {option === preferred && (
                  <span className="ml-1 text-[10px] text-ink-400">preferred</span>
                )}
              </button>
            </li>
          ))}
        </ul>
      )}
    </span>
  )
}
