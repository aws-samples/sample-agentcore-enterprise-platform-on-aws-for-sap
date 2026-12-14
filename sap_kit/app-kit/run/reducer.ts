// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type {
  Message,
  MessageSegment,
  ProposalEvent,
  ProposalOption,
  ProposedField,
  ProposedWrite,
  ToolCall,
} from "./types.ts"

/** A canonical AG-UI event as emitted by the Runtime's SSE stream. */
export interface AguiEvent {
  type: string
  timestamp?: number
  [key: string]: unknown
}

export interface AguiProjection {
  messages: Message[]
}

function cloneMessages(messages: Message[]): Message[] {
  return messages.map(message => ({
    ...message,
    segments: message.segments?.map(segment =>
      segment.type === "tool" ? { type: "tool", toolCall: { ...segment.toolCall } } : { ...segment }
    ),
  }))
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : null
}

function asString(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined
}

function renderedValue(value: unknown): string {
  if (typeof value === "string") return value
  try {
    return JSON.stringify(value) ?? String(value)
  } catch {
    return String(value)
  }
}

function eventTimestamp(event: AguiEvent, fallback: string): string {
  if (typeof event.timestamp !== "number" || !Number.isFinite(event.timestamp)) return fallback
  const milliseconds = event.timestamp < 10_000_000_000 ? event.timestamp * 1000 : event.timestamp
  const value = new Date(milliseconds)
  return Number.isNaN(value.getTime()) ? fallback : value.toISOString()
}

function ensureAssistantMessage(
  messages: Message[],
  messageId: string,
  timestamp: string
): Message {
  let message = messages.find(candidate => candidate.id === messageId)
  if (!message) {
    message = { id: messageId, role: "assistant", content: "", timestamp, segments: [] }
    messages.push(message)
  }
  if (!message.segments) message.segments = []
  return message
}

function latestAssistantMessage(messages: Message[]): Message | undefined {
  return [...messages].reverse().find(message => message.role === "assistant")
}

function findToolCall(messages: Message[], toolCallId: string): ToolCall | undefined {
  for (const message of messages) {
    for (const segment of message.segments ?? []) {
      if (segment.type === "tool" && segment.toolCall.toolUseId === toolCallId) {
        return segment.toolCall
      }
    }
  }
  return undefined
}

function addToolCall(
  message: Message,
  toolCallId: string,
  name: string,
  input = "",
  status: ToolCall["status"] = "streaming"
): ToolCall {
  const existing = findToolCall([message], toolCallId)
  if (existing) return existing
  const toolCall: ToolCall = { toolUseId: toolCallId, name, input, status }
  const segment: MessageSegment = { type: "tool", toolCall }
  message.segments = [...(message.segments ?? []), segment]
  return toolCall
}

function appendText(message: Message, delta: string): void {
  message.content += delta
  const segments = message.segments ?? []
  const last = segments[segments.length - 1]
  if (last?.type === "text") last.content += delta
  else segments.push({ type: "text", content: delta })
  message.segments = segments
}

function markUnresolvedToolsIncomplete(messages: Message[]): void {
  for (const message of messages) {
    for (const segment of message.segments ?? []) {
      if (
        segment.type === "tool" &&
        (segment.toolCall.status === "streaming" || segment.toolCall.status === "executing")
      ) {
        segment.toolCall.status = "incomplete"
      }
    }
  }
}

function applyMessagesSnapshot(
  messages: Message[],
  event: AguiEvent,
  timestamp: string,
  runId: string
): void {
  // Assistant content is ASSIGNED, not appended, and each snapshot carries the whole
  // accumulated message list. That is only correct because the adapter issues a fresh
  // message id after every snapshot splice, so an id appears once and carries only its
  // own fragment. An adapter that reused an id across splices would silently truncate
  // assistant text to the latest fragment. Verified against ag-ui-strands 0.2.3; recheck it when an
  // agent's pin moves.
  //
  // The two writers of assistant text are not equally forgiving, and the asymmetry is
  // load-bearing. `appendText` does `content += delta`: neither idempotent nor
  // order-tolerant, so a `TEXT_MESSAGE_CONTENT` delivered twice duplicates a fragment and
  // one delivered out of order transposes two. The assign here is what repairs that — it
  // overwrites whatever the deltas accumulated with the server's whole message.
  //
  // The delta path is made safe one layer up rather than here. AppSync Events documents no
  // delivery or ordering guarantee, so the wire envelope carries a per-run sequence number
  // (`seq`, sap_kit/run_events.py) and `RunFollower.accept` in
  // ./runFollower.ts hands this reducer one frame at a time, in the order the agent
  // published them: an envelope this run has already applied is dropped, and one that
  // arrives before the frame it belongs behind is held until that frame lands. So neither a
  // duplicated nor a transposed delta can reach `appendText`. The assign below no longer has
  // to repair either, which matters because on most runs it never gets the chance — the
  // adapter publishes no snapshot at all on a delta payload, which is every run after a
  // session's first. `appendText` stays non-idempotent on purpose: the reducer projects events
  // and knows nothing about how they arrived, so ordering belongs at the envelope boundary,
  // where a redelivered terminal frame's other side effects are caught too.
  if (!Array.isArray(event.messages)) return
  for (const rawMessage of event.messages) {
    const snapshot = asRecord(rawMessage)
    if (!snapshot) continue
    const role = asString(snapshot.role)
    const messageId = asString(snapshot.id) ?? asString(snapshot.messageId)
    if (role === "assistant") {
      const assistant = ensureAssistantMessage(
        messages,
        messageId ?? `assistant-${runId}`,
        timestamp
      )
      if (snapshot.content !== undefined) {
        const content = renderedValue(snapshot.content)
        assistant.content = content
        const kept = (assistant.segments ?? []).filter(segment => segment.type !== "text")
        assistant.segments = content ? [{ type: "text", content }, ...kept] : kept
      }
      const toolCalls = Array.isArray(snapshot.toolCalls) ? snapshot.toolCalls : []
      for (const rawToolCall of toolCalls) {
        const tool = asRecord(rawToolCall)
        const fn = asRecord(tool?.function)
        const toolCallId = asString(tool?.id) ?? asString(tool?.toolCallId)
        if (!toolCallId) continue
        const name = asString(fn?.name) ?? asString(tool?.name) ?? "tool"
        const rawInput = fn?.arguments ?? tool?.args ?? ""
        addToolCall(assistant, toolCallId, name, renderedValue(rawInput), "executing")
      }
    } else if (role === "tool") {
      const toolCallId = asString(snapshot.toolCallId)
      if (!toolCallId) continue
      const toolCall = findToolCall(messages, toolCallId)
      if (toolCall) {
        toolCall.result = renderedValue(snapshot.content ?? "")
        // The adapter splices this snapshot in immediately after TOOL_CALL_RESULT and
        // the ToolMessage carries no status, so overwriting unconditionally would erase
        // a failure the event just reported.
        if (toolCall.status !== "error") toolCall.status = "complete"
      }
    }
  }
}

const PROPOSAL_ID = /^proposal-[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const DIGEST = /^[0-9a-f]{64}$/
const OPTION_ID = /^[a-z][a-z0-9_]{0,39}$/
const MAX_OPTIONS = 6

function asProposedWrite(value: unknown): ProposedWrite | null {
  const write = asRecord(value)
  const op = write?.op
  if (op !== "update" && op !== "create" && op !== "function_import") return null
  const service = asString(write?.service)
  const entity = asString(write?.entity)
  const key = asRecord(write?.key)
  if (!service || !entity || !key || !Array.isArray(write?.fields)) return null
  if (!Object.values(key).every(v => typeof v === "string")) return null
  // A function import names no key (its entity is the function); an update or a create does.
  if ((Object.keys(key).length === 0) !== (op === "function_import")) return null
  const fields: ProposedField[] = []
  for (const raw of write.fields as unknown[]) {
    const field = asRecord(raw)
    const name = asString(field?.name)
    const proposed = asString(field?.proposed)
    if (!name || proposed === undefined) return null
    const current = asString(field?.current)
    fields.push(current === undefined ? { name, proposed } : { name, current, proposed })
  }
  return fields.length ? { op, service, entity, key: key as Record<string, string>, fields } : null
}

/** An option with a write carries its digest; one without carries neither. */
function asOption(value: unknown): ProposalOption | null {
  const option = asRecord(value)
  const id = asString(option?.id)
  const label = asString(option?.label)
  if (!id || !OPTION_ID.test(id) || !label?.trim()) return null
  const effect = asString(option?.effect)
  const base = effect ? { id, label, effect } : { id, label }
  if (option?.write == null) return option?.digest == null ? base : null
  const write = asProposedWrite(option.write)
  const digest = asString(option.digest)
  return write && digest && DIGEST.test(digest) ? { ...base, write, digest } : null
}

/** A proposal event's value, or null: the card renders only what it can check the shape of. */
function asProposal(value: unknown): ProposalEvent | null {
  const event = asRecord(value)
  const id = asString(event?.proposal_id)
  const target = asString(event?.target)
  const raw = event?.options
  if (!id || !PROPOSAL_ID.test(id) || !target || !Array.isArray(raw)) return null
  if (raw.length < 1 || raw.length > MAX_OPTIONS) return null
  const options = raw.map(asOption)
  if (options.some(o => o === null)) return null
  const valid = options as ProposalOption[]
  if (new Set(valid.map(o => o.id)).size !== valid.length) return null
  const ticket = asString(event?.ticket_ref)
  return { proposal_id: id, target, options: valid, ...(ticket ? { ticket_ref: ticket } : {}) }
}

/** The interrupt name the agent pauses a SAP write on (`sap_kit/agent/approvals.py`). */
const APPROVAL_INTERRUPT = "sap-kit-approval"

/**
 * The proposals an event carries. Every source of a proposal segment goes through here;
 * today that is a run paused on the agent's approval interrupt: a RUN_FINISHED whose
 * outcome is an interrupt, each approval interrupt's `metadata.reason` a proposal.
 */
function proposalsOf(event: AguiEvent): ProposalEvent[] {
  const outcome = asRecord(event.outcome)
  if (event.type !== "RUN_FINISHED" || outcome?.type !== "interrupt") return []
  const interrupts = Array.isArray(outcome.interrupts) ? outcome.interrupts : []
  return interrupts.flatMap(raw => {
    const interrupt = asRecord(raw)
    if (interrupt?.reason !== APPROVAL_INTERRUPT) return []
    const proposal = asProposal(asRecord(interrupt.metadata)?.reason)
    return proposal ? [proposal] : []
  })
}

function addProposal(
  messages: Message[],
  proposal: ProposalEvent,
  timestamp: string,
  runId: string
): void {
  const id = proposal.proposal_id
  const shown = messages.some(m =>
    (m.segments ?? []).some(s => s.type === "proposal" && s.proposal.proposal_id === id)
  )
  if (shown) return
  const message =
    latestAssistantMessage(messages) ??
    ensureAssistantMessage(messages, `assistant-${runId}`, timestamp)
  message.segments = [...(message.segments ?? []), { type: "proposal", proposal }]
}

/**
 * RUN_ERROR codes that report a deliberate stop rather than a failure.
 *
 * AG-UI has no cancelled terminal event — the protocol defines only RUN_STARTED,
 * RUN_FINISHED and RUN_ERROR — so the agent reports hitting its turn limit or its
 * run budget as a RUN_ERROR carrying one of these codes. Work completed before the
 * limit still stands, so it reads as a warning rather than something to investigate.
 */
const DELIBERATE_STOP_CODES = new Set([
  "MAX_TURNS_REACHED",
  "RUN_BUDGET_EXCEEDED",
  "REPEATED_TOOL_ERRORS",
])

function appendRunError(
  messages: Message[],
  event: AguiEvent,
  timestamp: string,
  runId: string
): void {
  const id = `run-error-${runId}`
  if (messages.some(message => message.id === id)) return
  const detail = asString(event.message) ?? "The agent run failed."
  const code = asString(event.code)
  const content =
    code !== undefined && DELIBERATE_STOP_CODES.has(code)
      ? `⚠️ ${detail}`
      : `❌ ${detail}${code ? ` (${code})` : ""}`
  messages.push({
    id,
    role: "assistant",
    content,
    timestamp,
    segments: [{ type: "text", content }],
  })
}

/**
 * Splice one turn's projected messages into the surrounding chat history.
 *
 * `previous` must be the live state, never a prefix captured when the turn began: a
 * caller may still have an uncommitted append in flight (its own user message), and
 * rendering against a stale prefix would drop it.
 *
 * `ownedIds` accumulates every id the turn has rendered, so a placeholder shown before
 * the first event is removed once the agent supplies its own message id. Messages
 * without an id are never owned by a turn and always survive.
 */
export function spliceTurnIntoHistory(
  previous: Message[],
  turn: Message[],
  ownedIds: Set<string>
): Message[] {
  return [...previous.filter(message => !message.id || !ownedIds.has(message.id)), ...turn]
}

/** Deterministically project one canonical AG-UI event into the existing chat model. */
export function reduceAguiEvent(
  projection: AguiProjection,
  event: AguiEvent,
  journalTimestamp: string,
  runId: string
): AguiProjection {
  const messages = cloneMessages(projection.messages)
  const timestamp = eventTimestamp(event, journalTimestamp)

  switch (event.type) {
    case "TEXT_MESSAGE_START": {
      const messageId = asString(event.messageId)
      const role = asString(event.role)
      if (messageId && (!role || role === "assistant")) {
        ensureAssistantMessage(messages, messageId, timestamp)
      }
      break
    }
    case "TEXT_MESSAGE_CONTENT": {
      const messageId = asString(event.messageId) ?? `assistant-${runId}`
      const delta = asString(event.delta)
      if (delta) appendText(ensureAssistantMessage(messages, messageId, timestamp), delta)
      break
    }
    case "TOOL_CALL_START": {
      const toolCallId = asString(event.toolCallId)
      if (!toolCallId) break
      const parentMessageId = asString(event.parentMessageId)
      const message = parentMessageId
        ? ensureAssistantMessage(messages, parentMessageId, timestamp)
        : (latestAssistantMessage(messages) ??
          ensureAssistantMessage(messages, `assistant-${runId}`, timestamp))
      addToolCall(message, toolCallId, asString(event.toolCallName) ?? "tool")
      break
    }
    case "TOOL_CALL_ARGS": {
      const toolCallId = asString(event.toolCallId)
      const delta = asString(event.delta)
      const toolCall = toolCallId ? findToolCall(messages, toolCallId) : undefined
      if (toolCall && delta) toolCall.input += delta
      break
    }
    case "TOOL_CALL_END": {
      const toolCallId = asString(event.toolCallId)
      const toolCall = toolCallId ? findToolCall(messages, toolCallId) : undefined
      if (toolCall && toolCall.status === "streaming") toolCall.status = "executing"
      break
    }
    case "TOOL_CALL_RESULT": {
      const toolCallId = asString(event.toolCallId)
      if (!toolCallId) break
      let toolCall = findToolCall(messages, toolCallId)
      if (!toolCall) {
        const message =
          latestAssistantMessage(messages) ??
          ensureAssistantMessage(messages, `assistant-${runId}`, timestamp)
        toolCall = addToolCall(message, toolCallId, "tool", "", "executing")
      }
      toolCall.result = renderedValue(event.content ?? event.result ?? "")
      // AG-UI has no failure field on this event; the agent attaches the SDK's
      // ToolResult.status as an extra so a failed call renders as failed while
      // streaming, not only after a reload reads the persisted segment.
      toolCall.status = asString(event.status) === "error" ? "error" : "complete"
      break
    }
    case "MESSAGES_SNAPSHOT":
      applyMessagesSnapshot(messages, event, timestamp, runId)
      break
    case "RUN_ERROR":
      markUnresolvedToolsIncomplete(messages)
      appendRunError(messages, event, timestamp, runId)
      break
    case "RUN_FINISHED":
      markUnresolvedToolsIncomplete(messages)
      break
  }

  for (const proposal of proposalsOf(event)) addProposal(messages, proposal, timestamp, runId)

  return { messages }
}
