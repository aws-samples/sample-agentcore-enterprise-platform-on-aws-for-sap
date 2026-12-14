// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

/**
 * What a tool row in the chat says: a verb and the thing it acted on.
 *
 * Display-only. The verbs cover the SAP layer's tools (`layers/sap`, `SAP_TOOLS`) and the
 * knowledge layer's `Retrieve`; any other tool is named as it is, "ran <tool>". If this
 * drifts from the tool set, an endpoint that returns labels is the upgrade, not a parser.
 */

import type { ToolCallStatus } from "../run/types.ts"

/**
 * Gateway targets prefix their tools: `target___odata_read`. A person should read the
 * name of the SAP call, not the Gateway's plumbing.
 */
export function bareToolName(name: string): string {
  return (name || "").split("___").pop() || ""
}

export type ToolVerb = { present: string; past: string; writes?: true }

/**
 * What an app's tool rows know: each tool's verb (`writes` marks the calls that change
 * SAP), the calls that change nothing anywhere, and the argument keys that name the object,
 * first present wins. A use case with tools of its own spreads this table into its own and
 * hands that to `toolTicker`.
 */
export interface ToolLabels {
  verbs: Record<string, ToolVerb>
  readOnly: ReadonlySet<string>
  subjectKeys: readonly string[]
}

export const SAP_TOOL_LABELS: ToolLabels = {
  verbs: {
    odata_read: { present: "reading", past: "read" },
    odata_count: { present: "counting", past: "counted" },
    odata_update: { present: "updating", past: "updated", writes: true },
    odata_create: { present: "creating", past: "created", writes: true },
    odata_function_import: { present: "calling", past: "called", writes: true },
    find_sap_services: { present: "finding the service for", past: "found the service for" },
    get_metadata: { present: "reading the metadata for", past: "read the metadata for" },
    get_service_hints: { present: "reading the hints for", past: "read the hints for" },
    Retrieve: {
      present: "searching company documents for",
      past: "searched company documents for",
    },
  },
  readOnly: new Set([
    "odata_read",
    "odata_count",
    "find_sap_services",
    "get_metadata",
    "get_service_hints",
    "Retrieve",
  ]),
  // Order matters where a call carries two: `odata_function_import` has both
  // `function_name` and `service_name`, and the function is what a person recognises.
  subjectKeys: ["entity_set", "function_name", "query", "service_name", "text"],
}

/** `identifier_fields`/`parameters` are objects; their scalar values are the key. */
const KEY_OBJECT_RE = /"(?:identifier_fields|parameters)"\s*:\s*\{([^}]*)\}/
const SCALAR_RE = /:\s*(?:"([^"]*)"|(-?\d+(?:\.\d+)?))/g
/** An OData `$filter` string; the document number is whatever it quotes. */
const FILTER_RE = /"filter"\s*:\s*"((?:[^"\\]|\\.)*)"/
const QUOTED_RE = /'([^']*)'/g

/** Long enough for `A_PurchaseOrderItem 4500000123/10`, short enough to stay one line. */
const SUBJECT_MAX = 56

function keyFrom(args: string): string | undefined {
  const fields = KEY_OBJECT_RE.exec(args)
  if (fields) {
    const values = [...fields[1].matchAll(SCALAR_RE)]
      .map(m => m[1] ?? m[2])
      .filter((v): v is string => Boolean(v))
    if (values.length) return values.join("/")
  }
  const filter = FILTER_RE.exec(args)
  if (filter) {
    const quoted = [...filter[1].matchAll(QUOTED_RE)].map(m => m[1]).filter(Boolean)
    if (quoted.length) return quoted.join("/")
  }
  return undefined
}

export type ToolTick = {
  /** "read", "updating": past tense only for a call that actually completed. */
  verb: string
  /** The object acted on, or undefined when the arguments named nothing. */
  subject?: string
  /** True for the calls that change SAP, so the row can carry more weight. */
  writes: boolean
  /** True for a call that changes nothing anywhere, so a failed one changed nothing. */
  readOnly: boolean
}

/**
 * A `toolTick` for one table. Past tense is reserved for `complete`. An `error` or
 * `incomplete` call reads as the attempt it was, because `incomplete` means the run stopped
 * without a result and the write may well have landed.
 */
export function toolTicker(
  labels: ToolLabels
): (name: string, args: string, status: ToolCallStatus) => ToolTick {
  const subjectRe = new RegExp(`"(${labels.subjectKeys.join("|")})"\\s*:\\s*"([^"]*)"`, "g")

  // Regexes rather than `JSON.parse`: a live call's arguments stream in token by token, so
  // the blob is usually not valid JSON yet.
  const firstOf = (args: string): string | undefined => {
    const found = new Map<string, string>()
    for (const [, key, value] of args.matchAll(subjectRe)) {
      if (value && !found.has(key)) found.set(key, value)
    }
    for (const key of labels.subjectKeys) {
      const value = found.get(key)
      if (value) return value
    }
    return undefined
  }

  return (name, args, status) => {
    const bare = bareToolName(name)
    const verb = labels.verbs[bare]
    const blob = args || ""

    let subject = firstOf(blob)
    const key = keyFrom(blob)
    if (subject && key && !subject.includes(key)) subject = `${subject} ${key}`
    else if (!subject) subject = key
    if (subject && subject.length > SUBJECT_MAX) subject = `${subject.slice(0, SUBJECT_MAX - 1)}…`

    const done = status === "complete"
    if (!verb)
      return {
        verb: done ? "ran" : "running",
        subject: subject ? `${bare} ${subject}` : bare,
        writes: false,
        readOnly: false,
      }
    return {
      verb: done ? verb.past : verb.present,
      subject,
      writes: Boolean(verb.writes),
      readOnly: labels.readOnly.has(bare),
    }
  }
}

/** The kit's own table: the SAP layer's tools and the knowledge layer's `Retrieve`. */
export const toolTick = toolTicker(SAP_TOOL_LABELS)
