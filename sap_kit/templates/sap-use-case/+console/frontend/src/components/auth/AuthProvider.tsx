// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState, type PropsWithChildren } from "react"
import { useNavigate } from "react-router"
import { AuthProvider as OidcAuthProvider } from "react-oidc-context"
import {
  createCognitoAuthConfig,
  stripOidcCallbackParams,
  takeReturnPath,
  type CognitoAuthConfig,
} from "@/lib/auth"
import { AutoSignin } from "./AutoSignin"

/** Signs in against the platform's user pool, with the settings in aws-exports.json. */
export function AuthProvider({ children }: PropsWithChildren) {
  const [config, setConfig] = useState<CognitoAuthConfig | null | undefined>(undefined)
  const navigate = useNavigate()

  useEffect(() => {
    createCognitoAuthConfig()
      .then(setConfig)
      .catch(error => {
        console.error("Failed to load auth configuration:", error)
        setConfig(null)
      })
  }, [])

  if (config === undefined) return null
  if (config === null) {
    return (
      <main className="flex min-h-screen items-center justify-center text-sm text-muted-foreground">
        Failed to load the sign-in configuration (aws-exports.json).
      </main>
    )
  }
  return (
    <OidcAuthProvider
      {...config}
      // Back to the page the sign-in left (AutoSignin remembered it), else this one without
      // the spent code and state; through the router, so its own cache stays in step.
      onSigninCallback={() =>
        navigate(
          takeReturnPath() ?? {
            pathname: window.location.pathname,
            search: stripOidcCallbackParams(window.location.search),
          },
          { replace: true }
        )
      }
    >
      <AutoSignin>{children}</AutoSignin>
    </OidcAuthProvider>
  )
}
