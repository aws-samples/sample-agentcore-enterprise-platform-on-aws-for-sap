// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import {
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
  Component,
  type PropsWithChildren,
  type ReactNode,
} from "react"
import { useLocation } from "react-router"
import { useAuth } from "react-oidc-context"
import { AskBar } from "@sap-kit/app/chat/AskBar"
import { getTranscript } from "@sap-kit/app/chat/transcript"
import { useRunChat } from "@sap-kit/app/chat/useRunChat"
import { AppHeader } from "@sap-kit/app/shell/AppHeader"
import { AppSidebar, type NavItem } from "@sap-kit/app/shell/AppSidebar"
import type { Brand } from "@sap-kit/app/shell/brand"
import { NavUser } from "@sap-kit/app/shell/NavUser"
import { SidebarInset, SidebarProvider } from "@sap-kit/app/ui/sidebar"
import { Spinner } from "@sap-kit/app/ui/spinner"
import { getConfig, type AppConfig } from "@/lib/config"
// {{#approvals}}
import { StopControl } from "@sap-kit/app/approvals/StopControl"
import { useApi } from "@/lib/api"
// {{/approvals}}

// Loaded when the panel first opens, so the page's bundle carries neither the chat surface
// nor its Markdown, menu and tooltip. The chat itself lives in the hook below, so a question
// sent from the ask bar is under way while this loads, and shows once it has.
const AssistantPanel = lazy(() =>
  import("@sap-kit/app/chat/AssistantPanel").then(m => ({ default: m.AssistantPanel }))
)
// Loaded on the first ⌘K or search click, so cmdk stays out of the page's bundle.
const CommandMenu = lazy(() =>
  import("@sap-kit/app/shell/CommandMenu").then(m => ({ default: m.CommandMenu }))
)

// A tab loaded before a redeploy asks for a chunk the deploy pruned; the failed import would
// otherwise unmount the whole shell.
class LazyBoundary extends Component<PropsWithChildren<{ fallback: ReactNode }>, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render(): ReactNode {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}

/**
 * The kit's shell around the page (the sidebar with the pages and the account menu, the
 * header with search) and the chat with the use case's agent: an ask bar at the foot of the
 * page, and a panel that ⌘J opens and closes. The chat lives here, not in a page, so a run
 * survives a page change.
 */
export function AppShell({
  brand,
  nav,
  children,
}: PropsWithChildren<{ brand: Brand; nav: NavItem[] }>) {
  const auth = useAuth()
  // {{#approvals}}
  const api = useApi()
  // {{/approvals}}
  const { pathname } = useLocation()
  const [config, setConfig] = useState<AppConfig | null>(null)
  useEffect(() => {
    getConfig().then(setConfig, () => undefined)
  }, [])

  const chat = useRunChat({
    api: config?.apiUrl,
    events:
      config?.runEventsHttpDomain && config.runEventsRealtimeDomain
        ? { httpDomain: config.runEventsHttpDomain, realtimeDomain: config.runEventsRealtimeDomain }
        : undefined,
    getIdToken: async () => auth.user?.id_token,
  })
  // An app without an agent has no run channel: no bar, no panel, no ⌘J, no ask in ⌘K.
  const hasChat = Boolean(config?.runEventsHttpDomain && config.runEventsRealtimeDomain)
  const [open, setOpen] = useState(false)
  const askRef = useRef<HTMLInputElement>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [searched, setSearched] = useState(false)
  const [query, setQuery] = useState("")

  const search = () => {
    setSearched(true)
    setSearchOpen(true)
  }
  const ask = (question: string) => {
    setOpen(true)
    void chat.send(question)
  }

  // The bar's input takes focus back when the panel closes: its close button unmounts.
  const wasOpen = useRef(false)
  useEffect(() => {
    if (wasOpen.current && !open) askRef.current?.focus()
    wasOpen.current = open
  }, [open])

  // ⌘K: search. ⌘J: close the panel; or reopen the conversation; or, with none yet, go to
  // the ask bar.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return
      const key = e.key.toLowerCase()
      if (key === "k") {
        e.preventDefault()
        setSearched(true)
        setSearchOpen(o => !o)
      } else if (key === "j" && hasChat) {
        e.preventDefault()
        if (open) setOpen(false)
        else if (getTranscript(chat.slotKey).length) setOpen(true)
        else askRef.current?.focus()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [hasChat, open, chat.slotKey])

  const page = nav.find(item => item.to === pathname)

  return (
    <SidebarProvider>
      {/* Ahead of the sidebar, so the first Tab skips a nav that repeats on every page. */}
      <a
        href="#content"
        className="skip-link"
        onClick={e => {
          // The router owns the URL, so move focus rather than going through the hash.
          e.preventDefault()
          document.getElementById("content")?.focus()
        }}
      >
        Skip to content
      </a>
      {/* {{^approvals}} */}
      <AppSidebar
        brand={brand}
        home="/"
        groups={[{ items: nav }]}
        footer={<NavUser brand={brand} settings={getConfig} />}
      />
      {/* {{/approvals}} */}
      {/* {{#approvals}} */}
      {/* The emergency stop, over the account menu: anyone signed in may pull it. */}
      <AppSidebar
        brand={brand}
        home="/"
        groups={[{ items: nav }]}
        footer={
          <>
            <StopControl api={api} />
            <NavUser brand={brand} settings={getConfig} />
          </>
        }
      />
      {/* {{/approvals}} */}
      <SidebarInset className="h-svh min-w-0 overflow-hidden">
        <AppHeader crumbs={page ? [{ label: page.label }] : []} onSearch={search} searchLabel="Search pages" />
        <div className="relative flex min-h-0 flex-1">
          {/* SidebarInset is the page's <main>; this is the skip link's target inside it. The
              bottom padding keeps a page's last line clear of the ask bar. */}
          <div
            id="content"
            tabIndex={-1}
            className="min-w-0 flex-1 overflow-y-auto p-(--gutter) pb-[calc(var(--ask-bar-height)+2*var(--ask-bar-offset)+var(--gutter))] outline-none"
          >
            {children}
          </div>
          {hasChat && !open && <AskBar chat={chat} onOpen={() => setOpen(true)} inputRef={askRef} />}
          {hasChat && open && (
            <LazyBoundary
              fallback={
                <aside aria-label="Assistant" className="w-(--assistant-width) flex-none border-l p-4 text-sm">
                  The assistant could not load. Reload the page.
                </aside>
              }
            >
              <Suspense
                fallback={
                  <aside
                    aria-label="Assistant"
                    aria-busy="true"
                    className="flex w-(--assistant-width) flex-none items-center justify-center border-l"
                  >
                    <Spinner />
                  </aside>
                }
              >
                <AssistantPanel chat={chat} onClose={() => setOpen(false)} />
              </Suspense>
            </LazyBoundary>
          )}
        </div>
      </SidebarInset>
      {searched && (
        <LazyBoundary fallback={null}>
          <Suspense fallback={null}>
            <CommandMenu
              open={searchOpen}
              onOpenChange={setSearchOpen}
              query={query}
              onQueryChange={setQuery}
              sections={[
                {
                  heading: "Pages",
                  entries: nav.map(item => ({ value: item.label, label: item.label, icon: item.icon, to: item.to })),
                },
              ]}
              onAsk={hasChat ? ask : undefined}
              placeholder="Search pages"
            />
          </Suspense>
        </LazyBoundary>
      )}
    </SidebarProvider>
  )
}
