/**
 * The shapes the backend actually returns.
 *
 * Hand-written rather than generated, and deliberately narrow: the console reads
 * figures, it never computes them. There is no price, total, score or stock number in
 * this file that the frontend derives -- every one of them is a string or an integer
 * the server produced, so the number an operator reads is the number the agent used.
 */

export type Language =
  | 'Hindi' | 'English' | 'Tamil' | 'Telugu' | 'Marathi' | 'Gujarati'
  | 'Kannada' | 'Bengali' | 'Malayalam' | 'Odia' | 'Assamese'

export type ConversationStatus =
  | 'CREATED' | 'IDENTIFYING' | 'ACTIVE' | 'AWAITING_CLARIFICATION'
  | 'AWAITING_ORDER_CONFIRMATION' | 'CALLBACK_REQUESTED' | 'ESCALATION_REQUESTED'
  | 'COMPLETED' | 'ABANDONED' | 'BLOCKED'

export type OrderStatus =
  | 'DRAFT' | 'PENDING_CONFIRMATION' | 'CONFIRMED' | 'SUBMITTED'
  | 'REJECTED' | 'REQUIRES_REVIEW' | 'CANCELLED'

export type StockStatus = 'AVAILABLE' | 'LOW_STOCK' | 'OUT_OF_STOCK' | 'UNKNOWN'

export type OpportunityType =
  | 'REPLENISHMENT' | 'CROSS_SELL' | 'TRADE_UP' | 'NONE'

export type ConsentSignal = 'AFFIRMED' | 'REFUSED' | 'QUALIFIED' | 'NONE'

export interface RetailerListItem {
  retailer_id: string
  name: string
  city: string
  state: string
  preferred_language: Language
  distributor_id: string
  outlet_type: string
  segment: string
  do_not_call: boolean
  preferred_calling_window: string | null
  typical_order_value_inr: number | null
  purchase_frequency_days: number | null
}

export interface RetailerPage {
  items: RetailerListItem[]
  total: number
}

export interface CallPriority {
  callable: boolean
  priority_score: number
  reorder_due_count: number
  orderable_due_count: number
  max_due_ratio: number
  typical_order_value_inr: number | null
  value_at_stake_display: string
  within_calling_window: boolean | null
  warnings: string[]
  explanation: string
  block_reason?: string | null
}

export interface PurchaseLine {
  sku_id: string
  product: string
  last_order_quantity_units: number
  previous_order_quantity_units: number
  average_monthly_quantity_units: number
  days_since_last_order: number
  due_ratio: number
  quantity_trend: string
  available_stock_units: number | null
  stock_status: string
  selling_unit: string
}

export interface RetailerProfile {
  retailer_id: string
  outlet_name: string
  address_name: string | null
  city: string
  preferred_language: Language
  identity_confirmed: boolean
  state?: string
  outlet_type?: string
  segment?: string
  distributor_id?: string
  preferred_brands?: string[]
  purchase_frequency_days?: number
  typical_order_value_inr?: number
  preferred_calling_window?: string | null
  opportunity_kind?: OpportunityType
  opportunity_note?: string
  disclosure_note?: string
}

export interface RetailerContext {
  retailer_id: string
  profile: RetailerProfile
  purchase_summary: PurchaseLine[]
  reorder_due_count: number
  as_of_date: string
  call_priority: CallPriority
  eligibility: Record<string, unknown>
  recent_orders: DraftOrder[]
}

export interface Recommendation {
  sku_id: string
  product_name: string
  pack_size: string
  display_name: string
  type: OpportunityType
  score: number
  reason_codes: string[]
  explanation: string
  facts: Record<string, number | string>
  available_stock_units: number | null
  stock_status: StockStatus
  max_orderable_units: number | null
  unit_price_inr: string
  selling_unit: string
}

/** A product held out of the ranking by a refusal on an earlier call. */
export interface RestingSuggestion {
  sku_id: string
  product_name: string
  days_until_eligible: number
}

export interface RecommendationResponse {
  retailer_id: string
  as_of_date: string
  recommendations: Recommendation[]
  resting: RestingSuggestion[]
}

export interface OrderItem {
  sku_id: string
  product_name: string
  pack_size: string
  display_name: string
  quantity_units: number
  selling_unit: string
  unit_price_inr: string
  unit_price_paise: number
  line_total_inr: string
  line_total_paise: number
  conversion_note: string | null
}

export interface LineValidation {
  sku_id: string
  ok: boolean
  error_code: string | null
  message: string | null
  available_units: number | null
  stock_status: StockStatus | null
}

export interface DraftOrder {
  order_id: string
  retailer_id: string
  distributor_id: string
  session_id: string
  status: OrderStatus
  items: OrderItem[]
  subtotal_inr: string
  subtotal_paise: number
  total_units: number
  snapshot_hash: string | null
  snapshot_hash_short: string | null
  has_valid_confirmation: boolean
  readback_lines: string[]
  created_at: string | null
  confirmed_at: string | null
  submitted_at: string | null
  validation?: { ok: boolean; blocking_codes: string[]; lines: LineValidation[] }
}

export interface SessionState {
  session_id: string
  retailer_id: string
  distributor_id: string
  status: ConversationStatus
  channel: string
  preferred_language: Language
  active_language: Language
  identity_confirmed: boolean
  outcome: string | null
  current_order_id: string | null
  dnc_override_reason: string | null
}

export interface Message {
  message_id: string
  speaker: 'retailer' | 'agent' | 'system'
  text: string
  language: Language | null
  created_at: string
  /** Who produced the line and how: provider, model, and the fallback reason when the
   *  model failed and the deterministic agent answered instead. */
  metadata?: {
    provider?: string
    model?: string
    fallback?: string
    fallback_reason?: string
    iterations?: number
    tool_calls?: string[]
    hit_iteration_limit?: boolean
  }
}

export interface TraceEvent {
  event_id: string
  call_id: string
  tool_name: string
  arguments: Record<string, unknown>
  success: boolean
  error_code: string | null
  result_summary: string | null
  latency_ms: number | null
  iteration: number
  created_at: string
}

export interface Turn {
  message: Message | null
  session: SessionState
  draft_order: DraftOrder | null
  needs_confirmation: boolean
  consent_signal: ConsentSignal
  iterations: number
  hit_iteration_limit: boolean
  language_switched: boolean
  status_refusal: string | null
  tool_trace: TraceEvent[]
}

export interface CallOpening {
  session: SessionState
  initial_message: string
  retailer_profile: Record<string, unknown>
  call_priority: CallPriority
  turn: Turn
}

export interface CallbackTask {
  callback_id: string
  retailer_id: string
  session_id: string | null
  requested_time_text: string | null
  scheduled_for: string | null
  note: string
  status: string
  created_at: string
}

export interface Escalation {
  escalation_id: string
  retailer_id: string
  session_id: string | null
  reason: string
  summary: string
  status: string
  created_at: string
}

export interface MarketInsight {
  insight_id: string
  retailer_id: string
  session_id: string | null
  category: string
  note: string
  mentioned_brands: string[]
  created_at: string
}

export interface ToolSpecView {
  name: string
  description: string
  writes: boolean
  requires_identity: boolean
  allowed_states: string[]
  parameters: string[]
}

export interface ModelQuota {
  model: string
  requests_this_process: number
  muted: boolean
  cooldown_seconds_left: number
  preference: number
}

export interface Health {
  status: string
  database: string
  agent_provider: string
  agent_model: string | null
  agent_note: string | null
  data_as_of_date: string
  voice_mode: string
  tool_count: number
  agent_quota: ModelQuota[]
}

export interface SpeechLanguage {
  language: Language
  browser_tag: string | null
  browser_supported: boolean
  note: string | null
}

export interface SpeechConfig {
  voice_mode: string
  server_side_available: boolean
  languages: SpeechLanguage[]
}
