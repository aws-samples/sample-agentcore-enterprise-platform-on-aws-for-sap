// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { StopControl, type StopApi } from "./StopControl"

afterEach(cleanup)

const STOOD = {
  stands: true,
  stopped_at: 1765368000,
  stopped_by: "console:p-1",
  reason: "SAP is returning wrong values.",
}

/** A fake API holding the stop; `fail` makes every write refuse with that message. */
function fakeApi(initial: object, fail?: string) {
  let state: object = initial
  const api = vi.fn(async (_path: string, init?: { method: string; body?: unknown }) => {
    if (!init) return state
    if (fail) throw new Error(fail)
    const { reason } = init.body as { reason: string }
    state = init.method === "POST" ? { ...STOOD, reason } : { ...state, stands: false }
    return { stands: init.method === "POST" }
  })
  return api as typeof api & StopApi
}

describe("StopControl", () => {
  it("pulls the stop with a reason, then says who stopped it and why", async () => {
    const api = fakeApi({ stands: false })
    render(<StopControl api={api} />)
    fireEvent.click(await screen.findByRole("button", { name: "Emergency stop" }))
    const stop = await screen.findByRole("button", { name: "Stop every run" })
    expect(stop).toBeDisabled()
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "  Wrong values.  " } })
    fireEvent.click(stop)
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith("/stop", { method: "POST", body: { reason: "Wrong values." } })
    )
    expect(await screen.findByText(/console:p-1 stopped every run/)).toBeInTheDocument()
    expect(screen.getByText(/Wrong values\. Nothing new starts until someone clears the stop\./)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Clear the stop" })).toBeInTheDocument()
  })

  it("clears a standing stop with a reason", async () => {
    const api = fakeApi(STOOD)
    render(<StopControl api={api} />)
    fireEvent.click(await screen.findByRole("button", { name: "Clear the stop" }))
    fireEvent.change(await screen.findByLabelText("Reason"), { target: { value: "SAP is fixed" } })
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Clear the stop" }))
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith("/stop", { method: "DELETE", body: { reason: "SAP is fixed" } })
    )
    expect(await screen.findByRole("button", { name: "Emergency stop" })).toBeInTheDocument()
  })

  it("says plainly when the stop could not be read, naming no one, and offers Clear", async () => {
    const unreadable = { stands: true, unreadable: true, reason: "the emergency stop could not be read" }
    render(<StopControl api={fakeApi(unreadable)} />)
    expect(
      await screen.findByText(/could not be read, so every run is refused until it reads again/)
    ).toBeInTheDocument()
    expect(screen.queryByText(/stopped every run/)).toBeNull()
    expect(screen.getByRole("button", { name: "Clear the stop" })).toBeInTheDocument()
  })

  it("reads the stop again when the window regains focus", async () => {
    const api = fakeApi({ stands: false })
    render(<StopControl api={api} />)
    await screen.findByRole("button", { name: "Emergency stop" })
    await api("/stop", { method: "POST", body: { reason: "Pulled elsewhere" } })
    fireEvent.focus(window)
    expect(await screen.findByText(/Pulled elsewhere\. Nothing new starts/)).toBeInTheDocument()
  })

  it("refuses a reason over 500 characters", async () => {
    render(<StopControl api={fakeApi({ stands: false })} />)
    fireEvent.click(await screen.findByRole("button", { name: "Emergency stop" }))
    fireEvent.change(await screen.findByLabelText("Reason"), { target: { value: "x".repeat(501) } })
    expect(screen.getByText("At most 500 characters.")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Stop every run" })).toBeDisabled()
  })

  it("shows the API's refusal in the dialog", async () => {
    render(<StopControl api={fakeApi({ stands: false }, "the emergency stop is not configured")} />)
    fireEvent.click(await screen.findByRole("button", { name: "Emergency stop" }))
    fireEvent.change(await screen.findByLabelText("Reason"), { target: { value: "Wrong values" } })
    fireEvent.click(screen.getByRole("button", { name: "Stop every run" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("the emergency stop is not configured")
  })

  it("still offers the stop when its state cannot be read", async () => {
    const api = vi.fn(async () => {
      throw new Error("the approvals store cannot be read now")
    }) as unknown as StopApi
    render(<StopControl api={api} />)
    expect(await screen.findByText(/cannot be read now/)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Emergency stop" })).toBeInTheDocument()
  })
})
