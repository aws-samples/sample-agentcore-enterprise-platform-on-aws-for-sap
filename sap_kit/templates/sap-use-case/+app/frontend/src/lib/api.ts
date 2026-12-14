// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback } from "react"
import { useAuth } from "react-oidc-context"
import { getConfig } from "./config"

/**
 * A call on the web app's API with the signed-in user's id token, which the API's Cognito
 * authorizer checks: a GET, or `init`'s method with its body as JSON. On a 401 (an expired
 * token) it renews once and retries.
 */
export function useApi() {
  const auth = useAuth()
  return useCallback(
    async <T,>(path: string, init?: { method: string; body?: unknown }): Promise<T> => {
      const { apiUrl } = await getConfig()
      const json = init?.body !== undefined
      const send = (token: string | undefined) =>
        fetch(`${apiUrl}${path}`, {
          method: init?.method ?? "GET",
          headers: {
            Authorization: `Bearer ${token ?? ""}`,
            ...(json ? { "Content-Type": "application/json" } : {}),
          },
          body: json ? JSON.stringify(init.body) : undefined,
        })
      let res = await send(auth.user?.id_token)
      if (res.status === 401) {
        const renewed = await auth.signinSilent().catch(() => null)
        if (renewed) res = await send(renewed.id_token)
      }
      const body = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(body.error || `${path}: ${res.status}`)
      return body as T
    },
    [auth]
  )
}
