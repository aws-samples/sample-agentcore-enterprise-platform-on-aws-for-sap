// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef } from "react"
import type { FormEvent, ReactNode } from "react"
import { cn } from "cn"
import { Alert, AlertDescription } from "../ui/alert"
import { ChatInput } from "./ChatInput"
import { ChatMessages } from "./ChatMessages"
import { useTranscript } from "./transcript"
import type { ChatState } from "./useRunChat"

/**
 * One conversation, rendered: the transcript, the error, and the box you type in.
 *
 * The transcript is subscribed here rather than arriving on `chat`, so a streamed token
 * re-renders this surface and nothing else. See `./transcript.ts`.
 *
 * A fragment, not a box: each caller's own flex column owns the layout, and the two are
 * not the same shape.
 */
export interface ChatSurfaceProps {
  chat: ChatState
  /**
   * Rendered in place of the transcript while the slot is empty and no run is live — the
   * dock's "Ready when you are". Omitted, `ChatMessages` shows its own empty state, which
   * is what a full-width page wants.
   */
  empty?: ReactNode
  /** The error banner's gutters. A dock's are tighter than a page's. */
  bannerClassName?: string
  /** Extra classes for the input's row. */
  inputClassName?: string
  /** The input's placeholder, when the surface has something to say before you type. */
  placeholder?: string
  /** Beside Send: `ChatInput`'s `note`. */
  inputNote?: ReactNode
}

export function ChatSurface({
  chat,
  empty,
  bannerClassName,
  inputClassName,
  placeholder,
  inputNote,
}: ChatSurfaceProps) {
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const messages = useTranscript(chat.slotKey)

  // scrollIntoView on a hidden element scrolls the page instead — which is why the dock
  // used to guard this on `collapsed`. It renders no surface while collapsed, so the
  // guard is now structural: no mounted surface, no effect.
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" })
  }, [messages])

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    void chat.send(chat.input)
  }

  // A live run that has produced nothing yet. `id` is what settles "nothing yet": the
  // reducer opens every streamed message with the run's message id, and a message the
  // app wrote itself has none.
  const last = messages[messages.length - 1]
  const pending = chat.isLoading && !(last?.role === "assistant" && last.id !== undefined)

  const input = (
    <ChatInput
      input={chat.input}
      setInput={chat.setInput}
      handleSubmit={handleSubmit}
      isLoading={chat.isLoading}
      onStop={chat.stop}
      canStop={chat.canStop}
      placeholder={chat.ready ? placeholder : "Connecting to the agent…"}
      notReady={!chat.ready}
      note={inputNote}
    />
  )

  return (
    <>
      {chat.error && (
        <Alert variant="destructive" className={bannerClassName}>
          <AlertDescription>{chat.error}</AlertDescription>
        </Alert>
      )}

      {empty && messages.length === 0 && !pending ? (
        // The invitation and the input centre together rather than the input pinning to
        // the foot of an empty panel, where it reads as a dead end.
        <div className="flex flex-1 flex-col items-center justify-center gap-3 px-3">
          {empty}
          <div className={cn("w-full", inputClassName)}>{input}</div>
        </div>
      ) : (
        <>
          <div className="min-h-0 flex-1 overflow-hidden">
            <ChatMessages messages={messages} messagesEndRef={messagesEndRef} pending={pending} />
          </div>
          <div className={cn("flex-none", inputClassName)}>{input}</div>
        </>
      )}
    </>
  )
}
