// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { BrowserRouter } from "react-router"

const signinRedirect = vi.fn()
let authState: {
  isLoading: boolean
  isAuthenticated: boolean
  error?: Error
  signinRedirect: typeof signinRedirect
}

// `useAutoSignin` reads the auth context through its own module-local `useAuth`, which a
// mocked export cannot reach, so it is stubbed: the redirect and its one-attempt latch
// belong to the library. These tests hold what the component decides.
vi.mock("react-oidc-context", () => ({
  useAuth: () => authState,
  useAutoSignin: vi.fn(() => ({ error: authState.error })),
}))

import { useAutoSignin } from "react-oidc-context"
import { getTranscript, setTranscript } from "../chat/transcript"
import { takeReturnPath } from "./auth"
import { AutoSignin } from "./AutoSignin"

const BRAND = { name: "Accounts Desk", subtitle: "SAP use case", monogram: "AD" }

function renderShell(onSessionEnd?: () => void) {
  return render(
    <BrowserRouter>
      <AutoSignin brand={BRAND} onSessionEnd={onSessionEnd}>
        <div>workspace</div>
      </AutoSignin>
    </BrowserRouter>
  )
}

beforeEach(() => {
  authState = { isLoading: false, isAuthenticated: false, signinRedirect }
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  window.history.pushState({}, "", "/")
})

describe("AutoSignin", () => {
  it("hands a signed-out load to the IdP instead of offering a sign-in card", async () => {
    const { container } = renderShell()
    expect(await screen.findByText(/Signing you in to Accounts Desk/)).toBeInTheDocument()
    expect(useAutoSignin).toHaveBeenCalled()
    expect(screen.queryByRole("button")).toBeNull()
    expect(screen.queryByText("workspace")).toBeNull()
    expect(container.querySelector(".animate-spin")).not.toBeNull()
  })

  it("holds the routes while the URL is still the sign-in callback", async () => {
    authState = { isLoading: false, isAuthenticated: true, signinRedirect }
    window.history.pushState({}, "", "/?code=abc&state=xyz")
    renderShell()
    expect(await screen.findByRole("status")).toBeInTheDocument()
    expect(screen.queryByText("workspace")).toBeNull()
    cleanup()

    window.history.pushState({}, "", "/orders/1")
    renderShell()
    expect(await screen.findByText("workspace")).toBeInTheDocument()
  })

  it("remembers a deep link opened while signed out, for the callback to return to", async () => {
    window.history.pushState({}, "", "/orders?id=5100001013")
    window.sessionStorage.clear()
    renderShell()
    await screen.findByRole("status")
    expect(takeReturnPath()).toBe("/orders?id=5100001013")
  })

  it("keeps the workspace up when a background token renewal fails", async () => {
    authState = { ...authState, isAuthenticated: true, error: new Error("renew failed") }
    renderShell()
    expect(await screen.findByText("workspace")).toBeInTheDocument()
    expect(screen.queryByText("Sign-in failed")).toBeNull()
  })

  it("offers a retry when the sign-in itself failed", async () => {
    authState = { ...authState, error: new Error("state mismatch") }
    renderShell()
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }))
    expect(screen.getByText("state mismatch")).toBeInTheDocument()
    expect(signinRedirect).toHaveBeenCalledTimes(1)
    expect(screen.getByText("Forgot your password?")).toBeInTheDocument()
  })

  it("wipes the chat and the web app's state when a signed-in session ends", async () => {
    setTranscript("slot", [{ role: "user", content: "hi", timestamp: "2026-12-09T10:00:00Z" }])
    const end = vi.fn()
    authState = { isLoading: false, isAuthenticated: true, signinRedirect }
    const { rerender } = renderShell(end)
    await screen.findByText("workspace")
    expect(end).not.toHaveBeenCalled()

    authState = { isLoading: false, isAuthenticated: false, signinRedirect }
    rerender(
      <BrowserRouter>
        <AutoSignin brand={BRAND} onSessionEnd={end}>
          <div>workspace</div>
        </AutoSignin>
      </BrowserRouter>
    )
    expect(end).toHaveBeenCalledTimes(1)
    expect(getTranscript("slot")).toEqual([])
  })
})
