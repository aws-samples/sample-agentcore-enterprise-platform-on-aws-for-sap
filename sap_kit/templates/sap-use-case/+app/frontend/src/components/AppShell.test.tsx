// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, beforeAll, beforeEach, expect, test, vi } from "vitest"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter } from "react-router"
import { Server } from "lucide-react"
import { AppShell } from "./AppShell"

const BRAND = { name: "chat-probe", subtitle: "SAP use case", monogram: "CH" }
const NAV = [{ to: "/", label: "SAP services", icon: Server, exact: true }]

// The panel is a lazy chunk; a slow CI runner takes well over the default 1 s to load it.
const LAZY = { timeout: 10_000 }
vi.setConfig({ testTimeout: 20_000 })

vi.mock("react-oidc-context", () => ({
  useAuth: () => ({
    user: { id_token: "id-token", profile: { email: "person@example.com" } },
    signoutRedirect: vi.fn(),
  }),
}))

/** Acknowledges the handshake as the service does, and records each subscribe. */
class Socket {
  static channels: string[] = []
  onopen?: () => void
  onmessage?: (frame: { data: string }) => void
  constructor() {
    queueMicrotask(() => this.onopen?.())
  }
  send(data: string) {
    const message = JSON.parse(data)
    if (message.type === "subscribe") Socket.channels.push(message.channel)
    const reply = { connection_init: "connection_ack", subscribe: "subscribe_success" }[
      message.type as string
    ]
    if (reply) queueMicrotask(() => this.onmessage?.({ data: JSON.stringify({ type: reply }) }))
  }
  close() {}
}

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {}
})

const CONFIG = {
  apiUrl: "https://api.example/prod/",
  name: "chat-probe",
  runEventsHttpDomain: "abc.appsync-api.us-west-2.amazonaws.com",
  runEventsRealtimeDomain: "abc.appsync-realtime-api.us-west-2.amazonaws.com",
}
const fetchMock = vi.fn(async (url: string) =>
  url === "/aws-exports.json"
    ? Response.json(CONFIG)
    : Response.json({ run_id: "r-1", channel: "/runs/x" }, { status: 202 })
)

beforeEach(() => {
  Socket.channels = []
  fetchMock.mockClear()
  vi.stubGlobal("WebSocket", Socket)
  vi.stubGlobal("fetch", fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function renderShell() {
  render(
    <MemoryRouter>
      <AppShell brand={BRAND} nav={NAV}>
        <p>page</p>
      </AppShell>
    </MemoryRouter>
  )
}

test("subscribes to the run channel the config names, then takes a question", async () => {
  renderShell()
  expect(await screen.findByText("chat-probe")).toBeInTheDocument()
  const ask = screen.getByRole("textbox", { name: "Ask the assistant" })
  await waitFor(() => expect(Socket.channels).toHaveLength(1))
  expect(Socket.channels[0]).toMatch(/^\/runs\/[0-9a-f-]{36}$/)
  await waitFor(() => expect(ask).toHaveAttribute("placeholder", "Ask the agent"))

  fireEvent.change(ask, { target: { value: "Which services can you read?" } })
  fireEvent.submit(ask)
  // The panel's module has not loaded yet: its place holds a busy panel, and the question is
  // already on its way.
  expect(screen.getByRole("complementary", { name: "Assistant" })).toHaveAttribute(
    "aria-busy",
    "true"
  )
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith("https://api.example/prod/runs", expect.anything())
  )
  // Loaded, the panel shows the question that was sent before it existed.
  expect(
    await screen.findByRole("button", { name: "Conversation menu" }, LAZY)
  ).toBeInTheDocument()
  expect(screen.getByText("Which services can you read?")).toBeInTheDocument()
})

test("⌘J goes to the ask bar of an empty conversation, and closes an open panel", async () => {
  renderShell()
  const ask = await screen.findByRole("textbox", { name: "Ask the assistant" })
  fireEvent.keyDown(window, { key: "j", metaKey: true })
  expect(ask).toHaveFocus()

  fireEvent.change(ask, { target: { value: "hello" } })
  fireEvent.submit(ask)
  expect(await screen.findByRole("complementary", { name: "Assistant" })).toBeInTheDocument()
  fireEvent.keyDown(window, { key: "j", metaKey: true })
  await waitFor(() => expect(screen.queryByRole("complementary", { name: "Assistant" })).toBeNull())
})

test("focus goes back to the ask bar when the panel closes", async () => {
  renderShell()
  const ask = await screen.findByRole("textbox", { name: "Ask the assistant" })
  fireEvent.change(ask, { target: { value: "hello" } })
  fireEvent.submit(ask)
  await screen.findByRole("textbox", { name: "Message" }, LAZY)
  fireEvent.click(screen.getByRole("button", { name: "Close the assistant" }))
  const back = await screen.findByRole("textbox", { name: "Ask the assistant" })
  await waitFor(() => expect(back).toHaveFocus())
})

test("an app without an agent has neither the ask bar nor the panel", async () => {
  // getConfig caches the first config it fetches, so load a fresh copy of the shell.
  vi.resetModules()
  const { AppShell: Fresh } = await import("./AppShell")
  fetchMock.mockImplementationOnce(async () =>
    Response.json({ apiUrl: "https://api.example/prod/", name: "no-agent" })
  )
  render(
    <MemoryRouter>
      <Fresh brand={BRAND} nav={[]}>
        <p>page</p>
      </Fresh>
    </MemoryRouter>
  )
  // The config has loaded once the page has been asked for it; the shell has no agent in it.
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/aws-exports.json"))
  expect(await screen.findByText("page")).toBeInTheDocument()
  expect(screen.queryByRole("textbox", { name: "Ask the assistant" })).toBeNull()
  fireEvent.keyDown(window, { key: "j", metaKey: true })
  expect(screen.queryByRole("complementary", { name: "Assistant" })).toBeNull()
})

test("a panel chunk that fails to load leaves a message and the rest of the shell", async () => {
  vi.resetModules()
  vi.doMock("@sap-kit/app/chat/AssistantPanel", () => {
    throw new Error("Failed to fetch dynamically imported module")
  })
  const { AppShell: Fresh } = await import("./AppShell")
  const quiet = vi.spyOn(console, "error").mockImplementation(() => {})
  render(
    <MemoryRouter>
      <Fresh brand={BRAND} nav={[]}>
        <p>page</p>
      </Fresh>
    </MemoryRouter>
  )
  const ask = await screen.findByRole("textbox", { name: "Ask the assistant" })
  await waitFor(() => expect(Socket.channels).toHaveLength(1))
  await waitFor(() => expect(ask).toHaveAttribute("placeholder", "Ask the agent"))
  fireEvent.change(ask, { target: { value: "hello" } })
  fireEvent.submit(ask)
  expect(
    await screen.findByText("The assistant could not load. Reload the page.", {}, LAZY)
  ).toBeInTheDocument()
  expect(screen.getByText("page")).toBeInTheDocument()
  quiet.mockRestore()
  vi.doUnmock("@sap-kit/app/chat/AssistantPanel")
})

test("lists the pages in the sidebar and names the open one in the header", async () => {
  renderShell()
  const main = await screen.findByRole("navigation", { name: "Main" })
  expect(within(main).getByRole("link", { name: "SAP services" })).toHaveAttribute("data-active")
  expect(screen.getAllByText("SAP services").length).toBeGreaterThan(1)
})

test("⌘K opens the menu and a second ⌘K closes it", async () => {
  renderShell()
  fireEvent.keyDown(window, { key: "k", metaKey: true })
  expect(await screen.findByRole("combobox", {}, LAZY)).toBeInTheDocument()
  fireEvent.keyDown(window, { key: "k", metaKey: true })
  await waitFor(() => expect(screen.queryByRole("combobox")).toBeNull())
})
