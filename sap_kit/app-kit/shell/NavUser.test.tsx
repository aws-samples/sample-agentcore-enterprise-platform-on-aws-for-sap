// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, beforeAll, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"

const signoutRedirect = vi.fn(async () => {})
vi.mock("react-oidc-context", () => ({
  useAuth: () => ({
    user: {
      profile: {
        email: "jane@example.com",
        given_name: "Jane",
        family_name: "Doe",
        "cognito:groups": ["probe-users"],
      },
    },
    signoutRedirect,
  }),
}))

import { getTranscript, setTranscript } from "../chat/transcript"
import { NavUser } from "./NavUser"
import { InShell, stubMatchMedia } from "./testShell"

beforeAll(stubMatchMedia)
afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const BRAND = { name: "Accounts Desk", subtitle: "SAP use case", monogram: "AD", release: "v0.1.0" }
const SETTINGS = async () => ({ client_id: "client", redirect_uri: "https://console.example/" })

it("names the account and its groups, carries the web app's items, and signs out after a confirm", async () => {
  setTranscript("slot", [{ role: "user", content: "hi", timestamp: "2026-12-09T10:00:00Z" }])
  const end = vi.fn()
  render(
    <InShell>
      <NavUser brand={BRAND} settings={SETTINGS} onSessionEnd={end} items={<span>app item</span>} />
    </InShell>
  )
  fireEvent.click(screen.getByRole("button", { name: /Jane Doe/ }))
  expect(await screen.findByText("probe-users")).toBeInTheDocument()
  expect(screen.getByText("app item")).toBeInTheDocument()

  fireEvent.click(screen.getByRole("menuitem", { name: "Sign out" }))
  expect(await screen.findByText("Any conversation with the assistant in this window is cleared.")).toBeInTheDocument()
  expect(signoutRedirect).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }))

  await waitFor(() =>
    expect(signoutRedirect).toHaveBeenCalledWith({
      extraQueryParams: { client_id: "client", logout_uri: "https://console.example/" },
    })
  )
  expect(end).toHaveBeenCalledTimes(1)
  expect(getTranscript("slot")).toEqual([])
})

it("switches the look to Fiori from Appearance, and back", async () => {
  render(
    <InShell>
      <NavUser brand={BRAND} settings={SETTINGS} />
    </InShell>
  )
  fireEvent.click(screen.getByRole("button", { name: /Jane Doe/ }))
  fireEvent.click(await screen.findByRole("menuitem", { name: "Appearance" }))
  fireEvent.click(await screen.findByRole("menuitemradio", { name: "Fiori" }))
  expect(document.documentElement.classList.contains("fiori")).toBe(true)
  expect(localStorage.getItem("ui.skin")).toBe("fiori")

  fireEvent.click(screen.getByRole("menuitemradio", { name: "Default" }))
  expect(document.documentElement.classList.contains("fiori")).toBe(false)
  localStorage.removeItem("ui.skin")
})
