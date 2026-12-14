// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from "react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { act, cleanup, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, useLocation } from "react-router"

const provided = vi.fn()
vi.mock("react-oidc-context", () => ({
  AuthProvider: (props: { children: ReactNode } & Record<string, unknown>) => {
    provided(props)
    return <>{props.children}</>
  },
  useAuth: () => ({ isLoading: false, isAuthenticated: true, signinRedirect: vi.fn() }),
  useAutoSignin: () => ({ error: undefined }),
}))

import { AuthProvider } from "./AuthProvider"

const BRAND = { name: "Accounts Desk", subtitle: "SAP use case", monogram: "AD" }
const SETTINGS = {
  authority: "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_pool",
  client_id: "client",
  redirect_uri: "https://console.example/",
  post_logout_redirect_uri: "https://console.example/",
}

function Where() {
  const at = useLocation()
  return <p>at {at.pathname + at.search}</p>
}

function renderAuth(settings: () => Promise<typeof SETTINGS>, entry = "/") {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <AuthProvider settings={settings} brand={BRAND}>
        <Where />
      </AuthProvider>
    </MemoryRouter>
  )
}

beforeEach(() => {
  window.sessionStorage.clear()
  window.localStorage.clear()
  vi.spyOn(console, "error").mockImplementation(() => {})
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  provided.mockClear()
})

it("signs in against the deployment's settings, with both stores in sessionStorage", async () => {
  renderAuth(async () => SETTINGS)
  expect(await screen.findByText("at /")).toBeInTheDocument()
  const props = provided.mock.calls.at(-1)![0]
  expect(props).toMatchObject({ ...SETTINGS, response_type: "code", automaticSilentRenew: true })
  await props.userStore.set("u", "token")
  await props.stateStore.set("s", "verifier")
  expect(window.localStorage.length).toBe(0)
  expect(window.sessionStorage.length).toBe(2)
})

it("renders no provider and no page when the settings cannot be read", async () => {
  renderAuth(() => Promise.reject(new Error("404")))
  expect(await screen.findByText("Failed to load authentication configuration")).toBeInTheDocument()
  expect(provided).not.toHaveBeenCalled()
  expect(screen.queryByText(/^at /)).toBeNull()
})

it("refuses settings without an authority, rather than signing in against a default", async () => {
  renderAuth(async () => ({ ...SETTINGS, authority: "" }))
  expect(await screen.findByText("Failed to load authentication configuration")).toBeInTheDocument()
  expect(provided).not.toHaveBeenCalled()
})

it("returns to the remembered page after the callback, without its code and state", async () => {
  window.sessionStorage.setItem("console.returnTo", "/orders?id=1")
  renderAuth(async () => SETTINGS, "/?code=abc&state=xyz")
  await waitFor(() => expect(provided).toHaveBeenCalled())
  act(() => (provided.mock.calls.at(-1)![0].onSigninCallback as () => void)())
  expect(await screen.findByText("at /orders?id=1")).toBeInTheDocument()
})
