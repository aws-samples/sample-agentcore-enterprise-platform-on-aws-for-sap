// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useState } from "react"
import { afterEach, beforeAll, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, useLocation } from "react-router"
import { CommandMenu, type CommandSection } from "./CommandMenu"

beforeAll(() => {
  // cmdk scrolls the selected item into view, and measures its list; jsdom has neither.
  Element.prototype.scrollIntoView ??= () => {}
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver
})
afterEach(cleanup)

function Where() {
  const at = useLocation()
  return <p>at {at.pathname}</p>
}

function Menu({ sections, onAsk }: { sections: CommandSection[]; onAsk?: (q: string) => void }) {
  const [open, setOpen] = useState(true)
  const [query, setQuery] = useState("")
  return (
    <MemoryRouter>
      <CommandMenu open={open} onOpenChange={setOpen} query={query} onQueryChange={setQuery} sections={sections} onAsk={onAsk} />
      <Where />
      <p>query {JSON.stringify(query)}</p>
    </MemoryRouter>
  )
}

const PAGES: CommandSection = { heading: "Pages", entries: [{ value: "Orders", label: "Orders", to: "/orders" }] }

it("goes to a page, closes, and clears what was typed", async () => {
  render(<Menu sections={[PAGES, { heading: "Nothing", entries: [] }]} />)
  expect(screen.queryByText("Nothing")).toBeNull()
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "ord" } })
  fireEvent.click(await screen.findByText("Orders"))
  expect(screen.getByText("at /orders")).toBeInTheDocument()
  expect(screen.getByText('query ""')).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByRole("combobox")).toBeNull())
})

it("runs an entry's own action when it has no page", async () => {
  const refresh = vi.fn()
  render(<Menu sections={[{ heading: "Actions", entries: [{ value: "Refresh", label: "Refresh", onSelect: refresh }] }]} />)
  fireEvent.click(await screen.findByText("Refresh"))
  expect(refresh).toHaveBeenCalledTimes(1)
})

it("offers to ask the assistant about what was typed, only when the web app has one", async () => {
  const onAsk = vi.fn()
  const { unmount } = render(<Menu sections={[PAGES]} onAsk={onAsk} />)
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "late invoices" } })
  fireEvent.click(await screen.findByText(/Ask the assistant about/))
  expect(onAsk).toHaveBeenCalledWith("late invoices")
  unmount()

  render(<Menu sections={[PAGES]} />)
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "late invoices" } })
  expect(screen.queryByText(/Ask the assistant about/)).toBeNull()
})
