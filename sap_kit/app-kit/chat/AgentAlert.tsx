// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ReactNode } from "react"
import { AlertTriangle, XCircle } from "lucide-react"
import { cn } from "cn"

/** A run that stopped on purpose (warning) or failed (error), inside the agent's turn. */
const LEVEL = {
  warning: {
    icon: AlertTriangle,
    tone: "border-muted-foreground/40 bg-muted text-muted-foreground",
  },
  error: { icon: XCircle, tone: "border-danger bg-danger-wash text-danger-ink" },
}

export function AgentAlert({
  level,
  children,
}: {
  level: keyof typeof LEVEL
  children: ReactNode
}) {
  const { icon: Icon, tone } = LEVEL[level]
  return (
    <div
      role={level === "error" ? "alert" : "status"}
      className={cn("my-2 flex items-start gap-2 rounded-lg border-l-4 px-3 py-2 text-xs", tone)}
    >
      <Icon className="mt-0.5 size-3.5 flex-none" />
      <div className="flex-1">{children}</div>
    </div>
  )
}
