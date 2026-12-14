// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react"
import { History, Sparkles } from "lucide-react"
import { Badge } from "../ui/badge"
import { Button } from "../ui/button"
import { Kbd, KbdGroup } from "../ui/kbd"
import { useTranscript } from "./transcript"
import type { ChatState } from "./useRunChat"

/**
 * The assistant: an ask bar floating at the foot of the page, and a panel that opens when
 * you ask. The bar is the way back after the panel is closed, and says when an answer is
 * still coming or is ready. The app owns where they sit and the ⌘J that toggles them.
 * The panel is `./AssistantPanel.tsx`, a module of its own so an app can load it lazily.
 */

/** What the conversation is about, as the bar and the panel name it. */
export function subjectLabel(chat: Pick<ChatState, "subject">): string | null {
  return chat.subject ? chat.subject.label || chat.subject.id : null
}

function lastUserQuestion(messages: { role: string; content: string }[]): string | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i].role === "user" && messages[i].content.trim()) return messages[i].content.trim()
  }
  return null
}

/** True from the moment a reply arrives while the panel is closed until the panel opens. */
function useAnswerReady(chat: ChatState, open: boolean): boolean {
  const messages = useTranscript(chat.slotKey)
  const [ready, setReady] = useState(false)
  const wasLoading = useRef(chat.isLoading)
  useEffect(() => {
    if (open) setReady(false)
    else if (wasLoading.current && !chat.isLoading && messages.length > 0) setReady(true)
    wasLoading.current = chat.isLoading
  }, [chat.isLoading, open, messages.length])
  return ready
}

export function AskBar({
  chat,
  onOpen,
  inputRef,
  badge,
  invitation,
  placeholder: override,
}: {
  chat: ChatState
  onOpen: () => void
  inputRef: RefObject<HTMLInputElement | null>
  /** In place of the subject's badge; null for none. */
  badge?: ReactNode
  /** The idle line before any question, in place of "Ask about <subject>". */
  invitation?: string
  /** Once the agent is reachable and no answer is under way, ahead of the rest: why questions wait, say. */
  placeholder?: string
}) {
  const messages = useTranscript(chat.slotKey)
  const ready = useAnswerReady(chat, false)
  const last = lastUserQuestion(messages)
  const context = subjectLabel(chat)

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!chat.input.trim()) {
      if (messages.length) onOpen()
      return
    }
    void chat.send(chat.input)
    onOpen()
  }
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape") {
      if (chat.isLoading) void chat.stop()
      inputRef.current?.blur()
    }
  }

  const placeholder = chat.isLoading
    ? "Answering…"
    : !chat.ready
      ? "Connecting to the agent…"
      : override
        ? override
        : ready && last
          ? `Answer ready: ${last}`
          : last
            ? `Continue: ${last}`
            : (invitation ?? (context ? `Ask about ${context}` : "Ask the agent"))

  return (
    <form
      onSubmit={submit}
      aria-label="Ask the assistant"
      className="absolute bottom-(--ask-bar-offset) left-1/2 z-20 flex h-(--ask-bar-height) w-[35rem] max-w-[calc(100%-3rem)] -translate-x-1/2 items-center gap-2 rounded-xl border bg-card px-3 shadow-lg focus-within:ring-3 focus-within:ring-ring/20"
    >
      {chat.isLoading || ready ? (
        <span
          aria-hidden="true"
          className="size-2 flex-none rounded-full bg-progress motion-safe:animate-pulse"
        />
      ) : last ? (
        <History aria-hidden="true" className="size-4 flex-none text-muted-foreground" />
      ) : (
        <Sparkles aria-hidden="true" className="size-4 flex-none text-progress" />
      )}
      {badge !== undefined
        ? badge
        : context && (
            <Badge variant="secondary" className="flex-none font-mono">
              {context}
            </Badge>
          )}
      <input
        ref={inputRef}
        value={chat.input}
        onChange={e => chat.setInput(e.target.value)}
        onKeyDown={onKeyDown}
        placeholder={placeholder}
        aria-label="Ask the assistant"
        className="h-full min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
      />
      {ready || (last && !chat.input) ? (
        <Button type="button" variant="ghost" size="sm" onClick={onOpen}>
          Open
        </Button>
      ) : (
        <KbdGroup className="flex-none">
          <Kbd>⌘</Kbd>
          <Kbd>J</Kbd>
        </KbdGroup>
      )}
    </form>
  )
}
