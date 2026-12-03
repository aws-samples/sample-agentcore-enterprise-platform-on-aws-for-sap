// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { beforeEach, describe, expect, it, vi } from "vitest"
import { rememberReturnPath, takeReturnPath } from "./auth"

// vitest runs in Node here, which has no sessionStorage: a Map stands in for the tab's.
const store = new Map<string, string>()
vi.stubGlobal("window", {
  sessionStorage: {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => store.set(k, v),
    removeItem: (k: string) => store.delete(k),
    clear: () => store.clear(),
  },
})

const at = (pathname: string, search = "", hash = "") => ({ pathname, search, hash })

describe("the page a sign-in redirect returns to", () => {
  beforeEach(() => window.sessionStorage.clear())

  it("returns a deep link opened while signed out, once", () => {
    rememberReturnPath(at("/workspace", "?case=5100001013-2021", "#evidence"))
    expect(takeReturnPath()).toBe("/workspace?case=5100001013-2021#evidence")
    expect(takeReturnPath()).toBeNull()
  })

  it("is not overwritten by the sign-in callback's own load", () => {
    rememberReturnPath(at("/workspace", "?case=1"))
    rememberReturnPath(at("/", "?code=abc&state=xyz"))
    expect(takeReturnPath()).toBe("/workspace?case=1")
  })

  it("never returns a path that leaves the origin", () => {
    for (const planted of ["//evil.example/x", "/\\evil.example", "https://evil.example", "x"]) {
      window.sessionStorage.setItem("console.returnTo", planted)
      expect(takeReturnPath()).toBeNull()
    }
  })
})
