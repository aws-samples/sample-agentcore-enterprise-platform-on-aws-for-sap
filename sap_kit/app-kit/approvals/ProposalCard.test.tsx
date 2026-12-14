// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { describe, it, expect, afterAll, afterEach, beforeAll, vi } from "vitest"
import { render, screen, cleanup, fireEvent } from "@testing-library/react"
import { ChatMessage } from "../chat/ChatMessage"
import { ChatViewProvider } from "../chat/ChatView"
import { ProposalCard, proposalRows, type ProposalEvent, type ProposedWrite } from "./ProposalCard"

afterEach(cleanup)
// jsdom has no PointerEvent, which Base UI's radio dispatches on a click; restored after.
const pointerEvent = window.PointerEvent
beforeAll(() => {
  window.PointerEvent ??= MouseEvent as unknown as typeof PointerEvent
})
afterAll(() => {
  window.PointerEvent = pointerEvent
})

const WRITE: ProposedWrite = {
  op: "update",
  service: "API_BUSINESS_PARTNER",
  entity: "A_SupplierCompany",
  key: { Supplier: "10300001", CompanyCode: "1010" },
  fields: [{ name: "PaymentTerms", current: "0004", proposed: "NT30" }],
}
const DIGEST = "a".repeat(64)
const PROPOSAL: ProposalEvent = {
  proposal_id: "proposal-0b6f3c1e-2a4d-4e8f-9c71-5d2e8a9b0c13",
  target: "sap-s4",
  ticket_ref: "TKT-0A1B2C3D",
  options: [{ id: "apply", label: "Make this change", write: WRITE, digest: DIGEST }],
}
const CHOICES: ProposalEvent = {
  ...PROPOSAL,
  options: [
    { id: "apply", label: "Use the new terms", write: WRITE, digest: DIGEST },
    {
      id: "leave",
      label: "Change nothing",
      effect: "The supplier keeps its terms.",
    },
  ],
}

describe("ProposalCard", () => {
  it("shows the web app's own content between the options and the buttons", () => {
    render(
      <ProposalCard proposal={PROPOSAL} onApprove={() => {}} onDeny={() => {}}>
        <p>Above the auto-write limit.</p>
      </ProposalCard>
    )
    const why = screen.getByText("Above the auto-write limit.")
    const approve = screen.getByRole("button", { name: "Approve" })
    expect(why.compareDocumentPosition(approve) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it("keeps Approve and Deny disabled with the reason a person may not decide", () => {
    const onApprove = vi.fn()
    const onDeny = vi.fn()
    render(
      <ProposalCard
        proposal={PROPOSAL}
        onApprove={onApprove}
        onDeny={onDeny}
        disabledReason="Only the pack's approvers decide."
      />
    )
    const approve = screen.getByRole("button", { name: "Approve" })
    const deny = screen.getByRole("button", { name: "Deny" })
    expect(approve).toBeDisabled()
    expect(deny).toBeDisabled()
    expect(approve).toHaveAccessibleDescription("Only the pack's approvers decide.")
    fireEvent.click(approve)
    fireEvent.click(deny)
    expect(onApprove).not.toHaveBeenCalled()
    expect(onDeny).not.toHaveBeenCalled()
  })

  it("shows one option's write, its system, its status and its ticket", () => {
    render(<ProposalCard proposal={PROPOSAL} />)
    expect(screen.getByText("on sap-s4")).toBeInTheDocument()
    expect(screen.getByText("0004")).toBeInTheDocument()
    expect(screen.getByText("NT30")).toBeInTheDocument()
    expect(screen.getByText("Waiting for approval")).toBeInTheDocument()
    expect(screen.getByText("TKT-0A1B2C3D")).toBeInTheDocument()
    expect(screen.queryByRole("link")).toBeNull()
    expect(screen.queryByRole("radio")).toBeNull()
    expect(screen.queryByText(/Approvals/)).toBeNull()
  })

  it("renders a field's value as text, never as markup", () => {
    const hostile = "<img src=x onerror=alert(1)>"
    const write = {
      ...WRITE,
      fields: [{ name: "PaymentTerms", proposed: hostile }],
    }
    const { container } = render(
      <ProposalCard proposal={{ ...PROPOSAL, options: [{ ...PROPOSAL.options[0], write }] }} />
    )
    expect(screen.getByText(hostile)).toBeInTheDocument()
    expect(container.querySelector("img")).toBeNull()
  })

  it("links the ticket only when it is an http or https URL", () => {
    render(<ProposalCard proposal={{ ...PROPOSAL, ticket_ref: "javascript:alert(1)" }} />)
    expect(screen.queryByRole("link")).toBeNull()
    expect(screen.getByText("javascript:alert(1)")).toBeInTheDocument()
    cleanup()
    const url = "https://tickets.example/TKT-0A1B2C3D"
    render(<ProposalCard proposal={{ ...PROPOSAL, ticket_ref: url }} />)
    const link = screen.getByRole("link", { name: url })
    expect(link).toHaveAttribute("href", url)
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
  })

  it("approves one option with its digest, and offers nothing once decided", () => {
    const onApprove = vi.fn()
    const onDeny = vi.fn()
    render(<ProposalCard proposal={PROPOSAL} onApprove={onApprove} onDeny={onDeny} />)
    fireEvent.click(screen.getByRole("button", { name: "Approve" }))
    expect(onApprove).toHaveBeenCalledWith({
      option_id: "apply",
      digest: DIGEST,
    })
    fireEvent.click(screen.getByRole("button", { name: "Deny" }))
    expect(onDeny).toHaveBeenCalledOnce()
    cleanup()
    render(
      <ProposalCard proposal={PROPOSAL} status="approved" onApprove={onApprove} onDeny={onDeny} />
    )
    expect(screen.getByText("Approved")).toBeInTheDocument()
    expect(screen.queryByRole("button")).toBeNull()
  })

  it("offers several options as a choice, and posts no digest for one without a write", () => {
    const onApprove = vi.fn()
    render(<ProposalCard proposal={CHOICES} onApprove={onApprove} onDeny={() => {}} />)
    expect(screen.getAllByRole("radio")).toHaveLength(2)
    expect(screen.getByText("NT30")).toBeInTheDocument()
    expect(screen.getByText("The supplier keeps its terms.")).toBeInTheDocument()
    const approve = screen.getByRole("button", { name: "Approve" })
    expect(approve).toBeDisabled()
    fireEvent.click(screen.getByText("Change nothing"))
    expect(screen.getByRole("radio", { name: "Change nothing" })).toBeChecked()
    fireEvent.click(approve)
    expect(onApprove).toHaveBeenCalledWith({ option_id: "leave" })
  })

  it("counts approvals toward N, and holds the option the first approver chose", () => {
    const onApprove = vi.fn()
    render(
      <ProposalCard
        proposal={CHOICES}
        approvals={1}
        required={2}
        chosen="apply"
        onApprove={onApprove}
        onDeny={() => {}}
      />
    )
    expect(screen.getByRole("status")).toHaveTextContent("Waiting for approvalApprovals 1 of 2")
    expect(screen.getByRole("radio", { name: /Use the new terms/ })).toBeChecked()
    expect(screen.getByRole("radio", { name: /Change nothing/ })).toHaveAttribute(
      "aria-disabled",
      "true"
    )
    fireEvent.click(screen.getByRole("button", { name: "Approve" }))
    expect(onApprove).toHaveBeenCalledWith({
      option_id: "apply",
      digest: DIGEST,
    })
  })

  it("announces a change of status", () => {
    const { rerender } = render(<ProposalCard proposal={PROPOSAL} />)
    expect(screen.getByRole("status")).toHaveTextContent("Waiting for approval")
    rerender(<ProposalCard proposal={PROPOSAL} status="denied" />)
    expect(screen.getByRole("status")).toHaveTextContent("Denied")
  })

  it("shows the API's refusal", () => {
    render(<ProposalCard proposal={PROPOSAL} error="the proposal is denied" />)
    expect(screen.getByRole("alert")).toHaveTextContent("the proposal is denied")
  })

  it("shows a function import as a call of the function on its service, with its parameters", () => {
    const call: ProposedWrite = {
      op: "function_import",
      service: "API_SUPPLIERINVOICE_PROCESS_SRV",
      entity: "Release",
      key: {},
      fields: [
        { name: "SupplierInvoice", proposed: "5100000001" },
        { name: "FiscalYear", proposed: "2026" },
      ],
    }
    render(
      <ProposalCard
        proposal={{
          ...PROPOSAL,
          options: [{ ...PROPOSAL.options[0], write: call }],
        }}
      />
    )
    expect(screen.getByText("Call")).toBeInTheDocument()
    expect(screen.getByText("Release on API_SUPPLIERINVOICE_PROCESS_SRV")).toBeInTheDocument()
    expect(screen.queryByText("Update")).toBeNull()
    expect(screen.getByText("SupplierInvoice")).toBeInTheDocument()
    expect(screen.getByText("5100000001")).toBeInTheDocument()
    expect(screen.getByText("2026")).toBeInTheDocument()
  })

  it("marks a field with no current value as having no baseline", () => {
    expect(proposalRows({ ...WRITE, fields: [{ name: "IBAN", proposed: "DE89" }] })).toEqual([
      { name: "IBAN", after: "DE89", state: "no-baseline" },
    ])
  })

  it("is what the chat renders for a proposal segment, unless the web app fills the slot", () => {
    const message = {
      id: "m1",
      role: "assistant" as const,
      content: "Proposing.",
      timestamp: "2026-12-10T12:00:00.000Z",
      segments: [{ type: "proposal" as const, proposal: PROPOSAL }],
    }
    render(<ChatMessage message={message} />)
    expect(screen.getByText("NT30")).toBeInTheDocument()
    cleanup()
    const Slot = ({ proposal }: { proposal: ProposalEvent }) => <p>slot {proposal.proposal_id}</p>
    render(
      <ChatViewProvider value={{ Proposal: Slot }}>
        <ChatMessage message={message} />
      </ChatViewProvider>
    )
    expect(screen.getByText(`slot ${PROPOSAL.proposal_id}`)).toBeInTheDocument()
  })
})
