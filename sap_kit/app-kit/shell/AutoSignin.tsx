// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useRef, useState, type ReactNode } from "react"
import { useAuth, useAutoSignin } from "react-oidc-context"
import { useLocation } from "react-router"
import { Button } from "../ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../ui/card"
import { Spinner } from "../ui/spinner"
import { rememberReturnPath } from "./auth"
import type { Brand } from "./brand"
import { endSession } from "./session"

interface AutoSigninProps {
  brand: Brand
  /** Called after the kit's own wipe whenever a signed-in session ends. */
  onSessionEnd?: () => void
  children: ReactNode
}

function AutoSigninContent({ brand, onSessionEnd, children }: AutoSigninProps) {
  const auth = useAuth()
  const location = useLocation()

  // Straight to the IdP rather than to a card that offers the same one choice. A stored
  // token expires an hour into a session, so a person with a live Cognito session would meet
  // a Sign In button on every reload after that. Cognito's own session cookie decides what
  // happens next: the authorize round-trip is silent while it holds, and shows the hosted
  // login form once it does not. Signing out therefore lands on that form, not here, because
  // the logout drops the cookie on its way through.
  //
  // The hook latches after one attempt and skips a load that already carries `?code=`, so a
  // refused sign-in surfaces below instead of redirecting again. Before the hook's own
  // effect, which redirects: the redirect returns to the root, so this is what brings a deep
  // link back after sign-in (`AuthProvider`'s `onSigninCallback`).
  useEffect(() => {
    if (!auth.isLoading && !auth.isAuthenticated) rememberReturnPath(window.location)
  }, [auth.isLoading, auth.isAuthenticated])
  const { error } = useAutoSignin()

  // Drop the previous person's work whenever the session ends. On the
  // authenticated-to-unauthenticated edge rather than on the sign-out button, so an expired
  // or revoked session wipes the same residue, and a failed sign-out redirect cannot leave it
  // on screen for whoever signs in next.
  const wasAuthenticated = useRef(false)
  useEffect(() => {
    if (auth.isLoading) return
    if (auth.isAuthenticated) {
      wasAuthenticated.current = true
      return
    }
    if (!wasAuthenticated.current) return
    wasAuthenticated.current = false
    endSession(onSessionEnd)
  }, [auth.isAuthenticated, auth.isLoading, onSessionEnd])

  // Authenticated first, so a failed background renewal, which sets the same error while the
  // session is still usable, cannot blank a workspace mid-run. Not while the URL still carries
  // the callback's `code` and `state`: a route's own redirect would run after, and win over,
  // the return to the deep link (`AuthProvider`'s `onSigninCallback`), which moves the URL off them.
  const inCallback = /[?&]code=/.test(location.search) && /[?&]state=/.test(location.search)
  if (auth.isAuthenticated && !inCallback) {
    return <>{children}</>
  }

  if (error) {
    return (
      <main className="flex min-h-screen items-center justify-center px-6">
        <Card className="animate-rise-in w-full max-w-sm">
          <CardHeader>
            <CardTitle>
              <h1 className="text-xl font-semibold tracking-tight">Sign-in failed</h1>
            </CardTitle>
            <CardDescription>{error.message}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <Button onClick={() => auth.signinRedirect()} className="w-full">
              Try again
            </Button>
            {/* The only login-adjacent screen an app owns: everything else is the hosted
                form, which carries its own recovery link. So this points at that link rather
                than reimplementing the flow behind it. */}
            <p className="text-xs leading-relaxed text-muted-foreground">
              Forgotten your password? Choose <span className="font-medium">Try again</span> and use{" "}
              <span className="font-medium">Forgot your password?</span> on the sign-in page.
            </p>
          </CardContent>
        </Card>
      </main>
    )
  }

  // Loading the stored session, or waiting on the redirect already in flight: the mark and a
  // spinner, not a blank page.
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4">
      <span
        aria-hidden="true"
        className="flex size-8 items-center justify-center rounded-lg bg-foreground text-sm font-semibold text-background"
      >
        {brand.monogram}
      </span>
      {/* The wrapper is the live region; the icon is decorative, and the Spinner's own
          role="status" is hidden from the tree so there is one status. */}
      <span className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Spinner aria-hidden="true" />
        Signing you in to {brand.name}
      </span>
    </main>
  )
}

/**
 * Holds an app's pages until the person is signed in, signs them in without a click, and
 * wipes their work when the session ends. Under react-oidc-context's provider (or a test's
 * stand-in that provides the same context).
 */
export function AutoSignin(props: AutoSigninProps) {
  const [mounted, setMounted] = useState(false)
  useEffect(() => {
    setMounted(true)
  }, [])
  if (!mounted) return null
  return <AutoSigninContent {...props} />
}
