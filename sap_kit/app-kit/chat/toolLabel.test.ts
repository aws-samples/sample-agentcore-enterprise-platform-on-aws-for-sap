// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest"
import { SAP_TOOL_LABELS, bareToolName, toolTick, toolTicker } from "./toolLabel"

describe("toolTick", () => {
  it("names an SAP read by its entity set and key, in the past once it completed", () => {
    const args =
      '{"service_name":"API_PO","entity_set":"A_PurchaseOrder","identifier_fields":{"PurchaseOrder":"4500000123"}}'
    expect(toolTick("sap-s4___odata_read", args, "complete")).toEqual({
      verb: "read",
      subject: "A_PurchaseOrder 4500000123",
      writes: false,
      readOnly: true,
    })
    expect(toolTick("sap-s4___odata_read", args, "executing").verb).toBe("reading")
  })

  it("reads a key out of arguments that are still streaming in", () => {
    const tick = toolTick(
      "odata_read",
      '{"entity_set":"A_SupplierInvoice","filter":"SupplierInvoice eq \'51',
      "streaming"
    )
    expect(tick.subject).toBe("A_SupplierInvoice")
  })

  it("marks a write, and keeps the present tense for one that did not complete", () => {
    const tick = toolTick("odata_update", '{"entity_set":"A_PurchaseOrderItem"}', "incomplete")
    expect(tick).toMatchObject({ verb: "updating", writes: true, readOnly: false })
  })

  it("names a tool it has no verb for as it is", () => {
    expect(toolTick("kb-docs___lookup_policy", '{"query":"travel"}', "complete")).toEqual({
      verb: "ran",
      subject: "lookup_policy travel",
      writes: false,
      readOnly: false,
    })
  })

  it("strips the Gateway target from a tool's name", () => {
    expect(bareToolName("sap-s4___get_metadata")).toBe("get_metadata")
    expect(bareToolName("calculator")).toBe("calculator")
  })
})

describe("toolTicker", () => {
  const ticker = toolTicker({
    verbs: { ...SAP_TOOL_LABELS.verbs, load_sop: { present: "loading", past: "loaded" } },
    readOnly: new Set([...SAP_TOOL_LABELS.readOnly, "load_sop"]),
    subjectKeys: ["process_type", ...SAP_TOOL_LABELS.subjectKeys],
  })

  it("names a use case's own tool with its own verb, keys and read-only set", () => {
    expect(ticker("t___load_sop", '{"process_type":"price_variance"}', "complete")).toEqual({
      verb: "loaded",
      subject: "price_variance",
      writes: false,
      readOnly: true,
    })
  })

  it("leaves the kit's table as it was", () => {
    expect(toolTick("t___load_sop", '{"process_type":"price_variance"}', "complete")).toEqual({
      verb: "ran",
      subject: "load_sop",
      writes: false,
      readOnly: false,
    })
    expect(ticker("t___odata_read", '{"entity_set":"A_Supplier"}', "complete")).toEqual(
      toolTick("t___odata_read", '{"entity_set":"A_Supplier"}', "complete")
    )
  })
})
