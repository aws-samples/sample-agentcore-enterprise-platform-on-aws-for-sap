// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

// Checks an app's build: no JavaScript chunk past Vite's 500 kB warning, and a chunk of its
// own for each module named on the command line, which the web app loads with React.lazy.
// Run from the web app's folder after `npm run build`.
import { readdirSync, statSync } from "node:fs"
import { join } from "node:path"

const LIMIT_BYTES = 500_000
const assets = join("build", "assets")
const chunks = readdirSync(assets).filter(name => name.endsWith(".js"))
const failures = []
for (const name of chunks) {
  const bytes = statSync(join(assets, name)).size
  console.log(`${name} ${(bytes / 1000).toFixed(2)} kB`)
  if (bytes > LIMIT_BYTES) failures.push(`${name} is ${(bytes / 1000).toFixed(2)} kB, over 500 kB`)
}
for (const lazy of process.argv.slice(2)) {
  if (!chunks.some(name => name.startsWith(`${lazy}-`)))
    failures.push(`no chunk of its own for ${lazy}`)
}
if (failures.length) {
  console.error(`bundle: ${failures.join("; ")}`)
  process.exit(1)
}
