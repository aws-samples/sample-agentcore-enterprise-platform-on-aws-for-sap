// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

/** An app's name and mark, as the sidebar, the sign-in screen and About show them. */
export interface Brand {
  name: string
  subtitle: string
  /** One to three letters or digits, on the sidebar's tile and the sign-in screen. */
  monogram: string
  /** Shown in About when set. */
  release?: string
}

/** "Accounts Desk" → "AD", "Finance" → "FI"; `fallback` when the name has no letter or digit. */
export function monogramOf(name: string, fallback = ""): string {
  const words = name.split(/\s+/).filter(w => /\p{L}|\d/u.test(w))
  const letters =
    words.length >= 2 ? words[0][0] + words[1][0] : (words[0] ?? fallback).slice(0, 2)
  return letters.toUpperCase()
}
