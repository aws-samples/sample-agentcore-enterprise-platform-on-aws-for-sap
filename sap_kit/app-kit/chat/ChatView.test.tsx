// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { ChatMessage } from "./ChatMessage"
import { ChatViewProvider } from "./ChatView"
import { ToolCallDisplay } from "./ToolCallDisplay"

afterEach(cleanup)

const MESSAGE = {
  id: "m-1",
  role: "assistant" as const,
  content: "Released.",
  timestamp: "2026-12-09T10:05:00Z",
}

it("names tool rows and times the web app's way under its provider", () => {
  render(
    <ChatViewProvider
      value={{
        toolTick: () => ({
          verb: "checked",
          subject: "vendor 17300001",
          writes: false,
          readOnly: true,
        }),
        Time: ({ at }) => <span>at {at}</span>,
      }}
    >
      <ToolCallDisplay name="t___check_vendor_risk" args="{}" status="complete" />
      <ChatMessage message={MESSAGE} />
    </ChatViewProvider>
  )
  expect(screen.getByText("checked")).toBeInTheDocument()
  expect(screen.getByText("vendor 17300001")).toBeInTheDocument()
  expect(screen.getByText("at 2026-12-09T10:05:00Z")).toBeInTheDocument()
})

it("falls back to the kit's verbs and a <time> stamp without one", () => {
  const { container } = render(
    <>
      <ToolCallDisplay name="t___odata_read" args='{"entity_set":"A_Supplier"}' status="complete" />
      <ChatMessage message={MESSAGE} />
    </>
  )
  expect(screen.getByText("read")).toBeInTheDocument()
  expect(container.querySelector('time[datetime="2026-12-09T10:05:00Z"]')).not.toBeNull()
})
