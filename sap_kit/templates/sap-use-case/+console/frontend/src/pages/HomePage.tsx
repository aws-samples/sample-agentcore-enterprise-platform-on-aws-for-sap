// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useEffect, useState } from "react"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Spinner } from "@/components/ui/spinner"
import { useApi } from "@/lib/api"

interface Services {
  system: string
  answer: unknown
}

/** The first page of the SAP service catalog of each system this use case reads. */
export function HomePage() {
  const api = useApi()
  const [systems, setSystems] = useState<string[] | null>(null)
  const [error, setError] = useState("")

  useEffect(() => {
    api<{ systems: string[] }>("/systems").then(
      r => setSystems(r.systems),
      e => setError(String(e.message ?? e))
    )
  }, [api])

  if (error) return <p role="alert">{error}</p>
  if (!systems) return <Spinner />
  if (!systems.length) return <p>This use case's SAP access claim reads no system.</p>
  return (
    <div className="flex flex-col gap-4">
      {systems.map(system => (
        <SystemCard key={system} system={system} />
      ))}
    </div>
  )
}

function SystemCard({ system }: { system: string }) {
  const api = useApi()
  const [services, setServices] = useState<Services | null>(null)
  const [error, setError] = useState("")

  useEffect(() => {
    api<Services>(`/services?system=${encodeURIComponent(system)}`).then(setServices, e =>
      setError(String(e.message ?? e))
    )
  }, [api, system])

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>SAP system {system}</h2>
        </CardTitle>
        <CardDescription>The first page of its service catalog, read as the reader client.</CardDescription>
      </CardHeader>
      <CardContent>
        {error ? (
          <p role="alert">{error}</p>
        ) : services ? (
          <pre className="max-h-96 overflow-auto font-mono text-xs">
            {JSON.stringify(services.answer, null, 2)}
          </pre>
        ) : (
          <Spinner />
        )}
      </CardContent>
    </Card>
  )
}
