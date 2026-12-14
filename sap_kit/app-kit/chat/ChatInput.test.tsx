// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen } from "@testing-library/react"
import { ChatInput } from "./ChatInput"

function renderInput(over: Partial<Parameters<typeof ChatInput>[0]> = {}) {
  const props = {
    input: "Which services can you read?",
    setInput: vi.fn(),
    handleSubmit: vi.fn(e => e.preventDefault()),
    isLoading: false,
    onStop: vi.fn(),
    ...over,
  }
  render(<ChatInput {...props} />)
  return props
}

describe("ChatInput", () => {
  it("sends on Enter and keeps Shift+Enter for a new line", () => {
    const props = renderInput()
    const box = screen.getByRole("textbox")
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true })
    expect(props.handleSubmit).not.toHaveBeenCalled()
    fireEvent.keyDown(box, { key: "Enter" })
    expect(props.handleSubmit).toHaveBeenCalledTimes(1)
  })

  it("does not send on the Enter that confirms an IME composition", () => {
    const props = renderInput()
    const box = screen.getByRole("textbox")
    fireEvent.keyDown(box, { key: "Enter", isComposing: true })
    expect(props.handleSubmit).not.toHaveBeenCalled()
    fireEvent.keyDown(box, { key: "Enter" })
    expect(props.handleSubmit).toHaveBeenCalledTimes(1)
  })

  it("keeps Stop off until the run can be stopped", () => {
    const props = renderInput({ isLoading: true, canStop: false })
    const stop = screen.getByRole("button", { name: "Stop" })
    expect(stop).toBeDisabled()
    fireEvent.click(stop)
    expect(props.onStop).not.toHaveBeenCalled()
  })

  it("names the box and holds Send back until the agent is ready", () => {
    renderInput({ notReady: true, placeholder: "Connecting to the agent…" })
    expect(screen.getByRole("textbox", { name: "Message" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled()
  })

  it("gives the box focus back when the turn ends", () => {
    const props = {
      input: "q",
      setInput: vi.fn(),
      handleSubmit: vi.fn(),
      isLoading: true,
    }
    const { rerender } = render(<ChatInput {...props} />)
    rerender(<ChatInput {...props} isLoading={false} />)
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveFocus()
  })

  it("offers no Send for an empty question", () => {
    renderInput({ input: "  " })
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled()
  })

  it("takes no question while a turn is in flight, and offers Stop", () => {
    const props = renderInput({ isLoading: true })
    expect(screen.getByRole("textbox")).toBeDisabled()
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    expect(props.onStop).toHaveBeenCalledTimes(1)
  })
})
