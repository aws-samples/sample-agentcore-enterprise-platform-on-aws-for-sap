// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

// Refreshes an app's copy of the kit from its `file:` source. It avoids npm on purpose:
// `npm install` rewrites package-lock.json, and in the Docker build it records the
// container's path for the kit in the bind-mounted lock, which breaks `npm ci` on a checkout.
import { cpSync, readFileSync, rmSync } from "node:fs";
import { relative, resolve } from "node:path";

const NAME = "@sap-kit/app";
const spec = JSON.parse(readFileSync("package.json", "utf8")).dependencies?.[NAME];
if (!spec?.startsWith("file:")) {
  console.error(`kit: package.json needs "${NAME}" as a file: dependency, found ${spec}`);
  process.exit(1);
}
const dest = resolve("node_modules", NAME);
rmSync(dest, { recursive: true, force: true });
const source = resolve(spec.slice("file:".length));
cpSync(source, dest, {
  recursive: true,
  // Judged by the path inside the kit, so a kit that itself sits under a node_modules still copies.
  filter: (src) => !relative(source, src).split(/[\\/]/).includes("node_modules"),
});
