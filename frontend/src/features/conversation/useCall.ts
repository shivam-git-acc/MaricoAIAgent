/**
 * All the state of one live call.
 *
 * Every turn response carries the whole picture -- session, draft order, tool trace,
 * consent reading -- so the console does not poll and does not reconstruct anything.
 * It renders what the last turn said. That is deliberate: if the cart in this panel
 * were assembled from local edits, it could disagree with the order the backend will
 * actually submit, and the read-back an operator sees has to be the read-back the
 * retailer was given.
 */

import { useCallback, useRef, useState } from 'react'
import { ApiError, api } from '../../shared/api/client'
import type {
  CallOpening, CallPriority, DraftOrder, Message, SessionState, TraceEvent, Turn,
} from '../../shared/api/types'

export interface CallState {
  session: SessionState | null
  priority: CallPriority | null
  messages: Message[]
  order: DraftOrder | null
  trace: TraceEvent[]
  lastTurn: Turn | null
  busy: boolean
  error: ApiError | null
}

const EMPTY: CallState = {
  session: null, priority: null, messages: [], order: null, trace: [],
  lastTurn: null, busy: false, error: null,
}

export function useCall() {
  const [state, setState] = useState<CallState>(EMPTY)
  // Guards against a second send while one is in flight: two overlapping turns on one
  // session would interleave in the transcript and could double-add a line.
  const inFlight = useRef(false)

  const reset = useCallback(() => {
    inFlight.current = false
    setState(EMPTY)
  }, [])

  const start = useCallback(
    async (retailerId: string, options?: { language?: string; overrideReason?: string }) => {
      if (inFlight.current) return
      inFlight.current = true
      setState({ ...EMPTY, busy: true })
      try {
        const opening: CallOpening = await api.startCall({
          retailer_id: retailerId,
          language: options?.language,
          override_reason: options?.overrideReason,
        })
        setState({
          session: opening.session,
          priority: opening.call_priority,
          messages: opening.turn.message ? [opening.turn.message] : [],
          order: opening.turn.draft_order,
          trace: opening.turn.tool_trace,
          lastTurn: opening.turn,
          busy: false,
          error: null,
        })
      } catch (error) {
        setState({
          ...EMPTY,
          error: error instanceof ApiError
            ? error
            : new ApiError(0, 'NETWORK', 'The backend did not answer.'),
        })
      } finally {
        inFlight.current = false
      }
    },
    [],
  )

  const say = useCallback(
    async (text: string, language?: string) => {
      const trimmed = text.trim()
      if (!trimmed || inFlight.current) return
      const sessionId = state.session?.session_id
      if (!sessionId) return

      inFlight.current = true
      // Shown immediately: the operator has just spoken or typed it, and waiting for
      // the round trip to echo their own words back makes the console feel broken.
      const pending: Message = {
        message_id: `local_${Date.now()}`,
        speaker: 'retailer',
        text: trimmed,
        language: state.session?.active_language ?? null,
        created_at: new Date().toISOString(),
      }
      setState((previous) => ({
        ...previous,
        messages: [...previous.messages, pending],
        busy: true,
        error: null,
      }))

      try {
        const turn = await api.sendMessage(sessionId, { text: trimmed, language })
        setState((previous) => ({
          ...previous,
          session: turn.session,
          messages: turn.message ? [...previous.messages, turn.message] : previous.messages,
          order: turn.draft_order,
          trace: [...previous.trace, ...turn.tool_trace],
          lastTurn: turn,
          busy: false,
        }))
        return turn
      } catch (error) {
        setState((previous) => ({
          ...previous,
          busy: false,
          error: error instanceof ApiError
            ? error
            : new ApiError(0, 'NETWORK', 'The backend did not answer.'),
        }))
        return undefined
      } finally {
        inFlight.current = false
      }
    },
    [state.session],
  )

  const end = useCallback(
    async (outcome: string) => {
      const sessionId = state.session?.session_id
      if (!sessionId) return
      try {
        const session = await api.endCall(sessionId, outcome)
        setState((previous) => ({ ...previous, session }))
      } catch (error) {
        if (error instanceof ApiError) setState((previous) => ({ ...previous, error }))
      }
    },
    [state.session],
  )

  /** Re-read the transcript and trace from the server. Used after an operator-side
   *  action, and available as the honest way out of any doubt about local state. */
  const refresh = useCallback(async () => {
    const sessionId = state.session?.session_id
    if (!sessionId) return
    const [transcript, trace, session] = await Promise.all([
      api.transcript(sessionId), api.trace(sessionId), api.session(sessionId),
    ])
    const order = session.current_order_id
      ? await api.order(session.current_order_id).catch(() => null)
      : null
    setState((previous) => ({
      ...previous,
      session,
      messages: transcript.messages,
      trace: trace.events,
      order: order as DraftOrder | null,
    }))
  }, [state.session])

  const dismissError = useCallback(
    () => setState((previous) => ({ ...previous, error: null })), [],
  )

  return { ...state, start, say, end, refresh, reset, dismissError }
}

export type Call = ReturnType<typeof useCall>
