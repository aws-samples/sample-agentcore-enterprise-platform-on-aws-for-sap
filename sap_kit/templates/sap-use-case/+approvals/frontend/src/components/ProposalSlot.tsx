// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useCallback, useEffect, useState } from "react"
import {
  ProposalCard,
  type Approval,
  type ProposalEvent,
  type ProposalStatus,
} from "@sap-kit/app/approvals/ProposalCard"
import { useApi } from "@/lib/api"

/** `GET /proposals/{id}` (sap_kit/runs/approval_store.py, `view`). */
type Stored = ProposalEvent & {
  status: ProposalStatus
  approvals: number
  required: number
  consumed: boolean
  option_id?: string
}

/**
 * The chat's proposal card: the proposal as the API stores it, not the event's copy, so the
 * card shows what an approval would write. Approve posts the option and digest the card
 * hands back; the API decides who may approve and when, and its refusal shows on the card.
 */
export default function ProposalSlot({ proposal }: { proposal: ProposalEvent }) {
  const api = useApi()
  const [stored, setStored] = useState<Stored | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  const path = `/proposals/${encodeURIComponent(proposal.proposal_id)}`

  const load = useCallback(() => api<Stored>(path).then(setStored), [api, path])
  useEffect(() => {
    load().catch((e: Error) => setError(e.message))
  }, [load])

  const decide = async (verb: "approve" | "deny", body: Approval | Record<string, never>) => {
    setBusy(true)
    setError(undefined)
    try {
      await api(`${path}/${verb}`, { method: "POST", body })
      await load()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <ProposalCard
      proposal={stored ?? proposal}
      status={stored?.status ?? "open"}
      approvals={stored?.approvals}
      required={stored?.required}
      chosen={stored?.option_id}
      onApprove={approval => void decide("approve", approval)}
      onDeny={() => void decide("deny", {})}
      busy={busy || stored === null}
      error={error}
    />
  )
}
