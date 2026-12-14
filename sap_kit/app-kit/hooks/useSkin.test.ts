// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { afterEach, describe, expect, it } from "vitest"
import { act, renderHook } from "@testing-library/react"
import { readSkin, useSkin } from "./useSkin"

afterEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove("fiori")
})

describe("useSkin", () => {
  it("starts on the default look with nothing stored", () => {
    const { result } = renderHook(() => useSkin())
    expect(result.current.skin).toBe("default")
    expect(document.documentElement.classList.contains("fiori")).toBe(false)
  })

  it("applies and stores Fiori, and goes back", () => {
    const { result } = renderHook(() => useSkin())
    act(() => result.current.choose("fiori"))
    expect(document.documentElement.classList.contains("fiori")).toBe(true)
    expect(localStorage.getItem("ui.skin")).toBe("fiori")
    act(() => result.current.choose("default"))
    expect(document.documentElement.classList.contains("fiori")).toBe(false)
  })

  it("reads anything but fiori as the default", () => {
    localStorage.setItem("ui.skin", "neon")
    expect(readSkin()).toBe("default")
  })
})
