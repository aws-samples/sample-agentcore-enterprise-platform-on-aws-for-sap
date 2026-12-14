// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { createContext, useContext, useMemo, type ComponentType, type ReactNode } from "react"
import type { ProposalEvent, ToolCallStatus } from "../run/types.ts"
import { toolTick, type ToolTick } from "./toolLabel"

/** "14:05" in the person's locale; the full time is the element's `dateTime`. */
function stamp(at: string): string {
  const date = new Date(at)
  return Number.isNaN(date.getTime())
    ? ""
    : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
}

function Stamp({ at }: { at: string }) {
  return <time dateTime={at}>{stamp(at)}</time>
}

/**
 * How an app's chat names its tools and its times. A context rather than props: the
 * transcript renders three levels below `ChatSurface`, and an app's own pages render
 * `ToolCallDisplay` too (a case's timeline, say), and both should read the same table.
 */
export interface ChatView {
  toolTick: (name: string, args: string, status: ToolCallStatus) => ToolTick
  Time: ComponentType<{ at: string }>
  /** The chat's proposal card; the kit's `ProposalCard` when an app fills none. */
  Proposal?: ComponentType<{ proposal: ProposalEvent }>
}

const DEFAULTS: ChatView = { toolTick, Time: Stamp }
const ChatViewContext = createContext<ChatView>(DEFAULTS)

/** Pass a value defined once at module level, so the context does not change each render. */
export function ChatViewProvider({
  value,
  children,
}: {
  value: Partial<ChatView>
  children: ReactNode
}) {
  const merged = useMemo(() => ({ ...DEFAULTS, ...value }), [value])
  return <ChatViewContext.Provider value={merged}>{children}</ChatViewContext.Provider>
}

export function useChatView(): ChatView {
  return useContext(ChatViewContext)
}
