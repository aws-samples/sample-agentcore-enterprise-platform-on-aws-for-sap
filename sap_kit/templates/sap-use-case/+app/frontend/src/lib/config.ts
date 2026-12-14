// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

/**
 * Runtime configuration from /aws-exports.json, which stack.py writes at deploy
 * (`sap_kit.webapp.publish_config`). Fetched once; a failed fetch is not cached, so the
 * next caller retries.
 */
export interface AppConfig {
  authority: string
  client_id: string
  redirect_uri: string
  post_logout_redirect_uri: string
  response_type: string
  scope: string
  automaticSilentRenew: boolean
  /** The app's API, without a trailing slash. */
  apiUrl: string
  /** The use case's name, as its stack writes it; `src/brand.ts` names the web app. */
  name: string
  /** The chat's run channel (`sap_kit.webapp_runs`); absent on an app without an agent. */
  runEventsHttpDomain?: string
  runEventsRealtimeDomain?: string
}

let pending: Promise<AppConfig> | null = null

export function getConfig(): Promise<AppConfig> {
  pending ??= fetch("/aws-exports.json")
    .then(res => {
      if (!res.ok) throw new Error(`Failed to load aws-exports.json: ${res.status}`)
      return res.json()
    })
    .then(raw => ({ ...raw, apiUrl: String(raw.apiUrl ?? "").replace(/\/+$/, "") }))
    .catch(error => {
      pending = null
      throw error
    })
  return pending
}
