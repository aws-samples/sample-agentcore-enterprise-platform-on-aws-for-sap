// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useId, useState } from "react"
import { OctagonX } from "lucide-react"
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../ui/alert-dialog"
import { Button } from "../ui/button"
import { Field, FieldDescription, FieldLabel } from "../ui/field"
import { Input } from "../ui/input"

/**
 * A call on the web app's API, as the starter app's `useApi()` makes it: a GET, or
 * `init`'s method with its body as JSON; it throws the API's `error` on a refusal.
 */
export type StopApi = <T>(path: string, init?: { method: string; body?: unknown }) => Promise<T>

/** `GET /stop` (`sap_kit/emergency_stop.py`, PUBLIC_KEYS); times are epoch seconds. */
export interface StopState {
  stands: boolean
  /** The parameter could not be read, so the stop stands with no one who pulled it. */
  unreadable?: boolean
  stopped_at?: number
  stopped_by?: string
  reason?: string
}

/** What the route takes: 1 to 500 characters after trimming. */
export function reasonProblem(reason: string, empty: string): string | null {
  const r = reason.trim()
  if (!r) return empty
  if (r.length > 500) return "At most 500 characters."
  return null
}

/** A reason as a clause: its own closing full stop dropped, since the sentence adds one. */
const asClause = (reason: string) => reason.trim().replace(/[.!?]+$/, "")

function When({ at }: { at?: number }) {
  if (typeof at !== "number") return null
  const date = new Date(at * 1000)
  return <time dateTime={date.toISOString()}>{` on ${date.toLocaleString()}`}</time>
}

const MODES = {
  stop: {
    method: "POST",
    title: "Pull the emergency stop?",
    description:
      "Every run grant is revoked, so no run can make a SAP write, and nothing new starts: no run, no approval and no resume. A run in progress may go on reading until it ends. Nothing new starts until someone clears the stop here.",
    empty: "Say why you are stopping.",
    hint: "One line. Shown to everyone in this app while the stop stands, and kept with the stop.",
    act: "Stop every run",
    acting: "Stopping…",
    variant: "destructive",
  },
  clear: {
    method: "DELETE",
    title: "Clear the stop?",
    description:
      "People can start runs and approve proposals again. Nothing the stop refused starts by itself: start it again.",
    empty: "Say why it is safe to start runs again.",
    hint: "One line, kept with the stop.",
    act: "Clear the stop",
    acting: "Clearing…",
    variant: "default",
  },
} as const

type Mode = keyof typeof MODES

/**
 * The emergency stop (`GET`, `POST`, `DELETE /stop`). Any app user may pull it, with a
 * reason; only a member of the use case's admins group may clear it, and anyone else sees the
 * API's refusal. While it stands it says who pulled it, when and why. Sized for a sidebar's
 * footer.
 */
export function StopControl({ api }: { api: StopApi }) {
  const [state, setState] = useState<StopState | null>(null)
  const [loadError, setLoadError] = useState<string>()
  const [mode, setMode] = useState<Mode | null>(null)
  const [reason, setReason] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const reasonId = useId()

  const load = useCallback(
    () =>
      api<StopState>("/stop").then(
        s => {
          setState(s)
          setLoadError(undefined)
        },
        (e: Error) => setLoadError(e.message)
      ),
    [api]
  )
  // Again on focus, so a stop pulled or cleared elsewhere shows when the person comes back.
  useEffect(() => {
    void load()
    const reload = () => void load()
    window.addEventListener("focus", reload)
    return () => window.removeEventListener("focus", reload)
  }, [load])

  function close() {
    setMode(null)
    setReason("")
    setError(undefined)
  }

  async function act() {
    if (!mode) return
    setBusy(true)
    setError(undefined)
    try {
      await api("/stop", { method: MODES[mode].method, body: { reason: reason.trim() } })
      close()
      await load()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const copy = mode ? MODES[mode] : null
  const problem = copy ? reasonProblem(reason, copy.empty) : null
  const stands = state?.stands === true

  return (
    <div className="flex flex-col gap-2 text-sm">
      {stands ? (
        <div
          role="region"
          aria-label="Emergency stop"
          className="flex flex-col gap-2 rounded-md bg-danger-wash p-2 text-danger-ink"
        >
          <p className="flex items-center gap-1.5 font-medium">
            <OctagonX className="size-3.5 flex-none" aria-hidden="true" />
            Stopped
          </p>
          {state.unreadable ? (
            <p className="min-w-0 break-words">
              The emergency stop could not be read, so every run is refused until it reads again.
              Any app user may clear it.
            </p>
          ) : (
            <p className="min-w-0 break-words">
              {state.stopped_by ?? "Someone"} stopped every run
              <When at={state.stopped_at} />: {asClause(state.reason ?? "no reason recorded")}.
              Nothing new starts until someone clears the stop.
            </p>
          )}
          <Button variant="outline" size="sm" onClick={() => setMode("clear")}>
            Clear the stop
          </Button>
        </div>
      ) : (
        <Button variant="destructive" size="sm" onClick={() => setMode("stop")}>
          <OctagonX />
          Emergency stop
        </Button>
      )}
      {loadError && (
        <p className="text-xs text-muted-foreground">
          The stop&apos;s state cannot be read: {loadError}
        </p>
      )}

      <AlertDialog open={copy !== null} onOpenChange={o => !o && close()}>
        <AlertDialogContent>
          {copy && (
            <>
              <AlertDialogHeader>
                <AlertDialogTitle>{copy.title}</AlertDialogTitle>
                <AlertDialogDescription>{copy.description}</AlertDialogDescription>
              </AlertDialogHeader>
              <Field>
                <FieldLabel htmlFor={reasonId}>Reason</FieldLabel>
                <Input
                  id={reasonId}
                  autoComplete="off"
                  value={reason}
                  maxLength={500}
                  aria-invalid={(!!reason && !!problem) || undefined}
                  onChange={e => setReason(e.target.value)}
                />
                <FieldDescription>{reason && problem ? problem : copy.hint}</FieldDescription>
              </Field>
              {error && (
                <p role="alert" className="text-sm text-destructive">
                  {error}
                </p>
              )}
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <Button
                  variant={copy.variant}
                  disabled={!!problem || busy}
                  onClick={() => void act()}
                >
                  {busy ? copy.acting : copy.act}
                </Button>
              </AlertDialogFooter>
            </>
          )}
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
