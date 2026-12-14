// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

/**
 * The rows `WriteDiff` renders. Building them from a run's reads is the use case's job
 * (the web app's own write-diff builder); the kit only renders them.
 */

export type RowState =
  /** Baseline read holds a different value. */
  | "changed"
  /** Baseline read holds the same value — the write was a no-op for this field. */
  | "unchanged"
  /** No before value on record: no matching read, or a create. */
  | "no-baseline"
  /** A stated current value that a read in this run agrees with. */
  | "verified"
  /** A stated current value that a read in this run contradicts. */
  | "mismatch"
  /** A stated current value with no read to check it against. */
  | "unverified"

export interface DiffRow {
  name: string
  before?: string
  after: string
  state: RowState
  /**
   * What a read in this run actually holds. Only set on `mismatch`, where knowing
   * the claim is wrong is not enough to act on — the reviewer needs the real value.
   */
  observed?: string
}

/** One named value, the shape of an app's own evidence field. */
export interface WriteField {
  name: string
  value?: string
}

export interface FunctionImportCard {
  fn: string
  target?: string
  params: WriteField[]
}
