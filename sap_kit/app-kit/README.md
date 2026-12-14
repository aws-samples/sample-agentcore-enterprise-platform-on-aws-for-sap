<!--
Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: Apache-2.0
-->

# App kit

`@sap-kit/app` holds the parts that more than one use case's app uses: the stock
shadcn components on Base UI (`ui/`), the chat with a use case's agent (`chat/`), the run
protocol it follows (`run/`), the write diff, the proposal card and the emergency stop
(`approvals/`), two hooks the components need
(`hooks/`) and the shared design tokens (`styles/tokens.css`). An app imports a part by
its path, such as `@sap-kit/app/ui/button`.

## App setup

The app's `frontend/` has:

- `"@sap-kit/app": "file:../../../sap_kit/app-kit"` in `dependencies`;
- `install-links=true` in `.npmrc`, so npm installs a copy of the kit, whose imports resolve
  from the web app's own `node_modules`;
- in `src/styles/globals.css`, after the Tailwind imports:

  ```css
  @import "@sap-kit/app/styles/tokens.css";
  @source "../../node_modules/@sap-kit/app";
  ```

- the script `"kit": "node ../../../sap_kit/app-kit/refresh.mjs"`, run by `predev`,
  `prebuild` and `pretest`, so an edit to the kit reaches the web app's copy. It runs from the
  kit's source, so a `node_modules` that predates the kit still works, and copies that source
  over `node_modules/@sap-kit/app` without npm, which would rewrite the lock.

`sap_kit/webapp.py` builds an app that depends on the kit: with the local npm, or in Docker,
where it mounts this folder at the path the `file:` spec names.

## Kit rules

- The kit declares what it imports as `peerDependencies` only. A part that an app may not
  use goes in `peerDependenciesMeta` as optional.
- The peer ranges use the apps' current caret ranges (a caret on 0.x pins the minor), so the
  kit and every app bump a shared dependency together.
- Imports inside the kit are relative, never `@/`.
- The kit's tests run in an app's vitest suite whose `include` names
  `node_modules/@sap-kit/app/**`, with jsdom and Testing Library: the starter app's
  (`sap-use-case` template; the fork's CI runs it on a scaffold).
- To add a stock shadcn component, run `npx shadcn add <component>` in an app, move the file
  here into `ui/`, and change its `@/components/ui/` imports to `./`.
- `sap_kit/tests/test_app_kit.py` checks these rules.

## Chat

`chat/useRunChat` is an app's conversation with its use case's agent, on the backend in
`sap_kit/webapp_runs.py` (`sap_kit/README.md`, "App runs and the agent"):

```tsx
const chat = useRunChat({
  api: config.apiUrl, // aws-exports.json
  events: { httpDomain: config.runEventsHttpDomain, realtimeDomain: config.runEventsRealtimeDomain },
  getIdToken: async () => auth.user?.id_token,
  subject, // optional {kind, id, label?}; the kit never reads kind
  follow, // optional ["/runs/<prefix>/*"]: every run under the prefix, from its first frame
  onRunEnd, // optional (slot, runId) => void; also onFrame and onIdle
})
```

- A turn is `POST /runs`. Its answer arrives on the run's channel, `/runs/<session_id>`,
  which the hook subscribes to before it takes a first question. A run about a subject is
  on the channel its 202 names, which the hook follows from then on. An app that lists
  every run of a kind of subject passes `follow: ["/runs/<prefix>/*"]`, so each run renders
  from its first frame, whoever started it. Each channel has a socket of its own, kept across
  renders; a channel one segment under a followed `/<prefix>/*` shares that socket.
- The turn ends on the run's `RUN_FINISHED` or `RUN_ERROR`, whatever that event's `seq`,
  even a repeat or after a gap (`run/runFollower.ts`).
- One turn per slot: sending to a slot is off until its turn ends, and turns on different
  subjects run side by side (`isRunning(slot)`). A run without a subject claims nothing on the
  server, so a second send would put two runs on one runtime session. `send(text, turn?)`
  takes a turn's own `prompt` (sent in place of the text shown), `body` (the use case's
  fields; the kit's win), `subject`, `generated` (the input is left alone) and `silent`
  (nothing shown), and answers the refusal, or null. Stop (`POST /runs/stop`) ends the turn
  once the runtime confirms; with a subject it reaches the subject's run whoever started it,
  and it needs no turn of this hook's own. New conversation ends the turn's run on screen, a
  run cleared before its 202 included, and without a subject starts a new session.
- The session id is a UUID per tab and per hook, never stored: a reload starts a new
  conversation.
- A start that is refused or fails takes a typed question back into the input and shows the
  API's own words. A 409 whose `error` is `already_running` reads "<subject> already has a
  run in progress."; any other refusal shows its `error`.

`chat/AskBar` and `chat/AssistantPanel` render it: the bar floats at the foot of the page,
and the panel sits beside it. The panel is a module of its own, so an app can load it with
`React.lazy`, as the starter app does; that keeps the chat surface, the Markdown and
Base UI's menu and tooltip out of the main chunk, and `bundle-check.mjs` (run after a build)
fails on a chunk over 500 kB or a missing lazy chunk. The app places them and binds ⌘J.
Their sizes are `--ask-bar-height`, `--ask-bar-offset` and `--assistant-width` in `styles/tokens.css`. The
transcript lives in `chat/transcript.ts`, outside React state, so a streamed token re-renders
the chat and not the page. The starter app's `src/components/AppShell.tsx` is the
reference wiring.

An app with fields of its own on its chat passes them through the slots rather than
copying the components. The ask bar and the panel take any `ChatState`, which a `RunChat`
is; `subject` and `canStop` may be left out.

- `AskBar` takes `badge` (in place of the subject's; `null` for none), `invitation` (the idle
  line) and `placeholder` (after "Answering…" and "Connecting to the agent…", ahead of the rest:
  why questions wait, say).
- `AssistantPanel` takes `badge`, `empty`, `placeholder` and `inputNote` (beside Send).
- `ChatViewProvider value={{toolTick, Time}}` sets how every tool row names a call and how
  every message shows its time. `toolTicker({...SAP_TOOL_LABELS, verbs: {...SAP_TOOL_LABELS.verbs,
  ...yours}})` builds a `toolTick` for a use case's own tools. `Proposal` is the chat's card for
  a proposal the agent published; without it the chat renders the kit's `ProposalCard`.

## Approvals

- A run that pauses on the agent's approval interrupt (`sap_kit/agent/approvals.py`) ends in a
  `RUN_FINISHED` whose outcome is an interrupt; each `sap-kit-approval` interrupt's
  `metadata.reason` becomes a proposal segment of the turn's assistant message
  (`run/reducer.ts`), once per proposal id, and only when its shape checks: 1 to 6 options, each
  with a write and its digest or with neither.
- `approvals/ProposalCard` renders it. One option shows as its write; several are a choice, each
  with its write when it has one. Approve and Deny show on an open proposal when the web app
  passes `onApprove` and `onDeny`; `onApprove` receives `{option_id, digest}` to post to
  `POST /proposals/{id}/approve` (no digest for an option without a write). `approvals`,
  `required` and `chosen` come from `GET /proposals/{id}`: "Approvals k of N" shows when N > 1,
  and once someone has approved, the card holds their option. A `ticket_ref` links only when it
  is an http or https URL. Every value renders as text.
- `approvals/StopControl` is the emergency stop (`GET`, `POST`, `DELETE /stop`), sized for a
  sidebar footer. It takes `api`, a call shaped like the starter app's `useApi()`. Any
  app user may pull it, and a member of the admins group clear it, with a reason of 1 to
  500 characters.

## Shell

`shell/` is an app's frame. Each component takes the web app's data as props, and imports
nothing of a use case's. The frame sits under the web app's router, since `AuthProvider`
navigates back to the return path; `SidebarProvider` and `SidebarInset` come from the kit's
`ui/sidebar`:

```tsx
<AuthProvider settings={getConfig} brand={BRAND} onSessionEnd={clearMyCaches}>
  <SidebarProvider>
    <AppSidebar brand={BRAND} home="/" groups={[{ items: NAV }]}
      footer={<NavUser brand={BRAND} settings={getConfig} onSessionEnd={clearMyCaches} />} />
    <SidebarInset>
      <AppHeader crumbs={crumbs} onSearch={() => setSearchOpen(true)} />
      ...
    </SidebarInset>
    <CommandMenu open={searchOpen} onOpenChange={setSearchOpen} query={query}
      onQueryChange={setQuery} sections={sections} onAsk={ask} />
  </SidebarProvider>
</AuthProvider>
```

- **Sign-in** (`AuthProvider`, `AutoSignin`, `auth.ts`):
  - It reads the settings once, from the web app's `aws-exports.json` loader. Settings it cannot read, or settings without an authority, a client or a redirect URI, leave "Failed to load authentication configuration" and no provider.
  - A signed-out load goes straight to the hosted sign-in, and a deep link returns after it (same-origin paths only: `takeReturnPath` drops anything that resolves to another origin).
  - Both OIDC stores are in `sessionStorage`, under the sibling prefixes `oidc.user.` and `oidc.state.`.
  - Renewal is the refresh-token grant, so there is no iframe.
- **Session end.** When a signed-in session ends, and on Sign out before the redirect, the kit clears every chat transcript and then calls `onSessionEnd`. An app clears its own caches there. Sign out leaves for Cognito's logout even if `onSessionEnd` throws.
- **Sign out** (`NavUser`) asks first, then leaves for Cognito's logout with the client and its one logout URL (`client_id`, `logout_uri`).
- **The account menu** shows the person's groups and gates nothing: the API and the run channel decide access. `items` adds the web app's own entries after Appearance.
- **`AppSidebar`** takes `NavGroup[]`. An item has `to` (a page; `exact` for the page only) or `href` (opened in a new tab), and may have an icon, a `badge` with its spoken label, a tooltip and an `extra` after the label. A group with no items is left out.
- **`CommandMenu`** takes `CommandSection[]` and a query the web app holds, so it can look things up as the person types. `onAsk` adds "Ask the assistant about …". The template loads it lazily, and `check:bundle` names its chunk.
- **`Brand`** is `{name, subtitle, monogram, release?}`. `monogramOf(name)` makes a monogram from a name.

The shell needs `react-router`, `react-oidc-context`, `oidc-client-ts` and `cmdk`, all optional peers.
