// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { createRef } from "react"
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"
import { AskBar } from "./AskBar"
import { AssistantPanel } from "./AssistantPanel"
import { testChat } from "./testChat"
import { setTranscript } from "./transcript"
import type { ChatState } from "./useRunChat"

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {}
})

const AT = "2026-12-08T09:30:00.000Z"

function askBar(over = {}) {
  const onOpen = vi.fn()
  const chat = testChat({ send: vi.fn(async () => {}), ...over })
  render(<AskBar chat={chat} onOpen={onOpen} inputRef={createRef()} />)
  return { chat, onOpen, input: screen.getByRole("textbox", { name: "Ask the assistant" }) }
}

describe("AskBar", () => {
  it("sends the question and opens the panel", () => {
    const { chat, onOpen, input } = askBar({ input: "Which services?" })
    fireEvent.submit(input)
    expect(chat.send).toHaveBeenCalledWith("Which services?")
    expect(onOpen).toHaveBeenCalled()
  })

  it("asks about the subject when there is one", () => {
    const { input } = askBar({ subject: { kind: "vendor", id: "v-1", label: "Vendor 100042" } })
    expect(input).toHaveAttribute("placeholder", "Ask about Vendor 100042")
    expect(screen.getByText("Vendor 100042")).toBeInTheDocument()
  })

  it("says it is connecting, then answering", () => {
    expect(askBar({ ready: false }).input).toHaveAttribute(
      "placeholder",
      "Connecting to the agent…"
    )
  })

  it("says a turn is in flight, and stops it on Escape", () => {
    const stop = vi.fn(async () => {})
    const { input } = askBar({ isLoading: true, stop })
    expect(input).toHaveAttribute("placeholder", "Answering…")
    fireEvent.keyDown(input, { key: "Escape" })
    expect(stop).toHaveBeenCalled()
  })

  it("offers the conversation back once there is one", () => {
    const chat = testChat()
    act(() =>
      setTranscript(chat.slotKey, [{ role: "user", content: "Read PO 4500000123", timestamp: AT }])
    )
    render(<AskBar chat={chat} onOpen={() => {}} inputRef={createRef()} />)
    expect(screen.getByRole("textbox")).toHaveAttribute(
      "placeholder",
      "Continue: Read PO 4500000123"
    )
    expect(screen.getByRole("button", { name: "Open" })).toBeInTheDocument()
  })
})

describe("AssistantPanel", () => {
  it("closes", () => {
    const onClose = vi.fn()
    render(<AssistantPanel chat={testChat()} onClose={onClose} />)
    fireEvent.click(screen.getByRole("button", { name: "Close the assistant" }))
    expect(onClose).toHaveBeenCalled()
  })

  it("starts a new conversation, even while a turn is in flight", async () => {
    const clear = vi.fn()
    const chat = testChat({ clear, isLoading: true })
    act(() => setTranscript(chat.slotKey, [{ role: "user", content: "hello", timestamp: AT }]))
    render(<AssistantPanel chat={chat} onClose={() => {}} />)
    fireEvent.click(screen.getByRole("button", { name: "Conversation menu" }))
    fireEvent.click(await screen.findByRole("menuitem", { name: "New conversation" }))
    expect(clear).toHaveBeenCalled()
  })

  it("invites a question about the subject", () => {
    render(
      <AssistantPanel
        chat={testChat({ subject: { kind: "vendor", id: "v-1" } })}
        onClose={() => {}}
      />
    )
    expect(screen.getByText("Ask about v-1")).toBeInTheDocument()
  })
})

describe("the web app's slots", () => {
  afterEach(cleanup)
  const bar = (chat: ChatState, props: Partial<Parameters<typeof AskBar>[0]> = {}) =>
    render(<AskBar chat={chat} onOpen={() => {}} inputRef={{ current: null }} {...props} />)
  const placeholderOf = () =>
    screen.getByRole("textbox", { name: "Ask the assistant" }).getAttribute("placeholder")

  it("takes the web app's badge and invitation in place of the subject's", () => {
    bar(testChat({ subject: { kind: "case", id: "ap-1", label: "This case" } }), {
      badge: <span>5100001976</span>,
      invitation: "Ask about this case",
    })
    expect(screen.getByText("5100001976")).toBeInTheDocument()
    expect(screen.queryByText("This case")).toBeNull()
    expect(placeholderOf()).toBe("Ask about this case")
  })

  it("puts the web app's placeholder after Answering and Connecting, ahead of the rest", () => {
    const { rerender } = bar(testChat(), { placeholder: "Questions wait" })
    expect(placeholderOf()).toBe("Questions wait")
    rerender(
      <AskBar
        chat={testChat({ ready: false })}
        onOpen={() => {}}
        inputRef={{ current: null }}
        placeholder="Questions wait"
      />
    )
    expect(placeholderOf()).toBe("Connecting to the agent…")
  })

  it("takes a chat with neither a subject nor canStop", () => {
    const { subject: _s, canStop: _c, ...plain } = testChat()
    bar(plain)
    expect(placeholderOf()).toBe("Ask the agent")
  })

  it("shows the web app's badge, empty state, placeholder and input note in the panel", () => {
    render(
      <AssistantPanel
        chat={testChat()}
        onClose={() => {}}
        badge={<span>Rehearsing price_variance</span>}
        empty={<p>Ask about what is on screen</p>}
        placeholder="Questions wait"
        inputNote={<span>2 cases in context</span>}
      />
    )
    expect(screen.getByText("Rehearsing price_variance")).toBeInTheDocument()
    expect(screen.getByText("Ask about what is on screen")).toBeInTheDocument()
    expect(screen.getByText("2 cases in context")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveAttribute(
      "placeholder",
      "Questions wait"
    )
  })
})
