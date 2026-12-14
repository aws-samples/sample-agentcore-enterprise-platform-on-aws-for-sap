// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { beforeAll, describe, it, expect } from "vitest"
import { render, screen } from "@testing-library/react"
import { MarkdownRenderer } from "./MarkdownRenderer"
import { staysInTab } from "./Markdown"

// The markdown stack loads on demand, so every assertion waits for it.
describe("MarkdownRenderer", () => {
  // The first test after a cold start would otherwise spend findBy's whole timeout on the
  // import. The fallback test runs before this resolves into the lazy cache.
  beforeAll(() => import("./Markdown"))

  it("shows the text as written until the markdown stack loads", () => {
    render(<MarkdownRenderer content="**bold**" />)
    expect(screen.getByText("**bold**")).toBeTruthy()
  })

  it("renders a fenced block as plain code under its language label", async () => {
    render(<MarkdownRenderer content={"```python\nx = 1\n```"} />)
    expect(await screen.findByText("python")).toBeTruthy()
    expect(screen.getByText("x = 1").tagName).toBe("CODE")
  })

  it("opens external prose links in a new tab", async () => {
    render(<MarkdownRenderer content="[docs](https://example.com)" />)
    const link = await screen.findByRole("link", { name: "docs" })
    expect(link.getAttribute("target")).toBe("_blank")
    expect(link.getAttribute("rel")).toBe("noopener noreferrer")
  })

  it("leaves relative links in the same tab", async () => {
    render(<MarkdownRenderer content="[case](/cases/123)" />)
    expect((await screen.findByRole("link", { name: "case" })).getAttribute("target")).toBeNull()
  })

  it("opens a protocol-relative link in a new tab", async () => {
    render(<MarkdownRenderer content="[a](//evil.example/x)" />)
    const link = await screen.findByRole("link", { name: "a" })
    expect(link.getAttribute("href")).toBe("//evil.example/x")
    expect(link.getAttribute("target")).toBe("_blank")
    expect(link.getAttribute("rel")).toBe("noopener noreferrer")
  })

  it("treats only a same-origin path or an anchor as staying in the tab", () => {
    for (const href of ["/cases/1", "#a"]) expect(staysInTab(href)).toBe(true)
    for (const href of ["//evil.example", "/\\evil.example", "https://evil.example", "javascript:x"])
      expect(staysInTab(href)).toBe(false)
  })

  it("keeps a same-origin path and an anchor in the tab", async () => {
    render(<MarkdownRenderer content="[case](/cases/1) [top](#a)" />)
    expect((await screen.findByRole("link", { name: "case" })).getAttribute("target")).toBeNull()
    expect(screen.getByRole("link", { name: "top" }).getAttribute("target")).toBeNull()
  })

  it("renders a link whose URL was stripped as text", async () => {
    render(<MarkdownRenderer content="[run](javascript:alert(1)) done" />)
    expect((await screen.findByText("run")).closest("a")).toBeNull()
    expect(screen.queryByRole("link")).toBeNull()
  })

  it("closes an unterminated code fence while streaming", async () => {
    render(<MarkdownRenderer content={"```json\n{"} />)
    expect(await screen.findByText("json")).toBeTruthy()
  })
})
