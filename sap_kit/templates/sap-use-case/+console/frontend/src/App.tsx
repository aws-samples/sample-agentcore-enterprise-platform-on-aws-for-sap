// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { BrowserRouter, Navigate, Route, Routes } from "react-router"
import { AuthProvider } from "@/components/auth/AuthProvider"
import { AppShell } from "@/components/AppShell"
import { HomePage } from "@/pages/HomePage"

/** Add a page: a route here and an entry in NAV. */
const NAV = [{ to: "/", label: "SAP services" }]

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppShell nav={NAV}>
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </AppShell>
      </AuthProvider>
    </BrowserRouter>
  )
}
