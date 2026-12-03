// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, type PropsWithChildren } from "react"
import { useAuth, useAutoSignin } from "react-oidc-context"
import { useLocation } from "react-router"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Spinner } from "@/components/ui/spinner"
import { rememberReturnPath } from "@/lib/auth"

/**
 * Straight to the hosted sign-in rather than to a page with one button: Cognito's own
 * session decides whether that is silent or shows its form. The hook tries once, so a
 * refused sign-in shows its error here instead of redirecting again.
 */
export function AutoSignin({ children }: PropsWithChildren) {
  const auth = useAuth()
  const location = useLocation()
  // Before the hook's own effect, which redirects to sign-in and back to the root: this
  // is what returns a deep link to its page (AuthProvider's onSigninCallback).
  useEffect(() => {
    if (!auth.isLoading && !auth.isAuthenticated) rememberReturnPath(window.location)
  }, [auth.isLoading, auth.isAuthenticated])
  const { error } = useAutoSignin()

  // Not while the URL still carries the callback's `code`/`state`: the routes would render
  // at `/` and its redirect would run after, and win over, the return to the deep link.
  const inCallback = /[?&]code=/.test(location.search) && /[?&]state=/.test(location.search)
  if (auth.isAuthenticated && !inCallback) return <>{children}</>
  if (error) {
    return (
      <main className="flex min-h-screen items-center justify-center px-6">
        <Card className="w-full max-w-sm">
          <CardHeader>
            <CardTitle>
              <h1 className="text-xl font-semibold tracking-tight">Sign-in failed</h1>
            </CardTitle>
            <CardDescription>{error.message}</CardDescription>
          </CardHeader>
          <CardContent>
            <Button onClick={() => auth.signinRedirect()} className="w-full">
              Try again
            </Button>
          </CardContent>
        </Card>
      </main>
    )
  }
  return (
    <main className="flex min-h-screen items-center justify-center gap-2 text-sm text-muted-foreground">
      <Spinner />
      Signing you in
    </main>
  )
}
