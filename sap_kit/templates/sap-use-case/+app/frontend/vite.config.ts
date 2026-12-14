// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { defineConfig } from "vitest/config"
import react from "@vitejs/plugin-react"
import path from "path"

export default defineConfig({
  plugins: [react()],
  // Vite's dependency cache would hide an edit to a kit file after `npm run kit`. The kit is
  // excluded, so its CommonJS deps must be pre-bundled here.
  optimizeDeps: {
    exclude: ["@sap-kit/app"],
    include: [
      "use-sync-external-store/shim",
      "use-sync-external-store/shim/with-selector",
      "react-markdown",
      "remark-gfm",
    ],
  },
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  build: {
    // sap_kit/webapp.py copies build/ into the web app's bucket.
    outDir: "build",
    // Off: maps would be served publicly beside the bundle.
    sourcemap: false,
    // The libraries apart from the page's own code, so no chunk passes the 500 kB budget.
    rollupOptions: {
      output: {
        manualChunks(id: string) {
          if (/node_modules\/(react|react-dom|scheduler|react-router)\//.test(id)) return "react-vendor"
          if (id.includes("node_modules/@base-ui/")) return "ui-vendor"
          if (/node_modules\/(react-oidc-context|oidc-client-ts)\//.test(id)) return "auth-vendor"
        },
      },
    },
    // Never inline a font as a data: URI: the CSP's `font-src 'self'` refuses it.
    assetsInlineLimit: file => (/\.(woff2?|ttf|otf)$/.test(file) ? false : undefined),
  },
  server: { port: 3000 },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
    // The app kit's own tests run here too, in the web app's copy of it.
    include: ["src/**/*.test.{ts,tsx}", "node_modules/@sap-kit/app/**/*.test.{ts,tsx}"],
    // Vitest leaves node_modules out by default; the include above names the one folder in it.
    exclude: ["**/.git/**"],
  },
})
