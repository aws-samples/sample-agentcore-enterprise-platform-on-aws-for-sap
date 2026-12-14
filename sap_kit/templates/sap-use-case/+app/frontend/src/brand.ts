// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import { monogramOf, type Brand } from "@sap-kit/app/shell/brand"

/** The app's name, as the sidebar, the sign-in screen and About show it. Rename it here. */
export const BRAND: Brand = {
  name: "{{name}}",
  subtitle: "SAP use case",
  monogram: monogramOf("{{name}}"),
}
