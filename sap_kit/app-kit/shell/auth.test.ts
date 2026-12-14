// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { beforeEach, describe, expect, it } from "vitest"
import { oidcConfig, rememberReturnPath, stripOidcCallbackParams, takeReturnPath } from "./auth"

const SETTINGS = {
  authority: "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_pool",
  client_id: "client",
  redirect_uri: "https://console.example/",
}

beforeEach(() => {
  window.sessionStorage.clear()
  window.localStorage.clear()
})

/**
 * No credential may sit in `localStorage`. Asserted through the stores' own `set`, so an
 * oidc-client-ts bump that renames internals does not fail this; only a change that puts a
 * credential back in `localStorage` does.
 */
describe("OIDC token storage", () => {
  it("keeps the user out of localStorage", async () => {
    await oidcConfig(SETTINGS).userStore!.set("user", "token-material")
    expect(window.sessionStorage.length).toBe(1)
    expect(window.localStorage.length).toBe(0)
  })

  it("keeps the PKCE verifier out of localStorage, its library default", async () => {
    await oidcConfig(SETTINGS).stateStore!.set("state-id", "code-verifier")
    expect(window.sessionStorage.length).toBe(1)
    expect(window.localStorage.length).toBe(0)
  })

  it("gives the two stores disjoint keyspaces, so clearStaleState cannot sweep the user", async () => {
    await oidcConfig(SETTINGS).userStore!.set("k", "user")
    await oidcConfig(SETTINGS).stateStore!.set("k", "state")
    expect(window.sessionStorage.length).toBe(2)
    expect(await oidcConfig(SETTINGS).userStore!.getAllKeys()).toEqual(["k"])
    expect(await oidcConfig(SETTINGS).stateStore!.getAllKeys()).toEqual(["k"])
  })
})

describe("oidcConfig", () => {
  it("takes the deployment's settings and fills only the protocol's defaults", () => {
    expect(oidcConfig(SETTINGS)).toMatchObject({
      ...SETTINGS,
      response_type: "code",
      scope: "openid email profile",
      automaticSilentRenew: true,
    })
    expect(oidcConfig({ ...SETTINGS, scope: "openid email profile offline_access api/x" }).scope).toBe(
      "openid email profile offline_access api/x"
    )
  })

  it("refuses settings without an authority, a client or a redirect URI", () => {
    for (const key of ["authority", "client_id", "redirect_uri"] as const)
      expect(() => oidcConfig({ ...SETTINGS, [key]: "" })).toThrow(key)
  })
})

describe("stripOidcCallbackParams", () => {
  it("removes code, state and session_state, and keeps every other param", () => {
    expect(stripOidcCallbackParams("?code=abc&state=xyz&session_state=s1&case=1")).toBe("case=1")
    expect(stripOidcCallbackParams("?code=abc&state=xyz")).toBe("")
    expect(stripOidcCallbackParams("?case=1&status=open")).toBe("case=1&status=open")
  })
})

describe("the page a sign-in redirect returns to", () => {
  const at = (pathname: string, search = "", hash = "") => ({ pathname, search, hash })

  it("returns a deep link opened while signed out, once", () => {
    rememberReturnPath(at("/orders", "?id=5100001013", "#items"))
    expect(takeReturnPath()).toBe("/orders?id=5100001013#items")
    expect(takeReturnPath()).toBeNull()
  })

  it("is not overwritten by the sign-in callback's own load", () => {
    rememberReturnPath(at("/orders", "?id=1"))
    rememberReturnPath(at("/", "?code=abc&state=xyz"))
    expect(takeReturnPath()).toBe("/orders?id=1")
  })

  it("never returns a path that leaves the origin", () => {
    for (const planted of ["//evil.example/x", "/\\evil.example", "https://evil.example", "x", "/\t/evil.example", "/\n/evil.example"]) {
      window.sessionStorage.setItem("console.returnTo", planted)
      expect(takeReturnPath()).toBeNull()
    }
  })
})
