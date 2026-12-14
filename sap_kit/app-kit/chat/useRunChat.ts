// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useReducer, useRef, useState } from "react"
import { subscribeRunEvents } from "../run/channel.ts"
import { RunFollower, type RunFollowerHost } from "../run/runFollower.ts"
import { clearTranscript, getTranscript, setTranscript } from "./transcript"

/** What a run is about. The kit never reads `kind`; the use case's hooks do. */
export interface Subject {
  kind: string
  id: string
  label?: string
}

export interface RunChatOptions {
  /** The app's API, without a trailing slash (`aws-exports.json` `apiUrl`). */
  api?: string
  /** The run channel (`aws-exports.json` `runEventsHttpDomain`, `runEventsRealtimeDomain`). */
  events?: { httpDomain: string; realtimeDomain: string }
  /**
   * The signed-in person's id token. The API's authorizer and the channel's Cognito
   * provider both take the id token, not the access token.
   */
  getIdToken: () => Promise<string | undefined>
  /** What the conversation is about. Without one, the conversation is this tab's own. */
  subject?: Subject | null
  /**
   * Channels to follow from the mount, before any turn: `/runs/<prefix>/*` renders every
   * run under the prefix from its first frame, whoever started it. A subject's channel
   * under one of these is never opened on its own.
   */
  follow?: readonly string[]
  /** Every frame, once it is rendered, on any slot. */
  onFrame?: RunFollowerHost["onFrame"]
  /** A run's terminal frame, on any slot, whoever started the run. */
  onRunEnd?: RunFollowerHost["onRunEnd"]
  /** No run is being rendered any more, on any slot. */
  onIdle?: RunFollowerHost["onIdle"]
}

/**
 * What the chat's components read: a `RunChat`, or an app's own hook over one that adds
 * fields of its own. `subject` and `canStop` may be left out: no subject badge, and Stop
 * always offered.
 */
export interface ChatState {
  input: string
  setInput: (input: string) => void
  isLoading: boolean
  ready: boolean
  error: string | null
  slotKey: string
  send: (text: string) => unknown
  stop: () => unknown
  clear: () => void
  subject?: Subject | null
  canStop?: boolean
}

/** One turn's own wire and screen. `send(text)` alone is a question the person typed. */
export interface Turn {
  /** What the agent is sent, when it differs from what the transcript shows. */
  prompt?: string
  /** More of `POST /runs`' body, for the use case's own fields. The kit's fields win. */
  body?: Record<string, unknown>
  /**
   * What this turn is about, when it is not the conversation's subject. `null` runs it on
   * this tab's session.
   */
  subject?: Subject | null
  /** The app wrote the text, not the person: the input is left alone, before and after. */
  generated?: boolean
  /** The question does not go into the transcript. */
  silent?: boolean
}

export interface RunChat {
  input: string
  setInput: (value: string) => void
  /** A turn is in flight on `slotKey`. Sending there stays off until its run ends. */
  isLoading: boolean
  /** A turn is in flight on `slot`: one turn per slot, and several slots at once. */
  isRunning: (slot: string) => boolean
  /** The turn on `slotKey` has a run the API named, so a stop can reach it. */
  canStop: boolean
  /** The API is known and this tab's session channel is subscribed. */
  ready: boolean
  error: string | null
  /** The transcript slot (`useTranscript(slotKey)`): the subject's id, else `sessionId`. */
  slotKey: string
  /** This tab's conversation, a UUID; its channel is `/runs/<sessionId>`. */
  sessionId: string
  subject: Subject | null
  /** Start a turn. Null when it started or nothing was sent, else the refusal `error` shows. */
  send: (text: string, turn?: Turn) => Promise<string | null>
  /**
   * Stop the run on `slotKey`. With a subject it reaches the subject's run, whoever started
   * it; without one, only this tab's turn.
   */
  stop: () => Promise<void>
  /** A new conversation: empties the slot and, without a subject, starts a new session. */
  clear: () => void
}

export const CHANNEL_CLOSED =
  "The live run channel closed before it connected, so answers cannot show here. Reload to try again."
const NOT_CONFIRMED = "Couldn't confirm the run stopped. It may still be finishing."
const NONE: readonly string[] = []

/** A turn in flight, and the run it waits on once its 202 names it. */
interface Pending {
  runId: string | null
  sessionId: string
  subject: Subject | null
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/** Whether `channel` sits one segment under one of `follow`'s `/<...>/*` channels. */
function covered(channel: string, follow: readonly string[]): boolean {
  return follow.some(f => {
    if (!f.endsWith("/*")) return false
    const base = f.slice(0, -1)
    return channel.startsWith(base) && !channel.slice(base.length).includes("/")
  })
}

/**
 * The app's conversation with its use case's agent.
 *
 * A turn is `POST /runs`; its answer arrives on the run's channel and the follower
 * renders it into the transcript store (`./transcript.ts`). A turn ends on its run's
 * RUN_FINISHED or RUN_ERROR, whatever its `seq` (`RunFollower.accept`), and no second
 * turn starts on its slot before it does: a run without a subject claims nothing on the
 * server, so a second send would put two runs on one runtime session. Turns on different
 * slots, a subject each, run side by side.
 *
 * The session is per tab and per hook, never stored: a reload starts a new conversation.
 */
export function useRunChat({
  api,
  events,
  getIdToken,
  subject = null,
  follow = NONE,
  onFrame,
  onRunEnd,
  onIdle,
}: RunChatOptions): RunChat {
  const [input, setInput] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID())
  const [subscribed, setSubscribed] = useState(false)
  // Subject channels learned from a 202, followed for the hook's life.
  const [learned, setLearned] = useState<string[]>([])
  // The turns in flight, by slot. A ref, so a second send in the same tick sees the first;
  // `rerender` shows each change.
  const turns = useRef(new Map<string, Pending>())
  const [, rerender] = useReducer((n: number) => n + 1, 0)

  const tokenRef = useRef(getIdToken)
  tokenRef.current = getIdToken
  const host = useRef({ onFrame, onRunEnd, onIdle })
  host.current = { onFrame, onRunEnd, onIdle }
  // Runs whose terminal frame has arrived: the frame can beat the 202 that names the run.
  const ended = useRef(new Set<string>())

  /** End `slot`'s turn, or, given `turn`, only if it is still the one there. */
  const endTurn = useCallback((slot: string, turn?: Pending) => {
    const current = turns.current.get(slot)
    if (!current || (turn && current !== turn)) return
    turns.current.delete(slot)
    rerender()
  }, [])

  const [follower] = useState(
    () =>
      new RunFollower({
        readTranscript: getTranscript,
        writeTranscript: setTranscript,
        onFrame: frame => host.current.onFrame?.(frame),
        onIdle: () => host.current.onIdle?.(),
        onRunEnd: (slot, runId) => {
          ended.current.add(runId)
          const turn = turns.current.get(slot)
          if (turn?.runId === runId) endTurn(slot, turn)
          host.current.onRunEnd?.(slot, runId)
        },
      })
  )

  const session = `/runs/${sessionId}`
  const followRef = useRef(follow)
  followRef.current = follow
  // Every channel to keep open, as one string, so the effect below runs only when the set
  // changes. A learned channel under a followed prefix is open already.
  const wanted = [
    ...new Set([session, ...follow, ...learned.filter(c => !covered(c, follow))]),
  ].join(" ")
  const httpDomain = events?.httpDomain
  const realtimeDomain = events?.realtimeDomain
  // One socket per channel, kept across renders: a channel added or dropped opens or closes
  // its own socket and leaves the others streaming.
  // ponytail: one socket per channel; multiplex subscribes on one socket if an app
  // follows enough prefixes that the sockets cost.
  const sockets = useRef(new Map<string, { close(): void }>())

  useEffect(() => {
    const open = sockets.current
    return () => {
      for (const socket of open.values()) socket.close()
      open.clear()
    }
  }, [httpDomain, realtimeDomain])

  useEffect(() => {
    if (!httpDomain || !realtimeDomain) return
    const open = sockets.current
    const channels = wanted.split(" ")
    for (const [channel, socket] of open) {
      if (channels.includes(channel)) continue
      socket.close()
      open.delete(channel)
    }
    for (const channel of channels) {
      if (open.has(channel)) continue
      if (channel === session) setSubscribed(false)
      let live = true
      let connected = false
      const subscription = subscribeRunEvents({
        httpDomain,
        realtimeDomain,
        channel,
        getIdToken: () => tokenRef.current(),
        onEvent: envelope => follower.accept(envelope),
        onStatus: status => {
          if (!live) return
          if (status === "subscribed") {
            connected = true
            setError(e => (e === CHANNEL_CLOSED ? null : e))
          }
          if (channel === session) setSubscribed(status === "subscribed")
          if (status === "closed" && !connected) setError(CHANNEL_CLOSED)
        },
      })
      open.set(channel, {
        close: () => {
          live = false
          subscription.close()
        },
      })
    }
  }, [wanted, session, httpDomain, realtimeDomain, follower])

  const ready = Boolean(api) && subscribed
  const slotKey = subject?.id ?? sessionId

  const post = useCallback(
    async (path: string, body: object) => {
      const response = await fetch(`${api}${path}`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${(await tokenRef.current()) ?? ""}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
      })
      const answer = await response.json().catch(() => ({}))
      return { response, answer: answer as Record<string, unknown> }
    },
    [api]
  )

  const send = useCallback(
    async (text: string, turn: Turn = {}): Promise<string | null> => {
      const shown = text.trim()
      const prompt = (turn.prompt ?? shown).trim()
      const about = turn.subject === undefined ? subject : turn.subject
      const slot = about?.id ?? sessionId
      // Claimed before the first await, so a second send in the same tick is refused too.
      if (!prompt || !ready || turns.current.has(slot)) return null
      const pending: Pending = { runId: null, sessionId, subject: about }
      turns.current.set(slot, pending)
      rerender()
      setError(null)
      if (!turn.generated) setInput("")
      const asked = { role: "user" as const, content: shown, timestamp: new Date().toISOString() }
      follower.takeOver(slot)
      if (shown && !turn.silent) setTranscript(slot, prev => [...prev, asked])
      // The turn never reached the agent: take it back, and keep what was typed.
      const refuse = (reason: string): string | null => {
        if (turns.current.get(slot) !== pending) return null
        setTranscript(slot, prev => prev.filter(m => m !== asked))
        if (!turn.generated) setInput(current => current || shown)
        setError(reason)
        endTurn(slot, pending)
        return reason
      }
      try {
        const { response, answer } = await post("/runs", {
          ...turn.body,
          session_id: sessionId,
          prompt,
          ...(about ? { subject: about } : {}),
        })
        // Only this 409 is the kit's own sentence. Any other refusal (a standing stop, say)
        // is the API's.
        if (response.status === 409 && answer.error === "already_running") {
          return refuse(
            `${about?.label || about?.id || "This conversation"} already has a run in progress.`
          )
        }
        if (response.status !== 202 || typeof answer.run_id !== "string") {
          return refuse(
            typeof answer.error === "string"
              ? answer.error
              : `The run did not start (${response.status}).`
          )
        }
        const runId = answer.run_id
        const channel = typeof answer.channel === "string" ? answer.channel : ""
        // A channel under one followed from the start is open already.
        if (about && channel && channel !== session && !covered(channel, followRef.current)) {
          setLearned(prev => (prev.includes(channel) ? prev : [...prev, channel]))
        }
        if (turns.current.get(slot) !== pending) {
          // Cleared while its POST was out. The run goes on, but none of it shows here: what
          // reached the screen before this 202 goes, unless a newer turn holds the slot, and
          // nothing after it renders.
          // A run that already ended is no longer the follower's, but its output is on screen.
          const onScreen = follower.runOn(slot) === runId
          if (onScreen) follower.dismiss(slot)
          if ((onScreen || ended.current.has(runId)) && !turns.current.has(slot)) {
            clearTranscript(slot)
          }
          follower.end(slot, runId)
          return null
        }
        if (ended.current.has(runId)) endTurn(slot, pending)
        else {
          pending.runId = runId
          rerender()
        }
        return null
      } catch (failure) {
        return refuse(`The run did not start: ${messageOf(failure)}`)
      }
    },
    [ready, sessionId, subject, session, follower, post, endTurn]
  )

  const stop = useCallback(async () => {
    const slot = slotKey
    const pending = turns.current.get(slot)
    // Until the 202 names this tab's run there is nothing to stop: a stop now would end the
    // turn while the run starts anyway. With no turn here, only a subject's run can be
    // found, by its subject.
    if (!api || (pending ? !pending.runId : !subject)) return
    const where = pending ?? { runId: null, sessionId, subject }
    try {
      const { response, answer } = await post(
        "/runs/stop",
        where.subject ? { subject: where.subject } : { session_id: where.sessionId }
      )
      if (response.ok && answer.stopped === true) {
        // The invoker publishes RUN_ERROR for a stopped run: drop it and the rest.
        const runId = where.runId ?? follower.runOn(slot)
        if (runId) {
          follower.end(slot, runId)
          ended.current.add(runId)
        }
        if (pending) endTurn(slot, pending)
      } else if (response.ok) setError(NOT_CONFIRMED)
      else setError(typeof answer.error === "string" ? answer.error : NOT_CONFIRMED)
    } catch (failure) {
      setError(`Couldn't stop the run: ${messageOf(failure)}`)
    }
  }, [api, slotKey, subject, sessionId, post, endTurn, follower])

  const clear = useCallback(() => {
    const slot = slotKey
    const runId = turns.current.get(slot)?.runId
    // The run goes on: nothing more of it renders here. Dismissed first, so ending it adds
    // nothing to the slot.
    follower.dismiss(slot)
    if (runId) follower.end(slot, runId)
    clearTranscript(slot)
    setError(null)
    endTurn(slot)
    // A new session keeps the old run, if one is still going, off the next turn's.
    if (!subject) setSessionId(crypto.randomUUID())
  }, [follower, slotKey, subject, endTurn])

  const current = turns.current.get(slotKey)
  return {
    input,
    setInput,
    isLoading: current !== undefined,
    isRunning: (slot: string) => turns.current.has(slot),
    canStop: Boolean(current?.runId),
    ready,
    error,
    slotKey,
    sessionId,
    subject,
    send,
    stop,
    clear,
  }
}
