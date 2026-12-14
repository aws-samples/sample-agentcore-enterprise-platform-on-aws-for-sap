// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useState } from "react"

const STORAGE_KEY = "ui.skin"

/** The app's look: its own, or Fiori's Horizon (`.fiori` in styles/tokens.css). */
export type Skin = "default" | "fiori"

export function readSkin(): Skin {
  try {
    return localStorage.getItem(STORAGE_KEY) === "fiori" ? "fiori" : "default"
  } catch {
    // Storage throws in private-browsing modes; the default look is the safe one.
    return "default"
  }
}

function apply(skin: Skin) {
  document.documentElement.classList.toggle("fiori", skin === "fiori")
}

// On load, before React renders: an app whose pre-paint script predates the skin
// (public/theme-init.js) still starts in the chosen one rather than switching after mount.
if (typeof document !== "undefined") apply(readSkin())

/** The one place the `.fiori` class is set, on `<html>` for the same reason as `.dark`. */
export function useSkin() {
  const [skin, setSkin] = useState<Skin>(readSkin)

  useEffect(() => apply(skin), [skin])

  const choose = useCallback((next: Skin) => {
    setSkin(next)
    try {
      localStorage.setItem(STORAGE_KEY, next)
    } catch {
      // Persisting is best-effort; never fail a render over it.
    }
  }, [])

  return { skin, choose }
}
