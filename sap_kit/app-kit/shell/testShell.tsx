// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from "react"
import { MemoryRouter } from "react-router"
import { SidebarProvider } from "../ui/sidebar"

/**
 * jsdom has no `matchMedia`, which the sidebar's mobile check reads. A wide screen, unless the
 * app's own test setup stubbed it first. In each shell test, so the kit's tests do not
 * depend on an app's setup file.
 */
export function stubMatchMedia(): void {
  if (window.matchMedia) return
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }),
  })
}

/** A page at `path` inside the sidebar's provider, for a shell component's test. */
export function InShell({ path = "/", children }: { path?: string; children: ReactNode }) {
  return (
    <MemoryRouter initialEntries={[path]}>
      <SidebarProvider>{children}</SidebarProvider>
    </MemoryRouter>
  )
}
