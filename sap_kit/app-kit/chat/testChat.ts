// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { RunChat } from "./useRunChat"

/** A `RunChat` for a component test: ready and idle, on a slot of its own. */
export function testChat(over: Partial<RunChat> = {}): RunChat {
  return {
    input: "",
    setInput: () => {},
    isLoading: false,
    isRunning: () => false,
    canStop: true,
    ready: true,
    error: null,
    slotKey: crypto.randomUUID(),
    sessionId: "0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13",
    subject: null,
    send: async () => null,
    stop: async () => {},
    clear: () => {},
    ...over,
  }
}
