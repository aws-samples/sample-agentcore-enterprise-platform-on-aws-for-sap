// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { createRef } from "react"
import { describe, expect, it } from "vitest"
import { render, screen } from "@testing-library/react"
import type { Message } from "../run/types.ts"
import { ChatMessages } from "./ChatMessages"

const AT = "2026-12-08T09:30:00.000Z"

function renderMessages(messages: Message[], pending = false) {
  render(<ChatMessages messages={messages} messagesEndRef={createRef()} pending={pending} />)
}

describe("ChatMessages", () => {
  it("invites a first question on an empty conversation", () => {
    renderMessages([])
    expect(screen.getByText("Start a new conversation")).toBeInTheDocument()
  })

  it("says the agent is working on a turn that has produced nothing yet", () => {
    renderMessages([{ role: "user", content: "hello", timestamp: AT }], true)
    expect(screen.getByRole("status")).toHaveTextContent("Working…")
    expect(screen.queryByText("Start a new conversation")).toBeNull()
  })

  it("renders the person's words, the agent's text and its tool calls in order", async () => {
    renderMessages([
      { role: "user", content: "Read PO 4500000123", timestamp: AT },
      {
        id: "m-1",
        role: "assistant",
        content: "It is released.",
        timestamp: AT,
        segments: [
          {
            type: "tool",
            toolCall: {
              toolUseId: "t-1",
              name: "sap-s4___odata_read",
              input: '{"entity_set":"A_PurchaseOrder"}',
              status: "complete",
            },
          },
          { type: "text", content: "It is released." },
        ],
      },
    ])
    expect(screen.getByText("Read PO 4500000123")).toBeInTheDocument()
    expect(screen.getByText("A_PurchaseOrder")).toBeInTheDocument()
    expect(await screen.findByText("It is released.")).toBeInTheDocument()
    expect(screen.getByLabelText("Tool call succeeded")).toBeInTheDocument()
  })

  it("renders a failed run as an alert and a deliberate stop as a status", () => {
    renderMessages([
      {
        id: "run-error-r-1",
        role: "assistant",
        content: "❌ The agent stopped (RUN_NOT_FINISHED)",
        timestamp: AT,
      },
      {
        id: "run-error-r-2",
        role: "assistant",
        content: "⚠️ The run hit its turn limit.",
        timestamp: AT,
      },
    ])
    expect(screen.getByRole("alert")).toHaveTextContent("The agent stopped (RUN_NOT_FINISHED)")
    expect(screen.getByRole("status")).toHaveTextContent("The run hit its turn limit.")
  })
})
