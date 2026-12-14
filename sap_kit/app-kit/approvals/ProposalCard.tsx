// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useId, useState, type ReactNode } from "react"
import type { ProposalEvent, ProposalOption, ProposalStatus, ProposedWrite } from "../run/types.ts"
import { Badge } from "../ui/badge"
import { Button } from "../ui/button"
import { RadioGroup, RadioGroupItem } from "../ui/radio-group"
import type { DiffRow } from "./diffRows"
import { WriteDiff } from "./WriteDiff"

export type { ProposalEvent, ProposalOption, ProposalStatus, ProposedWrite } from "../run/types.ts"

/** What Approve posts (`POST /proposals/{id}/approve`): the option, and its write's digest. */
export interface Approval {
  option_id: string
  digest?: string
}

const STATUS: Record<ProposalStatus, string> = {
  open: "Waiting for approval",
  approved: "Approved",
  denied: "Denied",
  superseded: "Superseded",
}

/** The diff rows of a proposed write: `current` is the agent's read, so it is unverified. */
export function proposalRows(write: ProposedWrite): DiffRow[] {
  return write.fields.map(field =>
    field.current === undefined
      ? { name: field.name, after: field.proposed, state: "no-baseline" }
      : {
          name: field.name,
          before: field.current,
          after: field.proposed,
          state: "unverified",
        }
  )
}

/** The ticket's URL, normalised, when it is an http or https one; anything else is text. */
function linkable(ref: string): string | undefined {
  try {
    const url = new URL(ref)
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : undefined
  } catch {
    return undefined
  }
}

/** The header of a write: a function import reads "Call <function> on <service>". */
function writeTarget(write: ProposedWrite) {
  if (write.op === "function_import") {
    return { verb: "Call", record: `${write.entity} on ${write.service}` }
  }
  return {
    verb: write.op === "create" ? "Create" : "Update",
    record: `${write.service} / ${write.entity}`,
    key: Object.entries(write.key)
      .map(([name, value]) => `${name} ${value}`)
      .join(", "),
  }
}

function OptionWrite({ write }: { write: ProposedWrite }) {
  return (
    <WriteDiff rows={proposalRows(write)} label="Proposed" hideLabel target={writeTarget(write)} />
  )
}

/** An option's heading, words and write. */
function OptionBody({ option, heading }: { option: ProposalOption; heading?: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1.5">
      {heading}
      {option.effect && <p className="text-xs text-muted-foreground">{option.effect}</p>}
      {option.write && <OptionWrite write={option.write} />}
    </div>
  )
}

/**
 * A proposed SAP change: the SAP system it writes, its options, its status and its ticket.
 * One option shows as its write; several are a choice, each with its write when it has one.
 * Approve and Deny show on an open proposal when the web app passes them, and Approve hands
 * back what to post. Once an approver has chosen (`chosen`), the others approve that option
 * or deny. Every value renders as text. `children` is the web app's own content, between the
 * options and the buttons (its reasons, say); `disabledReason` keeps both buttons disabled and
 * says why, for a person the web app knows the API would refuse.
 */
export function ProposalCard({
  proposal,
  status = "open",
  approvals = 0,
  required = 1,
  chosen,
  onApprove,
  onDeny,
  busy = false,
  error,
  disabledReason,
  children,
}: {
  proposal: ProposalEvent
  status?: ProposalStatus
  /** Approvals so far, of the `required` the API asks (`APPROVALS_REQUIRED`). */
  approvals?: number
  required?: number
  /** The option the approvers so far chose (the view's `option_id`). */
  chosen?: string
  onApprove?: (approval: Approval) => void
  onDeny?: () => void
  busy?: boolean
  error?: string
  /** Why this person may not decide; Approve and Deny stay disabled and show it. */
  disabledReason?: string | null
  children?: ReactNode
}) {
  const ids = useId()
  const { options } = proposal
  const [picked, setPicked] = useState<string>()
  const selected = chosen ?? (options.length === 1 ? options[0].id : picked)
  const option = options.find(o => o.id === selected)
  const open = status === "open"
  const href = proposal.ticket_ref ? linkable(proposal.ticket_ref) : undefined
  const approve = () => {
    if (!option) return
    const { id, digest } = option
    onApprove?.(digest ? { option_id: id, digest } : { option_id: id })
  }

  return (
    <section
      aria-label="Proposed SAP change"
      className="my-2 flex flex-col gap-2 rounded-lg border bg-card p-3 text-sm"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">Proposed change</span>
        {/* The SAP system the write goes to: approval and its use are pinned to it. */}
        {proposal.target && (
          <span className="font-mono text-xs text-muted-foreground">{`on ${proposal.target}`}</span>
        )}
        <span role="status" className="flex items-center gap-2">
          <Badge variant={open ? "secondary" : "outline"}>{STATUS[status]}</Badge>
          {required > 1 && (
            <span className="text-xs text-muted-foreground tabular-nums">
              {`Approvals ${approvals} of ${required}`}
            </span>
          )}
        </span>
        {proposal.ticket_ref &&
          (href ? (
            <a href={href} target="_blank" rel="noopener noreferrer" className="text-xs underline">
              {proposal.ticket_ref}
            </a>
          ) : (
            <span className="font-mono text-xs text-muted-foreground">{proposal.ticket_ref}</span>
          ))}
      </div>
      {options.length === 1 ? (
        <OptionBody
          option={options[0]}
          // The label only where it says something the diff does not.
          heading={!options[0].write && <p className="font-medium">{options[0].label}</p>}
        />
      ) : (
        <RadioGroup
          aria-label="Options"
          value={selected ?? null}
          onValueChange={value => setPicked(String(value))}
          disabled={!open || !onApprove || chosen !== undefined}
          className="gap-3"
        >
          {options.map(o => (
            <div key={o.id} className="flex items-start gap-2">
              <RadioGroupItem
                id={`${ids}-${o.id}`}
                value={o.id}
                aria-labelledby={`${ids}-${o.id}-label`}
                className="mt-0.5"
              />
              <OptionBody
                option={o}
                heading={
                  <label
                    id={`${ids}-${o.id}-label`}
                    htmlFor={`${ids}-${o.id}`}
                    className="font-medium"
                  >
                    {o.label}
                  </label>
                }
              />
            </div>
          ))}
        </RadioGroup>
      )}
      {children}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
      {open && (onApprove || onDeny) && (
        <div className="flex flex-col gap-1">
          <div className="flex gap-2">
            {onApprove && (
              <Button
                size="sm"
                disabled={busy || !option || !!disabledReason}
                aria-describedby={disabledReason ? `${ids}-why` : undefined}
                onClick={approve}
              >
                Approve
              </Button>
            )}
            {onDeny && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy || !!disabledReason}
                aria-describedby={disabledReason ? `${ids}-why` : undefined}
                onClick={onDeny}
              >
                Deny
              </Button>
            )}
          </div>
          {disabledReason && (
            <p id={`${ids}-why`} className="text-xs text-muted-foreground">
              {disabledReason}
            </p>
          )}
        </div>
      )}
    </section>
  )
}
