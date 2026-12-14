// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import type { ComponentType, ReactNode } from "react"
import { Link, useLocation } from "react-router"
import { ArrowUpRight } from "lucide-react"
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
} from "../ui/sidebar"
import type { Brand } from "./brand"

export interface NavItem {
  label: string
  /** A page of this app. */
  to?: string
  /** A page elsewhere, opened in a new tab. */
  href?: string
  icon?: ComponentType
  /** Active on `to` itself only, not on the pages under it. */
  exact?: boolean
  /** The collapsed sidebar's tooltip; the label, when left out. */
  tooltip?: string
  /** A count beside the item, and what a screen reader says for it. */
  badge?: { text: string; label: string }
  /** After the label, inside the button: a marker, say. */
  extra?: ReactNode
}

/** A group of items; one with no label sits at the top, unheaded. */
export interface NavGroup {
  label?: string
  items: NavItem[]
}

function Item({ item, pathname }: { item: NavItem; pathname: string }) {
  const { to, href, label, icon: Icon } = item
  const active =
    to !== undefined &&
    (item.exact ? pathname === to : pathname === to || pathname.startsWith(`${to}/`))
  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        render={
          href ? <a href={href} target="_blank" rel="noopener noreferrer" /> : <Link to={to ?? "/"} />
        }
        isActive={active}
        tooltip={item.tooltip ?? (href ? `${label} (opens in a new tab)` : label)}
      >
        {Icon && <Icon />}
        <span className="truncate">{label}</span>
        {item.extra}
        {href && <ArrowUpRight className="ml-auto text-muted-foreground" />}
      </SidebarMenuButton>
      {item.badge && (
        <SidebarMenuBadge aria-label={item.badge.label}>{item.badge.text}</SidebarMenuBadge>
      )}
    </SidebarMenuItem>
  )
}

/**
 * An app's navigation: its brand over the groups it passes, and a footer (the account
 * menu, say). Collapses to icons with ⌘B, the header's toggle or the rail on its edge, and
 * each icon then has a tooltip with its name. A group with no items is left out.
 */
export function AppSidebar({
  brand,
  home,
  groups,
  footer,
}: {
  brand: Brand
  /** Where the brand links to. */
  home: string
  groups: NavGroup[]
  footer?: ReactNode
}) {
  const { pathname } = useLocation()
  return (
    <Sidebar collapsible="icon" role="navigation" aria-label="Main">
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" render={<Link to={home} />} tooltip={brand.name}>
              <span className="flex aspect-square size-8 items-center justify-center rounded-lg bg-primary text-xs font-semibold text-primary-foreground">
                {brand.monogram}
              </span>
              <span className="grid flex-1 text-left leading-tight">
                <span className="truncate text-sm font-semibold">{brand.name}</span>
                <span className="truncate text-xs text-muted-foreground">{brand.subtitle}</span>
              </span>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>

      <SidebarContent>
        {groups
          .filter(group => group.items.length > 0)
          .map((group, i) => {
            const menu = (
              <SidebarMenu>
                {group.items.map(item => (
                  <Item key={item.to ?? item.href ?? item.label} item={item} pathname={pathname} />
                ))}
              </SidebarMenu>
            )
            return group.label ? (
              <SidebarGroup key={group.label}>
                <SidebarGroupLabel>{group.label}</SidebarGroupLabel>
                <SidebarGroupContent>{menu}</SidebarGroupContent>
              </SidebarGroup>
            ) : (
              <SidebarGroup key={`group-${i}`}>{menu}</SidebarGroup>
            )
          })}
      </SidebarContent>

      {footer && <SidebarFooter>{footer}</SidebarFooter>}
      <SidebarRail />
    </Sidebar>
  )
}
