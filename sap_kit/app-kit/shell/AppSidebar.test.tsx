// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { Inbox, LayoutGrid } from "lucide-react"
import { AppHeader } from "./AppHeader"
import { AppSidebar } from "./AppSidebar"
import { InShell, stubMatchMedia } from "./testShell"

beforeAll(stubMatchMedia)
afterEach(cleanup)

const BRAND = { name: "Accounts Desk", subtitle: "SAP use case", monogram: "AD" }

describe("AppSidebar", () => {
  it("shows the brand, the web app's groups, and which page is open", () => {
    render(
      <InShell path="/reports/ap">
        <AppSidebar
          brand={BRAND}
          home="/cases"
          groups={[
            { items: [{ label: "Cases", to: "/cases", icon: Inbox, badge: { text: "3", label: "3 need you" } }] },
            {
              label: "Reports",
              items: [
                { label: "All reports", to: "/reports", icon: LayoutGrid, exact: true },
                { label: "AP", to: "/reports/ap", extra: <span>sandbox</span> },
              ],
            },
            { label: "Monitoring", items: [] },
          ]}
          footer={<p>footer</p>}
        />
      </InShell>
    )
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /Accounts Desk/ })).toHaveAttribute("href", "/cases")
    expect(screen.getByText("AD")).toBeInTheDocument()
    expect(screen.getByLabelText("3 need you")).toHaveTextContent("3")
    expect(screen.getByRole("link", { name: /^AP\b/ })).toHaveAttribute("data-active")
    expect(screen.getByRole("link", { name: "All reports" })).not.toHaveAttribute("data-active")
    expect(screen.getByText("sandbox")).toBeInTheDocument()
    expect(screen.queryByText("Monitoring")).toBeNull()
    expect(screen.getByText("footer")).toBeInTheDocument()
  })

  it("opens a page elsewhere in a new tab, without the opener", () => {
    render(
      <InShell>
        <AppSidebar
          brand={BRAND}
          home="/"
          groups={[{ label: "Monitoring", items: [{ label: "Dashboard", href: "https://console.aws.amazon.com/cloudwatch/" }] }]}
        />
      </InShell>
    )
    const link = screen.getByRole("link", { name: "Dashboard" })
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
  })
})

describe("AppHeader", () => {
  it("shows the trail, links all but the last, and offers search only when the web app has it", () => {
    const onSearch = vi.fn()
    const { rerender } = render(
      <InShell>
        <AppHeader crumbs={[{ label: "Reports", to: "/reports" }, { label: "AP" }]} onSearch={onSearch} searchLabel="Search the web app" />
      </InShell>
    )
    expect(screen.getByRole("link", { name: "Reports" })).toHaveAttribute("href", "/reports")
    // The last crumb is the current page: base-ui renders it as a link-role span with no href.
    expect(screen.getByText("AP")).not.toHaveAttribute("href")
    fireEvent.click(screen.getByRole("button", { name: /Search the web app/ }))
    expect(onSearch).toHaveBeenCalled()

    rerender(
      <InShell>
        <AppHeader crumbs={[]} />
      </InShell>
    )
    expect(screen.queryByRole("button", { name: /Search/ })).toBeNull()
  })
})
