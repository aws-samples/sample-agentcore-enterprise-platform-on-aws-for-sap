// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

/** The chat model a run projects into (`reducer.ts`) and the chat renders. */

export type MessageRole = "user" | "assistant"

// "incomplete" means the run ended without a result — outcome unknown. "error" means
// the tool reported failure. Rendering the second as the first says "unknown" about
// something we were told.
export type ToolCallStatus = "streaming" | "executing" | "complete" | "incomplete" | "error"

export interface ToolCall {
  toolUseId: string
  name: string
  input: string
  result?: string
  status: ToolCallStatus
}

/** One field of a proposed SAP write; `current` is what the agent read, for the person. */
export interface ProposedField {
  name: string
  current?: string
  proposed: string
}

/**
 * A write a proposal asks people to approve (`sap_kit/proposal.py`). Every value is a string.
 * A function import's `entity` is the function, its `key` is empty and its fields are its
 * parameters.
 */
export interface ProposedWrite {
  op: "update" | "create" | "function_import"
  service: string
  entity: string
  key: Record<string, string>
  fields: ProposedField[]
}

/** One choice a proposal offers; an option with a write carries the write's digest. */
export interface ProposalOption {
  id: string
  label: string
  effect?: string
  write?: ProposedWrite
  digest?: string
}

export type ProposalStatus = "open" | "approved" | "denied" | "superseded"

/** A proposal a run paused on (its approval interrupt's `metadata.reason`): 1 to 6 options. */
export interface ProposalEvent {
  proposal_id: string
  target: string
  options: ProposalOption[]
  ticket_ref?: string
}

export type MessageSegment =
  | { type: "text"; content: string }
  | { type: "tool"; toolCall: ToolCall }
  | { type: "proposal"; proposal: ProposalEvent }

export interface Message {
  id?: string
  role: MessageRole
  content: string
  timestamp: string
  segments?: MessageSegment[]
}
