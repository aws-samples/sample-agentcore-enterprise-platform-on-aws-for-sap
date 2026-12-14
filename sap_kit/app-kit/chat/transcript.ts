// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useSyncExternalStore } from "react"
import type { Message } from "../run/types.ts"

/**
 * The conversation's messages, held outside React state and keyed by slot: the
 * subject's id, or the conversation's session id (`useRunChat`'s `slotKey`).
 *
 * A module store rather than state in the shell, so a streamed token re-renders the
 * chat that subscribes here and not the page under it.
 *
 * Keyed because a run outlives the page that started it: a run writes to the slot it
 * started in, whatever is on screen by the time it ends.
 *
 * Never persisted to storage: the transcript carries SAP tool results, which the next
 * person on a shared machine must not find.
 */

const EMPTY: Message[] = []

// ponytail: one slot per subject and conversation this tab visited, never evicted before
// the tab closes. Cap it (LRU) if an app visits enough subjects for that to matter.
const slots = new Map<string, Message[]>()

// One listener set rather than one per slot: every subscriber is a whole panel and
// re-renders on any write, and per-slot sets would have to be reaped on unmount.
// Fine at one dock; split per slot if a screen ever mounts many at once.
const listeners = new Set<() => void>()

export function getTranscript(key: string): Message[] {
  return slots.get(key) ?? EMPTY
}

/** Replace one slot. Accepts an updater so a caller can append without reading first. */
export function setTranscript(
  key: string,
  next: Message[] | ((prev: Message[]) => Message[])
): void {
  const prev = getTranscript(key)
  const resolved = typeof next === "function" ? next(prev) : next
  if (resolved === prev) return
  slots.set(key, resolved)
  for (const listener of listeners) listener()
}

export function subscribeTranscript(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useTranscript(key: string): Message[] {
  // getSnapshot has to be stable per key, and has to return the same array between
  // writes — otherwise useSyncExternalStore re-renders in a loop.
  const getSnapshot = useCallback(() => getTranscript(key), [key])
  return useSyncExternalStore(subscribeTranscript, getSnapshot)
}

/** Drop one slot's conversation: the New conversation control. */
export function clearTranscript(key: string): void {
  setTranscript(key, EMPTY)
}

/**
 * Drop every conversation. Sign-out only: what the next person must not inherit is all
 * of them, not just the one on screen.
 */
export function clearAllTranscripts(): void {
  if (slots.size === 0) return
  slots.clear()
  for (const listener of listeners) listener()
}
