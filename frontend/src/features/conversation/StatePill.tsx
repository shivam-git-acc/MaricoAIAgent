/**
 * The conversation state, visible at all times.
 *
 * It is on screen because the state is not cosmetic: it decides which tools the agent
 * is allowed to call. An operator who can see AWAITING_ORDER_CONFIRMATION can see why
 * the agent will not place the order yet.
 */

import { Badge, type Tone } from '../../shared/components/ui'
import { humanise } from '../../shared/format'
import type { ConversationStatus } from '../../shared/api/types'

const TONE: Record<ConversationStatus, Tone> = {
  CREATED: 'neutral',
  IDENTIFYING: 'amber',
  ACTIVE: 'teal',
  AWAITING_CLARIFICATION: 'amber',
  AWAITING_ORDER_CONFIRMATION: 'amber',
  CALLBACK_REQUESTED: 'violet',
  ESCALATION_REQUESTED: 'red',
  COMPLETED: 'green',
  ABANDONED: 'neutral',
  BLOCKED: 'red',
}

export function StatePill({ status }: { status: ConversationStatus }) {
  return (
    <Badge tone={TONE[status] ?? 'neutral'} title="The agent's tool permissions follow this state">
      {humanise(status)}
    </Badge>
  )
}
