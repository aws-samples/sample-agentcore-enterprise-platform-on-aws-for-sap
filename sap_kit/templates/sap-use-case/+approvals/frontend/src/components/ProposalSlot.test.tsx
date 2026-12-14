// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import ProposalSlot from "./ProposalSlot"

const { api } = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock("@/lib/api", () => ({ useApi: () => api }))

const ID = "proposal-0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13"
const WRITE = {
  op: "update" as const,
  service: "API_BUSINESS_PARTNER",
  entity: "A_BusinessPartnerBank",
  key: { BusinessPartner: "1000001", BankIdentification: "0001" },
  fields: [{ name: "IBAN", current: "DE00OLD", proposed: "DE00NEW" }],
}
const STORED = {
  proposal_id: ID,
  target: "sap-s4",
  options: [{ id: "change", label: "Change the IBAN", write: WRITE, digest: "d".repeat(64) }],
  status: "open",
  approvals: 0,
  required: 1,
  consumed: false,
}
// The event's copy carries another digest: the card must post the stored one.
const EVENT = {
  ...STORED,
  options: [{ ...STORED.options[0], digest: "e".repeat(64) }],
}

describe("ProposalSlot", () => {
  beforeEach(() => api.mockReset())

  it("approves with the stored option and digest, then shows the new status", async () => {
    let status = "open"
    api.mockImplementation(async (_path: string, init?: { method: string; body?: unknown }) => {
      if (init) {
        status = "approved"
        return { status }
      }
      return { ...STORED, status, ...(status === "approved" ? { option_id: "change" } : {}) }
    })
    render(<ProposalSlot proposal={EVENT} />)
    const approve = await screen.findByRole("button", { name: /approve/i })
    await waitFor(() => expect(approve).toBeEnabled())
    fireEvent.click(approve)
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith(`/proposals/${ID}/approve`, {
        method: "POST",
        body: { option_id: "change", digest: "d".repeat(64) },
      })
    )
    expect(await screen.findByText("Approved")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /approve/i })).toBeNull()
  })

  it("denies with an empty body", async () => {
    api.mockResolvedValue(STORED)
    render(<ProposalSlot proposal={EVENT} />)
    const deny = await screen.findByRole("button", { name: /deny/i })
    await waitFor(() => expect(deny).toBeEnabled())
    fireEvent.click(deny)
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith(`/proposals/${ID}/deny`, { method: "POST", body: {} })
    )
  })

  it("shows how many approvals of how many the API asks", async () => {
    api.mockResolvedValue({ ...STORED, approvals: 1, required: 2, option_id: "change" })
    render(<ProposalSlot proposal={EVENT} />)
    expect(await screen.findByText("Approvals 1 of 2")).toBeInTheDocument()
  })

  it("shows the API's refusal in its own words", async () => {
    api.mockImplementation(async (_path: string, init?: unknown) => {
      if (init) throw new Error("you started this run; someone else approves its own proposal")
      return STORED
    })
    render(<ProposalSlot proposal={EVENT} />)
    const approve = await screen.findByRole("button", { name: /approve/i })
    await waitFor(() => expect(approve).toBeEnabled())
    fireEvent.click(approve)
    expect(await screen.findByText(/someone else approves/)).toBeInTheDocument()
  })
})
