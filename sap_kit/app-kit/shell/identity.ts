// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

/** Loosely typed because react-oidc-context types the profile as an index signature. */
type Profile = Record<string, unknown> | undefined

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null
}

/**
 * The account's display name, in the order a person would pick one. Null rather than
 * "Unknown", so each caller decides what absence means. `name` wins: an IdP that sends it is
 * stating the full name, and composing one from the parts would second-guess it.
 */
export function displayName(profile: Profile): string | null {
  const given = str(profile?.given_name)
  const family = str(profile?.family_name)
  return (
    str(profile?.name) ??
    (given && family ? `${given} ${family}` : null) ??
    given ??
    str(profile?.preferred_username) ??
    str(profile?.email) ??
    str(profile?.sub)
  )
}
