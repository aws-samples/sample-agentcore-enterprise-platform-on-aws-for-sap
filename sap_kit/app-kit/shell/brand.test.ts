// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { expect, it } from "vitest"
import { monogramOf } from "./brand"
import { displayName } from "./identity"

it("makes a monogram from the first two words, or the first two letters of one", () => {
  expect(monogramOf("Accounts Desk")).toBe("AD")
  expect(monogramOf("Finance")).toBe("FI")
  expect(monogramOf("vendor-desk")).toBe("VE")
  expect(monogramOf("— —", "BO")).toBe("BO")
})

it("names the account as a person would pick: name, given and family, then the identifiers", () => {
  expect(displayName({ name: "Jane Q. Doe", given_name: "Jane", family_name: "Doe" })).toBe("Jane Q. Doe")
  expect(displayName({ given_name: "Jane", family_name: "Doe" })).toBe("Jane Doe")
  expect(displayName({ given_name: "Jane" })).toBe("Jane")
  expect(displayName({ preferred_username: "jdoe", email: "jane@example.com" })).toBe("jdoe")
  expect(displayName({ email: " jane@example.com " })).toBe("jane@example.com")
  expect(displayName({ sub: "0f3c" })).toBe("0f3c")
  expect(displayName(undefined)).toBeNull()
})
