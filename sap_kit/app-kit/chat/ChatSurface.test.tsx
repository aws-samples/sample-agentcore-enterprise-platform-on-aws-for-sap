// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { beforeAll, describe, expect, it, vi } from "vitest"
import { act, fireEvent, render, screen } from "@testing-library/react"
import { ChatSurface } from "./ChatSurface"
import { testChat } from "./testChat"
import { setTranscript } from "./transcript"

beforeAll(() => {
  // jsdom lays nothing out, so it has no scrollIntoView.
  Element.prototype.scrollIntoView = () => {}
})

describe("ChatSurface", () => {
  it("renders its slot's transcript as the run writes it", () => {
    const chat = testChat()
    render(<ChatSurface chat={chat} />)
    act(() =>
      setTranscript(chat.slotKey, [
        { role: "user", content: "hello", timestamp: "2026-12-08T09:30:00Z" },
      ])
    )
    expect(screen.getByText("hello")).toBeInTheDocument()
  })

  it("sends what was typed", () => {
    const chat = testChat({ input: "Which services?", send: vi.fn(async () => {}) })
    render(<ChatSurface chat={chat} />)
    fireEvent.click(screen.getByRole("button", { name: "Send" }))
    expect(chat.send).toHaveBeenCalledWith("Which services?")
  })

  it("shows the chat's error", () => {
    render(<ChatSurface chat={testChat({ error: "You may not run this agent" })} />)
    expect(screen.getByText("You may not run this agent")).toBeInTheDocument()
  })

  it("shows the empty state in place of the transcript", () => {
    render(<ChatSurface chat={testChat()} empty={<p>Ready when you are</p>} />)
    expect(screen.getByText("Ready when you are")).toBeInTheDocument()
  })

  it("applies the input's class in the empty state and with a transcript", () => {
    const chat = testChat()
    const { container } = render(
      <ChatSurface chat={chat} empty={<p>Ready</p>} inputClassName="pin-me" />
    )
    expect(container.querySelector(".pin-me")).not.toBeNull()
    act(() =>
      setTranscript(chat.slotKey, [
        { role: "user", content: "hi", timestamp: "2026-12-08T09:30:00Z" },
      ])
    )
    expect(container.querySelector(".pin-me")).not.toBeNull()
  })

  it("says it is connecting until the chat is ready", () => {
    render(<ChatSurface chat={testChat({ ready: false })} />)
    expect(screen.getByPlaceholderText("Connecting to the agent…")).toBeInTheDocument()
  })
})
