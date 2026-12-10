/**
 * The retailer's end of a call that someone else opened.
 *
 * The operator console owns a call from the moment it starts, so it can render each
 * turn's response and never poll. This end joins a call already in progress and has no
 * such luxury: the agent's greeting, and every later line, are produced by a request
 * this window did not make. So it polls, and it treats the server as the only record.
 *
 * Nothing here is shared with the console beyond the session id in the URL. That is
 * the point of a second window: the person answering sees what a shopkeeper would hear
 * and nothing else -- no stock figures, no recommendation scores, no tool trace.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api } from '../../shared/api/client'
import type { Message, SessionState } from '../../shared/api/types'

const POLL_MS = 1500

export interface RetailerLine {
  session: SessionState | null
  messages: Message[]
  /** What this window has said but the server has not echoed back yet. */
  pending: string | null
  waiting: boolean
  loading: boolean
  error: ApiError | null
  say: (text: string, language?: string) => Promise<void>
  dismissError: () => void
}

export function useRetailerLine(sessionId: string | null): RetailerLine {
  const [session, setSession] = useState<SessionState | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [pending, setPending] = useState<string | null>(null)
  const [waiting, setWaiting] = useState(false)
  const [loading, setLoading] = useState(sessionId != null)
  const [error, setError] = useState<ApiError | null>(null)

  // A poll must never land in the middle of a turn this window is sending: the reply
  // has not been written yet, so the transcript it reads back is one line short and
  // the retailer's own words would flicker out of the thread.
  const sending = useRef(false)

  const pull = useCallback(async () => {
    if (!sessionId) return
    try {
      const [next, transcript] = await Promise.all([
        api.session(sessionId),
        api.transcript(sessionId),
      ])
      setSession(next)
      setMessages(transcript.messages)
      setError(null)
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught
          : new ApiError(0, 'NETWORK', 'The backend did not answer.'),
      )
    } finally {
      setLoading(false)
    }
  }, [sessionId])

  useEffect(() => {
    if (!sessionId) return
    // The first read is the whole point of the effect: this window is joining a call
    // that already exists, so there is nothing to derive during render.
    // oxlint-disable-next-line react/set-state-in-effect
    void pull()
    const timer = setInterval(() => {
      if (!sending.current) void pull()
    }, POLL_MS)
    return () => clearInterval(timer)
  }, [sessionId, pull])

  const say = useCallback(
    async (text: string, language?: string) => {
      const trimmed = text.trim()
      if (!trimmed || !sessionId || sending.current) return
      sending.current = true
      setPending(trimmed)
      setWaiting(true)
      try {
        await api.sendMessage(sessionId, { text: trimmed, language })
        setError(null)
      } catch (caught) {
        setError(
          caught instanceof ApiError
            ? caught
            : new ApiError(0, 'NETWORK', 'The backend did not answer.'),
        )
      } finally {
        sending.current = false
        setWaiting(false)
        setPending(null)
        // Read the turn back from the server rather than trusting the response: this
        // window may not be the only one talking on this call.
        await pull()
      }
    },
    [sessionId, pull],
  )

  return {
    session,
    messages,
    pending,
    waiting,
    loading,
    error,
    say,
    dismissError: () => setError(null),
  }
}
