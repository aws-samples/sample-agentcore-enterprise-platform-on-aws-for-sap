// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState, type PropsWithChildren } from "react"
import { NavLink } from "react-router"
import { useAuth } from "react-oidc-context"
import { Button } from "@/components/ui/button"
import { getConfig } from "@/lib/config"

export interface NavItem {
  to: string
  label: string
}

/** The header (the use case's name, its pages, who is signed in) over the page. */
export function AppShell({ nav, children }: PropsWithChildren<{ nav: NavItem[] }>) {
  const auth = useAuth()
  const [name, setName] = useState("")
  useEffect(() => {
    getConfig().then(c => setName(c.name), () => undefined)
  }, [])

  return (
    <div className="min-h-screen bg-background text-foreground">
      <a href="#content" className="skip-link">
        Skip to content
      </a>
      <header className="flex h-(--header-height) items-center gap-6 border-b px-(--gutter)">
        <span className="font-semibold">{name}</span>
        <nav aria-label="Pages" className="flex gap-4 text-sm">
          {nav.map(item => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) => (isActive ? "font-medium" : "text-muted-foreground")}
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
        <span className="ml-auto text-sm text-muted-foreground">{auth.user?.profile.email}</span>
        <Button variant="outline" size="sm" onClick={() => auth.signoutRedirect()}>
          Sign out
        </Button>
      </header>
      <main id="content" className="p-(--gutter)">
        {children}
      </main>
    </div>
  )
}
