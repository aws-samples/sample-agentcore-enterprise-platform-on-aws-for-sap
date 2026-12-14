// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ComponentType, ReactNode } from "react"
import { useNavigate } from "react-router"
import { Sparkles } from "lucide-react"
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "../ui/command"

export interface CommandEntry {
  /** What cmdk matches the query against, and the entry's key in its section. */
  value: string
  label: ReactNode
  icon?: ComponentType
  /** A page to go to; else `onSelect` runs. */
  to?: string
  onSelect?: () => void
}

export interface CommandSection {
  heading: string
  entries: CommandEntry[]
}

function Entry({ entry, onChoose }: { entry: CommandEntry; onChoose: (entry: CommandEntry) => void }) {
  const Icon = entry.icon
  return (
    <CommandItem value={entry.value} onSelect={() => onChoose(entry)}>
      {Icon && <Icon />}
      {entry.label}
    </CommandItem>
  )
}

/**
 * ⌘K: the web app's sections (its pages, and whatever it looks up as you type, which is why
 * the query is the web app's), and with `onAsk`, a question to the assistant about what was
 * typed. Choosing an entry closes the menu and clears the query.
 */
export function CommandMenu({
  open,
  onOpenChange,
  query,
  onQueryChange,
  sections,
  onAsk,
  title = "Search",
  description = "Search pages",
  placeholder = "Search",
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  query: string
  onQueryChange: (query: string) => void
  sections: CommandSection[]
  onAsk?: (question: string) => void
  title?: string
  description?: string
  placeholder?: string
}) {
  const navigate = useNavigate()
  const question = query.trim()

  const choose = (entry: CommandEntry) => {
    onOpenChange(false)
    onQueryChange("")
    if (entry.to) navigate(entry.to)
    else entry.onSelect?.()
  }

  return (
    <CommandDialog open={open} onOpenChange={onOpenChange} title={title} description={description}>
      <Command>
        <CommandInput placeholder={placeholder} value={query} onValueChange={onQueryChange} />
        <CommandList>
          <CommandEmpty>Nothing matches.</CommandEmpty>
          {onAsk && question && (
            <CommandGroup heading="Assistant">
              <CommandItem
                value={`ask ${query}`}
                onSelect={() => {
                  onOpenChange(false)
                  onAsk(question)
                  onQueryChange("")
                }}
              >
                <Sparkles />
                Ask the assistant about “{question}”
              </CommandItem>
            </CommandGroup>
          )}
          {sections
            .filter(section => section.entries.length > 0)
            .map(section => (
              <CommandGroup key={section.heading} heading={section.heading}>
                {section.entries.map(entry => (
                  <Entry key={entry.value} entry={entry} onChoose={choose} />
                ))}
              </CommandGroup>
            ))}
        </CommandList>
      </Command>
    </CommandDialog>
  )
}
