// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { WebStorageStateStore } from "oidc-client-ts"

/** The sign-in half of an app's aws-exports.json (`sap_kit.webapp.sign_in`). */
export interface SignInSettings {
  authority: string
  metadataUrl?: string
  client_id: string
  redirect_uri: string
  post_logout_redirect_uri?: string
  response_type?: string
  scope?: string
  automaticSilentRenew?: boolean
}

/** What react-oidc-context's `AuthProvider` takes. */
export interface OidcConfig {
  authority: string
  metadataUrl?: string
  client_id: string
  redirect_uri: string
  post_logout_redirect_uri?: string
  response_type: string
  scope: string
  automaticSilentRenew: boolean
  userStore?: WebStorageStateStore
  stateStore?: WebStorageStateStore
}

/**
 * Query params oidc-client-ts adds to the redirect URI on the way back from Cognito.
 * They are single-use: Cognito's `code` and the request's `state` are both consumed the
 * first time they are processed, so leaving them in the URL breaks a later refresh.
 */
const OIDC_CALLBACK_PARAMS = ["code", "state", "session_state"]

/** Drops the OIDC callback params from a query string, keeping every other param intact. */
export function stripOidcCallbackParams(search: string): string {
  const params = new URLSearchParams(search)
  for (const key of OIDC_CALLBACK_PARAMS) params.delete(key)
  return params.toString()
}

/**
 * Both OIDC stores, pinned to `sessionStorage`.
 *
 * Pinning *both* is not redundant. oidc-client-ts (3.5.0) splits its defaults: `userStore`
 * defaults to `sessionStorage`, but `stateStore` defaults to `localStorage`, so the PKCE
 * verifier would land in `localStorage` on the library's own default.
 *
 * `sessionStorage` is per tab and cleared on tab close, so an XSS that reads the store gets a
 * credential that dies with the tab instead of a refresh token that outlives it. The trade is
 * deliberate and visible: closing the tab signs the person out, and a new tab starts cold.
 * `automaticSilentRenew` covers the session while the tab is open, through the
 * **refresh-token grant** (`UserManager.signinSilent` takes that branch whenever the stored
 * user has a `refresh_token`, which a Cognito code grant always issues): a plain `fetch`, not
 * an iframe. That is why an app's CSP can carry `frame-src 'none'`; the library's iframe
 * fallback needs a `silent_redirect_uri`, which no app configures.
 *
 * Each store takes an explicit prefix because `State.clearStaleState` iterates every key in the
 * *state* store and removes whatever it cannot parse as a `State`; on a shared prefix that
 * sweep can see the stored user. The two are siblings rather than nested: `getAllKeys`
 * filters by `startsWith`, so `oidc.` for the user and `oidc.state.` for the state would make
 * every state key enumerable as a user key.
 */
function sessionStores(): Pick<OidcConfig, "userStore" | "stateStore"> {
  if (typeof window === "undefined") return {}
  return {
    userStore: new WebStorageStateStore({ store: window.sessionStorage, prefix: "oidc.user." }),
    stateStore: new WebStorageStateStore({ store: window.sessionStorage, prefix: "oidc.state." }),
  }
}

/**
 * The provider's config from the deployment's settings. Refuses settings that lack an
 * authority, a client or a redirect URI: there is no default to sign in against.
 */
export function oidcConfig(settings: SignInSettings): OidcConfig {
  for (const key of ["authority", "client_id", "redirect_uri"] as const)
    if (!settings[key]) throw new Error(`The sign-in settings have no ${key}`)
  return {
    authority: settings.authority,
    metadataUrl: settings.metadataUrl,
    client_id: settings.client_id,
    redirect_uri: settings.redirect_uri,
    post_logout_redirect_uri: settings.post_logout_redirect_uri,
    response_type: settings.response_type || "code",
    scope: settings.scope || "openid email profile",
    automaticSilentRenew: settings.automaticSilentRenew ?? true,
    ...sessionStores(),
  }
}

/** Where the page was when a sign-in redirect left it. Per tab, like the tokens. */
const RETURN_KEY = "console.returnTo"

/**
 * Remembers this page's path before the sign-in redirect, whose `redirect_uri` is the
 * app's root: without it, a deep link opened while signed out lands on `/`. A load that
 * is itself the sign-in callback (`?code=`) is not remembered, or the callback would
 * overwrite the page it returns to.
 */
export function rememberReturnPath(location: Pick<Location, "pathname" | "search" | "hash">): void {
  const params = new URLSearchParams(location.search)
  if (params.has("code") && params.has("state")) return
  window.sessionStorage.setItem(RETURN_KEY, location.pathname + location.search + location.hash)
}

/**
 * The remembered path, once. Only a path on this origin is returned (`/x`, never `//host`
 * or `/\host`), so a value planted in storage cannot send the person elsewhere.
 */
export function takeReturnPath(): string | null {
  const path = window.sessionStorage.getItem(RETURN_KEY)
  window.sessionStorage.removeItem(RETURN_KEY)
  if (!path || !path.startsWith("/") || path.startsWith("//") || path.startsWith("/\\")) return null
  // Browsers drop tabs and newlines inside a URL, so "/\t/host" would resolve to "//host".
  // Resolve it the way a browser does, and accept only what stays on this origin.
  try {
    const url = new URL(path, window.location.origin)
    return url.origin === window.location.origin ? url.pathname + url.search + url.hash : null
  } catch {
    return null
  }
}
