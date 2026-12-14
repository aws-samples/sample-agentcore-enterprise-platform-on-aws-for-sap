// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { StrictMode } from "react"
import { act, renderHook, waitFor } from "@testing-library/react"
import { clearAllTranscripts, getTranscript } from "./transcript"
import { CHANNEL_CLOSED, useRunChat, type RunChatOptions } from "./useRunChat"

/**
 * The AppSync Events socket. It acknowledges the handshake and the subscribe as the service
 * does, unless `silent`, so a test drives only what it is about.
 */
class FakeSocket {
  static all: FakeSocket[] = []
  static silent = false
  sent: Record<string, unknown>[] = []
  closed = false
  onopen?: () => void
  onmessage?: (frame: { data: string }) => void
  onclose?: () => void
  constructor() {
    FakeSocket.all.push(this)
    queueMicrotask(() => this.onopen?.())
  }
  send(data: string) {
    const message = JSON.parse(data)
    this.sent.push(message)
    if (FakeSocket.silent) return
    const reply = { connection_init: "connection_ack", subscribe: "subscribe_success" }[
      message.type as string
    ]
    if (reply) queueMicrotask(() => this.deliver({ type: reply }))
  }
  close() {
    this.closed = true
    this.onclose?.()
  }
  deliver(message: unknown) {
    this.onmessage?.({ data: JSON.stringify(message) })
  }
}

/** The open socket subscribed to `channel`. */
async function socketOn(channel: string): Promise<FakeSocket> {
  const find = () =>
    FakeSocket.all.find(
      s => !s.closed && s.sent.some(m => m.type === "subscribe" && m.channel === channel)
    )
  await waitFor(() => expect(find()).toBeDefined())
  return find()!
}

const EVENTS = {
  httpDomain: "abc.appsync-api.us-west-2.amazonaws.com",
  realtimeDomain: "abc.appsync-realtime-api.us-west-2.amazonaws.com",
}
const API = "https://api.example/prod"

let fetchMock: ReturnType<typeof vi.fn>

/** Answer the next POST with `status` and `body`. */
function answer(status: number, body: unknown) {
  fetchMock.mockResolvedValueOnce(new Response(JSON.stringify(body), { status }))
}

function posted(index = 0): { url: string; body: Record<string, unknown>; auth: string } {
  const [url, init] = fetchMock.mock.calls[index]
  return {
    url,
    body: JSON.parse(init.body),
    auth: (init.headers as Record<string, string>).Authorization,
  }
}

function publish(
  socket: FakeSocket,
  key: string,
  runId: string,
  seq: number,
  event: Record<string, unknown>
) {
  act(() => socket.deliver({ type: "data", event: JSON.stringify({ key, runId, seq, event }) }))
}

function mount(options: Partial<RunChatOptions> = {}) {
  return renderHook(props => useRunChat(props), {
    initialProps: { api: API, events: EVENTS, getIdToken: async () => "id-token", ...options },
  })
}

/** A mounted chat whose session channel is subscribed. */
async function readyChat(options: Partial<RunChatOptions> = {}) {
  const hook = mount(options)
  const socket = await socketOn(`/runs/${hook.result.current.sessionId}`)
  await waitFor(() => expect(hook.result.current.ready).toBe(true))
  return { hook, socket }
}

beforeEach(() => {
  clearAllTranscripts()
  FakeSocket.all = []
  FakeSocket.silent = false
  fetchMock = vi.fn()
  vi.stubGlobal("WebSocket", FakeSocket)
  vi.stubGlobal("fetch", fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("useRunChat", () => {
  it("lets no turn start before the conversation's channel is subscribed", async () => {
    const hook = mount()
    expect(hook.result.current.ready).toBe(false)
    await act(() => hook.result.current.send("Which services can you read?"))
    expect(fetchMock).not.toHaveBeenCalled()

    await waitFor(() => expect(hook.result.current.ready).toBe(true))
  })

  it("posts the turn and renders the run's answer from the channel", async () => {
    const { hook, socket } = await readyChat()
    const { sessionId } = hook.result.current
    answer(202, { run_id: "r-1", session_id: sessionId, channel: `/runs/${sessionId}` })

    await act(() => hook.result.current.send("  Which services can you read?  "))
    expect(posted()).toEqual({
      url: `${API}/runs`,
      body: { session_id: sessionId, prompt: "Which services can you read?" },
      auth: "Bearer id-token",
    })
    expect(hook.result.current.isLoading).toBe(true)
    expect(hook.result.current.input).toBe("")

    publish(socket, sessionId, "r-1", 1, { type: "RUN_STARTED" })
    publish(socket, sessionId, "r-1", 2, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "API_PO",
    })
    expect(hook.result.current.isLoading).toBe(true)
    publish(socket, sessionId, "r-1", 3, { type: "RUN_FINISHED" })

    expect(hook.result.current.isLoading).toBe(false)
    expect(getTranscript(sessionId).map(m => [m.role, m.content])).toEqual([
      ["user", "Which services can you read?"],
      ["assistant", "API_PO"],
    ])
  })

  it("takes one turn at a time", async () => {
    const { hook, socket } = await readyChat()
    const { sessionId } = hook.result.current
    answer(202, { run_id: "r-1", session_id: sessionId, channel: `/runs/${sessionId}` })

    await act(async () => {
      // Both in one tick: the second must not reach the API either.
      void hook.result.current.send("first")
      void hook.result.current.send("second")
    })
    await act(() => hook.result.current.send("third, after the 202"))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(posted().body.prompt).toBe("first")

    publish(socket, sessionId, "r-1", 1, { type: "RUN_FINISHED" })
    answer(202, { run_id: "r-2", session_id: sessionId, channel: `/runs/${sessionId}` })
    await act(() => hook.result.current.send("fourth"))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it("ends the turn on a terminal frame that repeats a seq", async () => {
    const { hook, socket } = await readyChat()
    const { sessionId } = hook.result.current
    answer(202, { run_id: "r-1", session_id: sessionId, channel: `/runs/${sessionId}` })
    await act(() => hook.result.current.send("hello"))

    publish(socket, sessionId, "r-1", 1, { type: "RUN_STARTED" })
    publish(socket, sessionId, "r-1", 2, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "Hi",
    })
    // The invoker's RUN_ERROR, numbered after the one event it read.
    publish(socket, sessionId, "r-1", 2, {
      type: "RUN_ERROR",
      code: "RUN_NOT_FINISHED",
      message: "The agent stopped before it finished. Ask again.",
    })

    expect(hook.result.current.isLoading).toBe(false)
  })

  it("ends the turn on a terminal frame after a gap", async () => {
    const { hook, socket } = await readyChat()
    const { sessionId } = hook.result.current
    answer(202, { run_id: "r-1", session_id: sessionId, channel: `/runs/${sessionId}` })
    await act(() => hook.result.current.send("hello"))

    publish(socket, sessionId, "r-1", 1, { type: "RUN_STARTED" })
    publish(socket, sessionId, "r-1", 7, { type: "RUN_FINISHED" })

    expect(hook.result.current.isLoading).toBe(false)
  })

  it("ends the turn when its run ended before the 202 was read", async () => {
    const { hook, socket } = await readyChat()
    const { sessionId } = hook.result.current
    let reply!: (response: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => (reply = resolve)))

    let sent!: Promise<string | null>
    act(() => {
      sent = hook.result.current.send("hello")
    })
    publish(socket, sessionId, "r-1", 1, { type: "RUN_FINISHED" })
    await act(async () => {
      reply(
        new Response(
          JSON.stringify({ run_id: "r-1", session_id: sessionId, channel: `/runs/${sessionId}` }),
          { status: 202 }
        )
      )
      await sent
    })

    expect(hook.result.current.isLoading).toBe(false)
  })

  it("takes back a turn the API refused, in its own words", async () => {
    const { hook } = await readyChat()
    answer(403, { error: "You may not run chat-probe's agent" })

    await act(() => hook.result.current.send("hello"))

    expect(hook.result.current.error).toBe("You may not run chat-probe's agent")
    expect(hook.result.current.isLoading).toBe(false)
    expect(hook.result.current.input).toBe("hello")
    expect(getTranscript(hook.result.current.sessionId)).toEqual([])
  })

  it("says so when a subject already has a run in progress", async () => {
    const subject = { kind: "vendor", id: "v-1", label: "Vendor 100042" }
    const { hook } = await readyChat({ subject })
    answer(409, { error: "already_running", run_id: "r-other" })

    await act(() => hook.result.current.send("Change the payment terms"))

    expect(posted().body).toEqual({
      session_id: hook.result.current.sessionId,
      prompt: "Change the payment terms",
      subject,
    })
    expect(hook.result.current.error).toBe("Vendor 100042 already has a run in progress.")
    expect(hook.result.current.isLoading).toBe(false)
    expect(getTranscript("v-1")).toEqual([])
  })

  it("follows a subject's channel and renders its run in the subject's slot", async () => {
    const subject = { kind: "vendor", id: "v-1" }
    const { hook } = await readyChat({ subject })
    expect(hook.result.current.slotKey).toBe("v-1")
    answer(202, {
      run_id: "r-1",
      session_id: hook.result.current.sessionId,
      channel: "/runs/vendors/v-1",
    })

    await act(() => hook.result.current.send("Read the vendor"))
    const socket = await socketOn("/runs/vendors/v-1")
    publish(socket, "v-1", "r-1", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "Vendor read.",
    })
    publish(socket, "v-1", "r-1", 2, { type: "RUN_FINISHED" })

    expect(hook.result.current.isLoading).toBe(false)
    expect(getTranscript("v-1").map(m => m.content)).toEqual(["Read the vendor", "Vendor read."])
  })

  it("ends the turn when a stop is confirmed, and keeps it when it is not", async () => {
    const { hook } = await readyChat()
    const { sessionId } = hook.result.current
    answer(202, { run_id: "r-1", session_id: sessionId, channel: `/runs/${sessionId}` })
    await act(() => hook.result.current.send("hello"))

    answer(202, { stopped: false })
    await act(() => hook.result.current.stop())
    expect(posted(1)).toEqual({
      url: `${API}/runs/stop`,
      body: { session_id: sessionId },
      auth: "Bearer id-token",
    })
    expect(hook.result.current.isLoading).toBe(true)
    expect(hook.result.current.error).toBe(
      "Couldn't confirm the run stopped. It may still be finishing."
    )

    answer(202, { stopped: true })
    await act(() => hook.result.current.stop())
    expect(hook.result.current.isLoading).toBe(false)
  })

  it("offers no stop before the 202 names the run, and a stop then does nothing", async () => {
    const { hook } = await readyChat()
    let reply!: (response: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => (reply = resolve)))
    let sent!: Promise<string | null>
    act(() => {
      sent = hook.result.current.send("hello")
    })
    expect(hook.result.current.isLoading).toBe(true)
    expect(hook.result.current.canStop).toBe(false)
    await act(() => hook.result.current.stop())
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(hook.result.current.isLoading).toBe(true)

    const { sessionId } = hook.result.current
    await act(async () => {
      reply(
        new Response(
          JSON.stringify({ run_id: "r-1", session_id: sessionId, channel: `/runs/${sessionId}` }),
          { status: 202 }
        )
      )
      await sent
    })
    expect(hook.result.current.canStop).toBe(true)
  })

  it("drops the RUN_ERROR a confirmed stop leaves behind, even after the next run began", async () => {
    const { hook, socket } = await readyChat()
    const { sessionId } = hook.result.current
    const channel = `/runs/${sessionId}`
    answer(202, { run_id: "r-1", session_id: sessionId, channel })
    await act(() => hook.result.current.send("first"))
    publish(socket, sessionId, "r-1", 1, { type: "RUN_STARTED" })
    answer(202, { stopped: true })
    await act(() => hook.result.current.stop())
    expect(hook.result.current.isLoading).toBe(false)

    // Late, on its own: no alert, the turn stays ended.
    const stopped = { type: "RUN_ERROR", code: "RUN_NOT_FINISHED", message: "stopped early" }
    publish(socket, sessionId, "r-1", 2, stopped)
    expect(hook.result.current.isLoading).toBe(false)
    expect(getTranscript(sessionId).map(m => m.content)).toEqual(["first"])

    // Late, after the next run's frames: that run is undisturbed.
    answer(202, { run_id: "r-2", session_id: sessionId, channel })
    await act(() => hook.result.current.send("second"))
    publish(socket, sessionId, "r-2", 1, { type: "RUN_STARTED" })
    publish(socket, sessionId, "r-2", 2, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-2",
      delta: "Second answer.",
    })
    publish(socket, sessionId, "r-1", 3, stopped)
    expect(hook.result.current.isLoading).toBe(true)
    expect(getTranscript(sessionId).map(m => m.content)).toEqual([
      "first",
      "second",
      "Second answer.",
    ])
    publish(socket, sessionId, "r-2", 3, { type: "RUN_FINISHED" })
    expect(hook.result.current.isLoading).toBe(false)
  })

  it("forgets a turn whose conversation was cleared during its POST", async () => {
    const { hook } = await readyChat()
    let reply!: (response: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => (reply = resolve)))

    let sent!: Promise<string | null>
    act(() => {
      sent = hook.result.current.send("hello")
    })
    act(() => hook.result.current.clear())
    await act(async () => {
      reply(new Response(JSON.stringify({ error: "refused" }), { status: 403 }))
      await sent
    })
    expect(hook.result.current.error).toBeNull()
    expect(hook.result.current.input).toBe("")

    await waitFor(() => expect(hook.result.current.ready).toBe(true))
    answer(202, { run_id: "r-2", channel: "/runs/y" })
    await act(() => hook.result.current.send("again"))
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(hook.result.current.isLoading).toBe(true)
  })

  it("keeps a cleared turn's late 202 from ending the newer turn", async () => {
    const subject = { kind: "vendor", id: "v-1" }
    const { hook, socket } = await readyChat({ subject })
    const { sessionId } = hook.result.current
    let reply!: (response: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => (reply = resolve)))

    let first!: Promise<string | null>
    act(() => {
      first = hook.result.current.send("A")
    })
    act(() => hook.result.current.clear())
    publish(socket, "v-1", "r-A", 1, { type: "RUN_FINISHED" })
    answer(202, { run_id: "r-B", session_id: sessionId, channel: `/runs/${sessionId}` })
    await act(() => hook.result.current.send("B"))
    expect(hook.result.current.isLoading).toBe(true)

    await act(async () => {
      reply(
        new Response(
          JSON.stringify({ run_id: "r-A", session_id: sessionId, channel: `/runs/${sessionId}` }),
          { status: 202 }
        )
      )
      await first
    })
    expect(hook.result.current.isLoading).toBe(true)
  })

  it("says when the channel closed before it connected", async () => {
    FakeSocket.silent = true
    const hook = mount()
    await waitFor(() => expect(FakeSocket.all).toHaveLength(1))
    act(() => FakeSocket.all[0].close())

    expect(hook.result.current.error).toBe(CHANNEL_CLOSED)
    expect(hook.result.current.ready).toBe(false)
  })

  it("starts a new session and channel on a new conversation, even mid-turn", async () => {
    const { hook, socket } = await readyChat()
    const first = hook.result.current.sessionId
    answer(202, { run_id: "r-1", session_id: first, channel: `/runs/${first}` })
    await act(() => hook.result.current.send("hello"))
    publish(socket, first, "r-1", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "Hi",
    })

    act(() => hook.result.current.clear())

    const second = hook.result.current.sessionId
    expect(second).not.toBe(first)
    expect(hook.result.current.isLoading).toBe(false)
    expect(getTranscript(first)).toEqual([])
    await socketOn(`/runs/${second}`)
    await waitFor(() => expect(hook.result.current.ready).toBe(true))
  })
  it("follows the channels it is given from the start, and renders their runs", async () => {
    await readyChat({ follow: ["/runs/vendors/*"] })
    const prefix = await socketOn("/runs/vendors/*")
    publish(prefix, "v-9", "r-9", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-9",
      delta: "Started elsewhere.",
    })
    publish(prefix, "v-9", "r-9", 2, { type: "RUN_FINISHED" })

    expect(getTranscript("v-9").map(m => m.content)).toEqual(["Started elsewhere."])
  })

  it("renders a subject's run from its first frame when its prefix is followed", async () => {
    const subject = { kind: "vendor", id: "v-1" }
    const { hook } = await readyChat({ subject, follow: ["/runs/vendors/*"] })
    const prefix = await socketOn("/runs/vendors/*")
    let reply!: (response: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => (reply = resolve)))
    let sent!: Promise<string | null>
    act(() => {
      sent = hook.result.current.send("Read the vendor")
    })
    // The agent's first frame beats the 202 that names the run's channel.
    publish(prefix, "v-1", "r-1", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "Vendor ",
    })
    await act(async () => {
      reply(
        new Response(JSON.stringify({ run_id: "r-1", channel: "/runs/vendors/v-1" }), {
          status: 202,
        })
      )
      await sent
    })
    publish(prefix, "v-1", "r-1", 2, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "read.",
    })
    publish(prefix, "v-1", "r-1", 3, { type: "RUN_FINISHED" })

    expect(hook.result.current.isLoading).toBe(false)
    expect(getTranscript("v-1").map(m => m.content)).toEqual(["Read the vendor", "Vendor read."])
    // Under the followed prefix, so it never gets a socket of its own.
    const own = FakeSocket.all.filter(s =>
      s.sent.some(m => m.type === "subscribe" && m.channel === "/runs/vendors/v-1")
    )
    expect(own).toEqual([])
  })

  it("adds a learned channel without reopening the ones it has", async () => {
    const subject = { kind: "vendor", id: "v-1" }
    const { hook, socket } = await readyChat({ subject })
    answer(202, { run_id: "r-1", channel: "/runs/vendors/v-1" })

    await act(() => hook.result.current.send("Read the vendor"))
    await socketOn("/runs/vendors/v-1")

    expect(socket.closed).toBe(false)
    expect(FakeSocket.all).toHaveLength(2)
  })

  it("keeps one open socket per channel under StrictMode", async () => {
    renderHook(
      () =>
        useRunChat({
          api: API,
          events: EVENTS,
          getIdToken: async () => "id-token",
          follow: ["/runs/vendors/*"],
        }),
      { wrapper: StrictMode }
    )
    await socketOn("/runs/vendors/*")

    await waitFor(() => expect(FakeSocket.all.filter(s => !s.closed)).toHaveLength(2))
  })

  it("closes every socket when it unmounts", async () => {
    const { hook } = await readyChat({ follow: ["/runs/vendors/*"] })
    await socketOn("/runs/vendors/*")

    hook.unmount()

    expect(FakeSocket.all.every(s => s.closed)).toBe(true)
  })

  it("opens and closes only the channels that change", async () => {
    const { hook, socket } = await readyChat({ follow: ["/runs/vendors/*"] })
    const vendors = await socketOn("/runs/vendors/*")
    const props = { api: API, events: EVENTS, getIdToken: async () => "id-token" }

    hook.rerender({ ...props, follow: ["/runs/vendors/*", "/runs/buyers/*"] })
    const buyers = await socketOn("/runs/buyers/*")
    hook.rerender({ ...props, follow: ["/runs/buyers/*"] })

    expect(vendors.closed).toBe(true)
    expect(buyers.closed).toBe(false)
    expect(socket.closed).toBe(false)
    expect(FakeSocket.all).toHaveLength(3)
  })
  it("runs one turn per slot, side by side", async () => {
    const { hook } = await readyChat({ follow: ["/runs/vendors/*"] })
    const prefix = await socketOn("/runs/vendors/*")
    const v1 = { kind: "vendor", id: "v-1" }
    const v2 = { kind: "vendor", id: "v-2" }
    answer(202, { run_id: "r-1", channel: "/runs/vendors/v-1" })
    answer(202, { run_id: "r-2", channel: "/runs/vendors/v-2" })

    await act(() => hook.result.current.send("Read v-1", { subject: v1 }))
    await act(() => hook.result.current.send("Read v-2", { subject: v2 }))
    await act(() => hook.result.current.send("Read v-1 again", { subject: v1 }))

    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(hook.result.current.isRunning("v-1")).toBe(true)
    expect(hook.result.current.isRunning("v-2")).toBe(true)
    // Neither is on this conversation's own slot.
    expect(hook.result.current.isLoading).toBe(false)
    publish(prefix, "v-1", "r-1", 1, { type: "RUN_FINISHED" })
    expect(hook.result.current.isRunning("v-1")).toBe(false)
    expect(hook.result.current.isRunning("v-2")).toBe(true)
  })

  it("sends a turn's own prompt, body and subject, and leaves the input of a generated turn", async () => {
    const { hook } = await readyChat()
    act(() => hook.result.current.setInput("a draft"))
    const v1 = { kind: "vendor", id: "v-1", label: "Vendor 100042" }
    answer(202, { run_id: "r-1", channel: "/runs/vendors/v-1" })

    await act(() =>
      hook.result.current.send("Review vendor 100042", {
        prompt: "[earlier turns]\nReview vendor 100042",
        body: { intent: "process", session_id: "spoofed", prompt: "spoofed" },
        subject: v1,
        generated: true,
      })
    )

    expect(posted().body).toEqual({
      intent: "process",
      session_id: hook.result.current.sessionId,
      prompt: "[earlier turns]\nReview vendor 100042",
      subject: v1,
    })
    expect(hook.result.current.input).toBe("a draft")
    expect(getTranscript("v-1").map(m => m.content)).toEqual(["Review vendor 100042"])
  })

  it("keeps a silent turn's question off the transcript", async () => {
    const { hook } = await readyChat()
    const { sessionId } = hook.result.current
    answer(202, { run_id: "r-1", channel: `/runs/${sessionId}` })

    await act(() =>
      hook.result.current.send("", { prompt: "Brief the person", silent: true, generated: true })
    )

    expect(posted().body.prompt).toBe("Brief the person")
    expect(getTranscript(sessionId)).toEqual([])
    expect(hook.result.current.isLoading).toBe(true)
  })

  it("shows any other 409 in the API's own words, and answers with them", async () => {
    const subject = { kind: "vendor", id: "v-1", label: "Vendor 100042" }
    const { hook } = await readyChat({ subject })
    const standing = "An emergency stop stands, so no run starts. An administrator can lift it."
    answer(409, { error: standing, emergency_stop: { by: "admin" } })

    let refused: string | null = null
    await act(async () => {
      refused = await hook.result.current.send("Change the payment terms")
    })

    expect(refused).toBe(standing)
    expect(hook.result.current.error).toBe(standing)
    expect(hook.result.current.input).toBe("Change the payment terms")
    expect(getTranscript("v-1")).toEqual([])
  })

  it("drops a run cleared before its 202, frames that beat the 202 included", async () => {
    const subject = { kind: "vendor", id: "v-1" }
    const { hook } = await readyChat({ subject, follow: ["/runs/vendors/*"] })
    const prefix = await socketOn("/runs/vendors/*")
    let reply!: (response: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => (reply = resolve)))
    let sent!: Promise<string | null>
    act(() => {
      sent = hook.result.current.send("Read the vendor")
    })
    act(() => hook.result.current.clear())
    publish(prefix, "v-1", "r-1", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "Vendor ",
    })

    await act(async () => {
      reply(
        new Response(JSON.stringify({ run_id: "r-1", channel: "/runs/vendors/v-1" }), {
          status: 202,
        })
      )
      await sent
    })
    publish(prefix, "v-1", "r-1", 2, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "read.",
    })
    publish(prefix, "v-1", "r-1", 3, { type: "RUN_FINISHED" })

    expect(getTranscript("v-1")).toEqual([])
    expect(hook.result.current.isLoading).toBe(false)
  })

  it("drops a cleared run that ended before its 202", async () => {
    const subject = { kind: "vendor", id: "v-1" }
    const { hook } = await readyChat({ subject, follow: ["/runs/vendors/*"] })
    const prefix = await socketOn("/runs/vendors/*")
    let reply!: (response: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => (reply = resolve)))
    let sent!: Promise<string | null>
    act(() => {
      sent = hook.result.current.send("Read the vendor")
    })
    act(() => hook.result.current.clear())
    publish(prefix, "v-1", "r-1", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "Vendor read.",
    })
    publish(prefix, "v-1", "r-1", 2, { type: "RUN_FINISHED" })

    await act(async () => {
      reply(
        new Response(JSON.stringify({ run_id: "r-1", channel: "/runs/vendors/v-1" }), {
          status: 202,
        })
      )
      await sent
    })

    expect(getTranscript("v-1")).toEqual([])
    expect(hook.result.current.isLoading).toBe(false)
  })

  it("drops a cleared run's frames once its 202 names it", async () => {
    const subject = { kind: "vendor", id: "v-1" }
    const { hook } = await readyChat({ subject })
    let reply!: (response: Response) => void
    fetchMock.mockReturnValueOnce(new Promise<Response>(resolve => (reply = resolve)))
    let sent!: Promise<string | null>
    act(() => {
      sent = hook.result.current.send("Read the vendor")
    })
    act(() => hook.result.current.clear())

    await act(async () => {
      reply(
        new Response(JSON.stringify({ run_id: "r-1", channel: "/runs/vendors/v-1" }), {
          status: 202,
        })
      )
      await sent
    })
    const socket = await socketOn("/runs/vendors/v-1")
    publish(socket, "v-1", "r-1", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "Vendor read.",
    })

    expect(getTranscript("v-1")).toEqual([])
  })

  it("stops a subject's run that another tab started", async () => {
    const subject = { kind: "vendor", id: "v-1" }
    const { hook } = await readyChat({ subject, follow: ["/runs/vendors/*"] })
    const prefix = await socketOn("/runs/vendors/*")
    publish(prefix, "v-1", "r-9", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-9",
      delta: "Working",
    })
    answer(202, { stopped: true })

    await act(() => hook.result.current.stop())

    expect(posted()).toEqual({
      url: `${API}/runs/stop`,
      body: { subject },
      auth: "Bearer id-token",
    })
    const stopped = { type: "RUN_ERROR", code: "RUN_NOT_FINISHED", message: "stopped early" }
    publish(prefix, "v-1", "r-9", 2, stopped)
    expect(getTranscript("v-1").map(m => m.content)).toEqual(["Working"])
  })

  it("sends no stop with neither a turn nor a subject", async () => {
    const { hook } = await readyChat()

    await act(() => hook.result.current.stop())

    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("tells the web app of every frame, every run's end and going idle", async () => {
    const onFrame = vi.fn()
    const onRunEnd = vi.fn()
    const onIdle = vi.fn()
    await readyChat({ follow: ["/runs/vendors/*"], onFrame, onRunEnd, onIdle })
    const prefix = await socketOn("/runs/vendors/*")

    publish(prefix, "v-1", "r-1", 1, {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "m-1",
      delta: "Hi",
    })
    publish(prefix, "v-1", "r-1", 2, { type: "RUN_FINISHED" })

    expect(onFrame).toHaveBeenCalledTimes(2)
    expect(onFrame.mock.calls[1][0]).toMatchObject({ slot: "v-1", runId: "r-1", terminal: true })
    expect(onRunEnd).toHaveBeenCalledWith("v-1", "r-1")
    expect(onIdle).toHaveBeenCalledTimes(1)
  })
})
