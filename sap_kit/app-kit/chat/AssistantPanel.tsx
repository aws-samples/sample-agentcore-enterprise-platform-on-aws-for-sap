// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from "react"
import { Copy, MessageSquarePlus, MoreHorizontal, Sparkles, X } from "lucide-react"
import { cn } from "cn"
import { Badge } from "../ui/badge"
import { Button } from "../ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../ui/dropdown-menu"
import { Kbd, KbdGroup } from "../ui/kbd"
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip"
import { subjectLabel } from "./AskBar"
import { ChatSurface } from "./ChatSurface"
import { useTranscript } from "./transcript"
import type { ChatState } from "./useRunChat"

/**
 * The assistant's panel: the conversation, its menu and its close control. In a module of
 * its own, apart from the ask bar, so an app can load it with `React.lazy` when it first
 * opens: it carries the chat surface, the Markdown renderer and Base UI's menu and tooltip.
 */
export function AssistantPanel({
  chat,
  onClose,
  badge,
  empty,
  placeholder,
  inputNote,
}: {
  chat: ChatState
  onClose: () => void
  /** In place of the subject's badge in the header; null for none. */
  badge?: ReactNode
  /** In place of "Ask about <subject>" while the conversation is empty. */
  empty?: ReactNode
  /** The message box's placeholder once the agent is reachable. */
  placeholder?: string
  /** Beside Send. */
  inputNote?: ReactNode
}) {
  const messages = useTranscript(chat.slotKey)
  const label = subjectLabel(chat)
  const copy = () =>
    void navigator.clipboard?.writeText(
      messages.map(m => `${m.role === "user" ? "You" : "Assistant"}: ${m.content}`).join("\n\n")
    )
  return (
    <aside
      aria-label="Assistant"
      className={cn(
        "flex w-(--assistant-width) flex-none flex-col border-l bg-background",
        // Pushes the page from 1280 px; lays over it below that.
        "fixed inset-y-0 right-0 z-30 shadow-lg xl:static xl:shadow-none"
      )}
    >
      <div className="flex h-(--header-height) flex-none items-center gap-2 border-b pr-2 pl-4">
        <Sparkles className="size-4 text-progress" aria-hidden="true" />
        <span className="text-sm font-semibold">Assistant</span>
        {badge !== undefined
          ? badge
          : label && (
              <Badge variant="secondary" className="max-w-36 truncate font-mono">
                {label}
              </Badge>
            )}
        <span className="flex-1" />
        <DropdownMenu>
          <DropdownMenuTrigger
            render={<Button variant="ghost" size="icon-sm" aria-label="Conversation menu" />}
          >
            <MoreHorizontal />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuGroup>
              {/* Not disabled while a turn is in flight: a new conversation is the way out
                  of one whose end never arrives. */}
              <DropdownMenuItem onClick={chat.clear} disabled={messages.length === 0}>
                <MessageSquarePlus />
                New conversation
              </DropdownMenuItem>
              <DropdownMenuItem onClick={copy} disabled={messages.length === 0}>
                <Copy />
                Copy transcript
              </DropdownMenuItem>
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>
        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="Close the assistant"
                onClick={onClose}
              />
            }
          >
            <X />
          </TooltipTrigger>
          <TooltipContent>
            Close{" "}
            <KbdGroup>
              <Kbd>⌘</Kbd>
              <Kbd>J</Kbd>
            </KbdGroup>
          </TooltipContent>
        </Tooltip>
      </div>
      <div className="flex min-h-0 flex-1 flex-col">
        <ChatSurface
          chat={chat}
          bannerClassName="mx-3 mt-2"
          placeholder={placeholder}
          inputNote={inputNote}
          empty={
            empty ?? (
              <div className="flex max-w-xs flex-col items-center gap-2 text-center">
                <Sparkles className="size-5 text-progress" aria-hidden="true" />
                <p className="text-sm font-medium">
                  {label ? `Ask about ${label}` : "Ask the agent"}
                </p>
              </div>
            )
          }
        />
      </div>
    </aside>
  )
}
