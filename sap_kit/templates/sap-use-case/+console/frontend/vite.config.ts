// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"
import path from "path"

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  build: {
    // sap_kit/console.py copies build/ into the console's bucket.
    outDir: "build",
    // Off: maps would be served publicly beside the bundle.
    sourcemap: false,
    // Never inline a font as a data: URI: the CSP's `font-src 'self'` refuses it.
    assetsInlineLimit: file => (/\.(woff2?|ttf|otf)$/.test(file) ? false : undefined),
  },
  server: { port: 3000 },
})
