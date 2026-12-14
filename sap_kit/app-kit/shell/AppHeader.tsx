// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { Fragment } from "react"
import { Link } from "react-router"
import { Search } from "lucide-react"
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "../ui/breadcrumb"
import { Button } from "../ui/button"
import { Kbd, KbdGroup } from "../ui/kbd"
import { Separator } from "../ui/separator"
import { SidebarTrigger } from "../ui/sidebar"
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip"

/** One step of the trail; the last one is the page you are on and is not a link. */
export interface Crumb {
  label: string
  to?: string
}

/**
 * The band above every page: the sidebar toggle, the trail, and search when the web app has
 * a ⌘K menu. No assistant button: the ask bar at the foot of the page is the way in.
 */
export function AppHeader({
  crumbs,
  onSearch,
  searchLabel = "Search",
}: {
  crumbs: Crumb[]
  onSearch?: () => void
  searchLabel?: string
}) {
  return (
    <header
      data-slot="app-header"
      className="flex h-(--header-height) flex-none items-center gap-2 border-b px-4"
    >
      <Tooltip>
        <TooltipTrigger render={<SidebarTrigger className="-ml-1" />} />
        <TooltipContent>
          Toggle sidebar{" "}
          <KbdGroup>
            <Kbd>⌘</Kbd>
            <Kbd>B</Kbd>
          </KbdGroup>
        </TooltipContent>
      </Tooltip>
      <Separator orientation="vertical" className="mr-1 data-vertical:h-4 data-vertical:self-auto" />
      <Breadcrumb>
        <BreadcrumbList>
          {crumbs.map((c, i) => (
            <Fragment key={`${c.label}-${i}`}>
              {i > 0 && <BreadcrumbSeparator />}
              <BreadcrumbItem>
                {c.to ? (
                  <BreadcrumbLink render={<Link to={c.to} />}>{c.label}</BreadcrumbLink>
                ) : (
                  <BreadcrumbPage>{c.label}</BreadcrumbPage>
                )}
              </BreadcrumbItem>
            </Fragment>
          ))}
        </BreadcrumbList>
      </Breadcrumb>
      {onSearch && (
        <Button
          variant="outline"
          size="sm"
          onClick={onSearch}
          className="ml-auto w-64 justify-start text-muted-foreground"
        >
          <Search />
          {searchLabel}
          <KbdGroup className="ml-auto">
            <Kbd>⌘</Kbd>
            <Kbd>K</Kbd>
          </KbdGroup>
        </Button>
      )}
    </header>
  )
}
