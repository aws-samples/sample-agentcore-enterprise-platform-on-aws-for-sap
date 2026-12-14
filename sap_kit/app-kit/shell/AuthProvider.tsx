// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState, type ReactNode } from "react"
import { useNavigate } from "react-router"
import { AuthProvider as OidcAuthProvider } from "react-oidc-context"
import { oidcConfig, stripOidcCallbackParams, takeReturnPath, type OidcConfig, type SignInSettings } from "./auth"
import { AutoSignin } from "./AutoSignin"
import type { Brand } from "./brand"

/**
 * Sign-in against the platform's user pool, from the deployment's own settings, with
 * `AutoSignin` under it. Fails closed: settings that cannot be read, or that lack an
 * authority, a client or a redirect URI, leave a card and no provider, and nothing renders
 * the pages.
 */
export function AuthProvider({
  settings,
  brand,
  onSessionEnd,
  children,
}: {
  /** The app's aws-exports.json loader, `getConfig`. Read once. */
  settings: () => Promise<SignInSettings>
  brand: Brand
  onSessionEnd?: () => void
  children: ReactNode
}) {
  const [config, setConfig] = useState<OidcConfig | null>(null)
  const [loading, setLoading] = useState(true)
  const navigate = useNavigate()

  useEffect(() => {
    async function load() {
      try {
        setConfig(oidcConfig(await settings()))
      } catch (error) {
        // No fallback: the stack writes aws-exports.json, and without it there is nothing to
        // sign in against. The card below says so.
        console.error("Failed to load auth configuration:", error)
      } finally {
        setLoading(false)
      }
    }
    void load()
    // Read once: the settings are the deployment's, and do not change under a running page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-screen text-xl">
        Loading authentication configuration...
      </div>
    )
  }

  if (!config) {
    return (
      <div className="flex items-center justify-center min-h-screen text-xl">
        Failed to load authentication configuration
      </div>
    )
  }

  return (
    <OidcAuthProvider
      {...config}
      // Removes the spent `code` and `state` so a refresh does not replay them. Through the
      // router, not a raw `window.history` write, so its search-params cache stays in sync.
      onSigninCallback={() => {
        // Back to the page the sign-in left (AutoSignin remembered it), else this one
        // without the spent params.
        navigate(
          takeReturnPath() ?? {
            pathname: window.location.pathname,
            search: stripOidcCallbackParams(window.location.search),
          },
          { replace: true }
        )
      }}
    >
      <AutoSignin brand={brand} onSessionEnd={onSessionEnd}>
        {children}
      </AutoSignin>
    </OidcAuthProvider>
  )
}
