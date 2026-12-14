// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { useState, type ReactNode } from "react"
import { useAuth } from "react-oidc-context"
import { ChevronsUpDown, Info, LogOut, SunMoon, Users } from "lucide-react"
import { useSkin, type Skin } from "../hooks/useSkin"
import { useTheme, type ThemePref } from "../hooks/useTheme"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../ui/alert-dialog"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "../ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "../ui/dropdown-menu"
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem } from "../ui/sidebar"
import type { Brand } from "./brand"
import { displayName } from "./identity"
import { signOut, type SignOutSettings } from "./session"

function initials(name: string): string {
  return name
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map(w => w[0]!.toUpperCase())
    .join("")
}

/**
 * The account row at the foot of the sidebar, and its menu: who you are and your groups, the
 * theme and style (light or dark, default or Fiori), the web app's own `items`, About, and Sign
 * out, with a confirm since it ends the session. The groups are shown, never checked: the API
 * and the run channel decide access.
 */
export function NavUser({
  brand,
  settings,
  onSessionEnd,
  items,
}: {
  brand: Brand
  /** The app's aws-exports.json loader, for the client and the logout URL. */
  settings: () => Promise<SignOutSettings>
  /** Called after the kit's own wipe, before the redirect. */
  onSessionEnd?: () => void
  /** Menu items of the web app's own, after Appearance. */
  items?: ReactNode
}) {
  const auth = useAuth()
  const { pref, choose } = useTheme()
  const { skin, choose: chooseSkin } = useSkin()
  const [about, setAbout] = useState(false)
  const [confirmOut, setConfirmOut] = useState(false)

  const profile = auth.user?.profile
  const name = displayName(profile) ?? "Signed in"
  const email = typeof profile?.email === "string" ? profile.email : ""
  const groups = Array.isArray(profile?.["cognito:groups"])
    ? (profile["cognito:groups"] as string[])
    : []

  const leave = async () => signOut(auth, await settings(), onSessionEnd)

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger render={<SidebarMenuButton size="lg" />}>
            <span className="flex size-8 flex-none items-center justify-center rounded-lg bg-muted text-xs font-semibold">
              {initials(name)}
            </span>
            <span className="grid flex-1 text-left leading-tight">
              <span className="truncate text-sm font-medium">{name}</span>
              {email && <span className="truncate text-xs text-muted-foreground">{email}</span>}
            </span>
            <ChevronsUpDown className="ml-auto text-muted-foreground" />
          </DropdownMenuTrigger>
          <DropdownMenuContent side="right" align="end" className="w-64">
            <DropdownMenuGroup>
              <DropdownMenuLabel className="font-normal">
                <span className="block truncate font-medium text-foreground">{name}</span>
                {email && <span className="block truncate text-xs text-muted-foreground">{email}</span>}
              </DropdownMenuLabel>
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuItem disabled>
                <Users />
                <span className="truncate">{groups.length ? groups.join(", ") : "No groups"}</span>
              </DropdownMenuItem>
              <DropdownMenuSub>
                <DropdownMenuSubTrigger>
                  <SunMoon />
                  Appearance
                </DropdownMenuSubTrigger>
                <DropdownMenuSubContent>
                  <DropdownMenuRadioGroup value={pref} onValueChange={v => choose(v as ThemePref)}>
                    <DropdownMenuRadioItem value="system">System</DropdownMenuRadioItem>
                    <DropdownMenuRadioItem value="light">Light</DropdownMenuRadioItem>
                    <DropdownMenuRadioItem value="dark">Dark</DropdownMenuRadioItem>
                  </DropdownMenuRadioGroup>
                  <DropdownMenuSeparator />
                  <DropdownMenuGroup>
                    <DropdownMenuLabel>Style</DropdownMenuLabel>
                    <DropdownMenuRadioGroup value={skin} onValueChange={v => chooseSkin(v as Skin)}>
                      <DropdownMenuRadioItem value="default">Default</DropdownMenuRadioItem>
                      <DropdownMenuRadioItem value="fiori">Fiori</DropdownMenuRadioItem>
                    </DropdownMenuRadioGroup>
                  </DropdownMenuGroup>
                </DropdownMenuSubContent>
              </DropdownMenuSub>
              {items}
              <DropdownMenuItem onClick={() => setAbout(true)}>
                <Info />
                About
              </DropdownMenuItem>
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuItem onClick={() => setConfirmOut(true)}>
                <LogOut />
                Sign out
              </DropdownMenuItem>
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>

        <Dialog open={about} onOpenChange={setAbout}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{brand.name}</DialogTitle>
              <DialogDescription>
                {brand.subtitle}
                {brand.release ? `, release ${brand.release}` : ""}.
              </DialogDescription>
            </DialogHeader>
            <p className="text-sm text-muted-foreground">
              This is sample code, not for production use as is. Review the production readiness
              checklist before you rely on it.
            </p>
          </DialogContent>
        </Dialog>

        <AlertDialog open={confirmOut} onOpenChange={setConfirmOut}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Sign out?</AlertDialogTitle>
              <AlertDialogDescription>
                Any conversation with the assistant in this window is cleared.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Cancel</AlertDialogCancel>
              <AlertDialogAction onClick={() => void leave()}>Sign out</AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </SidebarMenuItem>
    </SidebarMenu>
  )
}
