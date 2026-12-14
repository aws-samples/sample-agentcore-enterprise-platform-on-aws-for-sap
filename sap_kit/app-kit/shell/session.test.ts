// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { beforeEach, expect, it, vi } from "vitest"
import { getTranscript, setTranscript } from "../chat/transcript"
import { endSession, signOut } from "./session"

const SAID = [{ role: "user" as const, content: "PO 4500000123?", timestamp: "2026-12-09T10:00:00Z" }]

beforeEach(() => setTranscript("slot", SAID))

it("clears every transcript, then the web app's own state, when a session ends", () => {
  const end = vi.fn(() => expect(getTranscript("slot")).toEqual([]))
  endSession(end)
  expect(end).toHaveBeenCalledTimes(1)
})

it("signs out at Cognito's logout with the client and the registered URI, after the wipe", async () => {
  const end = vi.fn()
  const auth = { signoutRedirect: vi.fn(async () => expect(getTranscript("slot")).toEqual([])) }
  await signOut(auth, { client_id: "client", redirect_uri: "https://console.example/" }, end)
  expect(end.mock.invocationCallOrder[0]).toBeLessThan(auth.signoutRedirect.mock.invocationCallOrder[0])
  expect(auth.signoutRedirect).toHaveBeenCalledWith({
    extraQueryParams: { client_id: "client", logout_uri: "https://console.example/" },
  })
})

it("still leaves for Cognito's logout when the web app's own wipe throws", async () => {
  const end = vi.fn(() => {
    throw new Error("hook failed")
  })
  const auth = { signoutRedirect: vi.fn(async () => {}) }
  await expect(
    signOut(auth, { client_id: "client", redirect_uri: "https://console.example/" }, end)
  ).rejects.toThrow("hook failed")
  expect(auth.signoutRedirect).toHaveBeenCalledWith({
    extraQueryParams: { client_id: "client", logout_uri: "https://console.example/" },
  })
})
