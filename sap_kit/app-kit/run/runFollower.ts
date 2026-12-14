// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { RunEventEnvelope } from "./channel.ts"
import {
  reduceAguiEvent,
  spliceTurnIntoHistory,
  type AguiEvent,
  type AguiProjection,
} from "./reducer.ts"
import type { Message } from "./types.ts"

/**
 * The run protocol, as a plain object: envelopes in, transcript writes out.
 *
 * Everything the wire forces on a subscriber lives here: `seq` dedup, out-of-order
 * buffering, per-run projections, the splice onto whatever is already on screen, and the
 * suppression of a run the person dismissed. AppSync Events guarantees neither ordering
 * nor at-most-once delivery (`./channel.ts`), and the reducer's text deltas append rather
 * than assign (`./reducer.ts`), so any client that renders a run token by token needs all
 * of it.
 *
 * A "slot" is the envelope's `key`, the channel's last segment: the subject's id, or the
 * conversation's session id. One follower handles every slot on every subscription.
 */

/**
 * How many out-of-order envelopes one run may hold before the follower stops waiting for
 * the gap below them to fill.
 *
 * The agent posts its deltas five to a call, each on a connection of its own, so a
 * transposed pair of calls leaves a gap of about five. Twenty is four of those: past that
 * the gap is a frame the transport lost rather than one still in flight, and rendering
 * short beats not rendering at all.
 */
const MAX_PENDING_FRAMES = 20

/** One frame, after it has been reduced and written. */
export interface AppliedFrame {
  slot: string
  runId: string
  /** The envelope's AG-UI event, as reduced. */
  event: Record<string, unknown>
  /** This run's projected messages, as just spliced into the slot. */
  turn: Message[]
  /** RUN_FINISHED or RUN_ERROR — the run's last frame. */
  terminal: boolean
}

export interface RunFollowerHost {
  /** Everything currently on screen for a slot. Read on the first frame of a run, so the
   *  projection starts out holding what it is about to write over. */
  readTranscript(slot: string): Message[]
  /** Apply an update to a slot. Given an updater rather than a value because the caller
   *  may have an uncommitted append in flight — see `spliceTurnIntoHistory`. */
  writeTranscript(slot: string, update: (previous: Message[]) => Message[]): void
  /** Every frame, after its write. */
  onFrame?(frame: AppliedFrame): void
  /** A run's terminal frame, including one whose transcript was dismissed. Called once
   *  per run, whatever its `seq`. */
  onRunEnd?(slot: string, runId: string): void
  /** No run is being followed any more, on any slot. */
  onIdle?(): void
  /** The timestamp given to events that carry none. Injectable so a test can pin it. */
  now?(): string
}

interface FollowedRun {
  runId: string
  projection: AguiProjection
  ownedIds: Set<string>
}

interface SequenceMark {
  runId: string
  /** How far in order this run has been applied. Not the highest number seen. */
  seq: number
  pending: Map<number, Record<string, unknown>>
}

export class RunFollower {
  // Runs being followed, keyed by slot: the reducer keeps its projection here between
  // frames.
  private readonly runs = new Map<string, FollowedRun>()

  // Slot → the run that was on screen when the person dismissed it. Dismissing cannot stop
  // a run, so its remaining frames still arrive and have to be dropped. Keyed by run so
  // the mark cannot outlive that run.
  private readonly dismissed = new Map<string, string>()

  // Slot → how far in order the run publishing to it has been applied, the envelopes that
  // arrived past that point, and whether it has ended. Its own map rather than a field on
  // `runs`, which is deleted on the run's terminal frame: a redelivered terminal frame
  // arrives exactly then. Never evicted: one entry per slot this client has seen.
  private readonly marks = new Map<string, SequenceMark>()

  // Slot → the runs whose terminal frame has been applied. Anything more for them is a
  // redelivery and is dropped, so it cannot displace the run now on the slot. Never
  // evicted: one id per run this client has seen end.
  private readonly ended = new Map<string, Set<string>>()

  private readonly host: RunFollowerHost

  // Assigned in the body rather than as a parameter property, which emits code that
  // Node's type stripping refuses.
  constructor(host: RunFollowerHost) {
    this.host = host
  }

  /** Whether any run is still being followed. */
  get following(): boolean {
    return this.runs.size > 0
  }

  /** The run currently publishing to a slot, if one is. */
  runOn(slot: string): string | undefined {
    return this.runs.get(slot)?.runId
  }

  /**
   * Put the channel's envelopes back in the order the agent published them, then render.
   *
   * A duplicate is dropped and an early frame is held until the one it belongs behind
   * lands, because the reducer's deltas append. The mark tracks how far the run has been
   * applied in order, not the highest number seen.
   *
   * A terminal frame (RUN_FINISHED or RUN_ERROR) ends the run whatever its `seq`: it
   * releases every held frame in order, then applies, even when it repeats a number
   * already applied or held, or follows a gap. The invoker numbers the RUN_ERROR it
   * publishes for a run that ended without a terminal event after the events it read,
   * and the agent may have published past that number or dropped an oversized event.
   * Anything for the run after its terminal frame is dropped, so the run ends once.
   */
  accept({ key: slot, runId, seq, event }: RunEventEnvelope): void {
    if (!slot) return
    if (this.ended.get(slot)?.has(runId)) return
    const terminal = isTerminal(event)
    // An envelope with no number has nothing to order it against, so it applies where it
    // lands; a terminal one still ends the run.
    if (typeof seq !== "number") {
      if (terminal) this.markEnded(slot, runId)
      this.applyFrame(slot, runId, event)
      return
    }
    const mark = this.marks.get(slot)
    // The first frame seen for a run starts the mark wherever it lands: the channel has no
    // replay, so a client that joined mid-run, or lost the opening batch, would otherwise
    // stall for good.
    if (mark?.runId !== runId) {
      this.marks.set(slot, { runId, seq, pending: new Map() })
      if (terminal) this.markEnded(slot, runId)
      this.applyFrame(slot, runId, event)
      return
    }
    if (terminal) {
      // Held frames go first: the invoker's closing RUN_ERROR is numbered one past the
      // frames it read, so the frames held below it belong before it.
      this.release(slot, mark, true)
      this.markEnded(slot, runId)
      mark.seq = Math.max(mark.seq, seq)
      this.applyFrame(slot, runId, event)
      return
    }
    if (seq <= mark.seq || mark.pending.has(seq)) return
    mark.pending.set(seq, event)
    // A full buffer says the gap has outlasted four batches: stop waiting and render what
    // there is, since a reply short by one batch beats a reply that stops at the hole.
    this.release(slot, mark, mark.pending.size > MAX_PENDING_FRAMES)
  }

  private markEnded(slot: string, runId: string): void {
    const runs = this.ended.get(slot) ?? new Set<string>()
    runs.add(runId)
    this.ended.set(slot, runs)
  }

  /** Apply held frames in sequence order: contiguously from the mark, or all of them. */
  private release(slot: string, mark: SequenceMark, all: boolean): void {
    for (const next of [...mark.pending.keys()].sort((a, b) => a - b)) {
      if (!all && next !== mark.seq + 1) break
      const held = mark.pending.get(next)
      mark.pending.delete(next)
      mark.seq = next
      if (held) this.applyFrame(slot, mark.runId, held)
    }
  }

  /**
   * Treat a run as ended without its terminal frame, for a stop the API confirmed: the
   * invoker still publishes a RUN_ERROR for it, and that frame must neither show nor
   * displace the run that follows. Drops every later frame for the run.
   */
  end(slot: string, runId: string): void {
    if (this.ended.get(slot)?.has(runId)) return
    // Settle what is on screen as RUN_FINISHED would, so a tool row the stop cut off reads
    // incomplete instead of spinning, with no alert.
    if (this.runs.get(slot)?.runId === runId) this.applyFrame(slot, runId, { type: "RUN_FINISHED" })
    this.markEnded(slot, runId)
  }

  /**
   * Stop rendering the run currently on this slot, without stopping the run: the "New
   * conversation" control. Nothing to record if no run is on screen.
   */
  dismiss(slot: string): void {
    const runId = this.runs.get(slot)?.runId
    if (runId) this.dismissed.set(slot, runId)
  }

  /**
   * Give up the projection for a slot, because a new run is starting on it, so the new run
   * does not inherit the old one's claimed ids.
   */
  takeOver(slot: string): void {
    this.runs.delete(slot)
  }

  /** Forget every projection. For a subscription going away. */
  reset(): void {
    this.runs.clear()
  }

  /**
   * Fold one channel event into its slot's transcript, at its place in the run.
   *
   * Called only from `accept`, which owns the ordering: every frame that reaches here is
   * the next one this run has not applied, and no frame reaches here twice.
   *
   * Claiming a message id means taking responsibility for everything rendered under it:
   * `spliceTurnIntoHistory` drops every owned id from the history and appends the turn in
   * its place. So an entry starts out holding whatever is already on screen under its run
   * id or this event's message id, and never claims an id it cannot re-render.
   */
  private applyFrame(slot: string, runId: string, event: Record<string, unknown>): void {
    if (this.dismissed.get(slot) === runId) {
      if (isTerminal(event)) {
        this.dismissed.delete(slot)
        // The terminal branch below is skipped, so its two steps run here: a dismissed run
        // still holds this slot's entry, and an empty map is what idles a UI.
        if (this.runs.get(slot)?.runId === runId) this.runs.delete(slot)
        if (this.runs.size === 0) this.host.onIdle?.()
        this.host.onRunEnd?.(slot, runId)
      }
      return
    }

    let entry = this.runs.get(slot)
    if (!entry || entry.runId !== runId) {
      const holds = new Set([runId])
      if (typeof event.messageId === "string") holds.add(event.messageId)
      entry = {
        runId,
        projection: {
          messages: this.host.readTranscript(slot).filter(m => m.id && holds.has(m.id)),
        },
        ownedIds: holds,
      }
      this.runs.set(slot, entry)
    }

    entry.projection = reduceAguiEvent(
      entry.projection,
      event as AguiEvent,
      this.host.now?.() ?? new Date().toISOString(),
      runId
    )
    // A snapshot carrying assistant content holds the whole accumulated turn under the
    // adapter's own ids, so a placeholder held under the run id would render twice. Only a
    // snapshot with assistant content: a run's first holds just the person's message.
    if (
      event.type === "MESSAGES_SNAPSHOT" &&
      Array.isArray(event.messages) &&
      event.messages.some(m => (m as { role?: unknown })?.role === "assistant")
    ) {
      entry.projection = {
        ...entry.projection,
        messages: entry.projection.messages.filter(m => m.id !== runId),
      }
    }

    const terminal = isTerminal(event)
    const turn = entry.projection.messages
    const ownedIds = entry.ownedIds
    for (const message of turn) {
      if (message.id) ownedIds.add(message.id)
    }
    this.host.writeTranscript(slot, previous => spliceTurnIntoHistory(previous, turn, ownedIds))
    this.host.onFrame?.({ slot, runId, event, turn, terminal })
    if (terminal) {
      this.runs.delete(slot)
      // Only idle when no other slot is still being followed.
      if (this.runs.size === 0) this.host.onIdle?.()
      this.host.onRunEnd?.(slot, runId)
    }
  }
}

function isTerminal(event: Record<string, unknown>): boolean {
  return event.type === "RUN_FINISHED" || event.type === "RUN_ERROR"
}
