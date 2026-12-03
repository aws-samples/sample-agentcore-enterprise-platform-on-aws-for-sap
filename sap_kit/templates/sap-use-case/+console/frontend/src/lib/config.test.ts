// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, expect, test, vi } from "vitest"

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
})

test("strips the API URL's trailing slash, and retries after a failed fetch", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(new Response("", { status: 404 }))
    .mockResolvedValueOnce(Response.json({ apiUrl: "https://api.example/prod/", name: "x" }))
  vi.stubGlobal("fetch", fetch)
  const { getConfig } = await import("./config")
  await expect(getConfig()).rejects.toThrow("404")
  expect((await getConfig()).apiUrl).toBe("https://api.example/prod")
  expect(fetch).toHaveBeenCalledTimes(2)
})
