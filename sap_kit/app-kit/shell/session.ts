// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { AuthContextProps } from "react-oidc-context"
import { clearAllTranscripts } from "../chat/transcript"

/** The two settings Cognito's logout endpoint needs: the client, and a logout URL it lists. */
export interface SignOutSettings {
  client_id: string
  redirect_uri: string
}

/**
 * What an app remembers about the work, dropped when a session ends: the kit's
 * transcripts (SAP tool results, so document numbers, amounts and vendors), then whatever the
 * app keeps itself (`onSessionEnd`). oidc-client-ts removes its own stored user.
 */
export function endSession(onSessionEnd?: () => void): void {
  clearAllTranscripts()
  onSessionEnd?.()
}

/**
 * Wipes first, then leaves for Cognito's logout, which drops its session cookie and returns
 * to `redirect_uri`, the web app's root and the client's one logout URL
 * (`sap_kit.webapp`, `logout_urls=[url]`). Wiping first because the redirect can win the race
 * against a re-render, and may not land at all.
 */
export async function signOut(
  auth: Pick<AuthContextProps, "signoutRedirect">,
  settings: SignOutSettings,
  onSessionEnd?: () => void
): Promise<void> {
  try {
    endSession(onSessionEnd)
  } finally {
    // The redirect drops Cognito's session cookie, so an app hook that throws must not keep it.
    await auth.signoutRedirect({
      extraQueryParams: { client_id: settings.client_id, logout_uri: settings.redirect_uri },
    })
  }
}
