// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { BrowserRouter, Navigate, Route, Routes } from "react-router"
import { Server } from "lucide-react"
import { AuthProvider } from "@sap-kit/app/shell/AuthProvider"
import type { NavItem } from "@sap-kit/app/shell/AppSidebar"
import { BRAND } from "@/brand"
import { AppShell } from "@/components/AppShell"
import { getConfig } from "@/lib/config"
import { HomePage } from "@/pages/HomePage"
// {{#approvals}}
import { ChatViewProvider, type ChatView } from "@sap-kit/app/chat/ChatView"
import ProposalSlot from "@/components/ProposalSlot"
// {{/approvals}}

/** Add a page: a route here and an entry in NAV, which the sidebar and ⌘K list. */
const NAV: NavItem[] = [{ to: "/", label: "SAP services", icon: Server, exact: true }]
// {{#approvals}}

/** The chat's proposal card, from the stored proposal. Defined once, so the chat's context
 * does not change each render. */
const CHAT_VIEW: Partial<ChatView> = { Proposal: ProposalSlot }
// {{/approvals}}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider settings={getConfig} brand={BRAND}>
        {/* {{#approvals}} */}
        <ChatViewProvider value={CHAT_VIEW}>
        {/* {{/approvals}} */}
        <AppShell brand={BRAND} nav={NAV}>
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </AppShell>
        {/* {{#approvals}} */}
        </ChatViewProvider>
        {/* {{/approvals}} */}
      </AuthProvider>
    </BrowserRouter>
  )
}
