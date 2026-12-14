# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""A run's AG-UI events, published to the AppSync Events channel the run names.

The channels, on a use case's own Events API (`sap_kit/webapp_runs.py`):

- `/runs/<session_id>`: a conversation with no subject, keyed by the UUID the browser
  minted;
- `/runs/<prefix>/<subject_id>`: a run about a subject, under the prefix the use case's
  `place` hook names.

A second copy of the stream the response body already carries, so a browser that did not
start the run, or that arrived late, can still watch it token by token. Every failure here
is swallowed: losing the copy must never cost the run.

Standard library and botocore only, so the agent's image (`agent/kit/`) and the web app's
functions (`sap_kit/runs/`) link this file rather than copy it. The transport is injected,
so the pump is testable without a network.
"""

import copy
import json
import os
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen

from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.session import get_session

# The one metric every swallowed failure here counts against, `Kind` saying which one.
# Every failure below is a lost copy of the run's stream, and a lost copy looks exactly
# like a quiet run from every other angle: the run still succeeds, the trace still lands,
# and the only trace is a `[CHANNEL]` log line nobody greps until someone complains. The
# alarm on lost copies reads this name, so it does not change.
PUBLISH_FAILURE_METRIC = "RunChannelPublishFailure"

# AppSync Events rejects a call carrying more than five events.
MAX_EVENTS_PER_CALL = 5

# Per-event ceiling, the event's own id included. A larger event is dropped silently
# by the service, so an oversized payload is trimmed here — where the trim can be
# logged — rather than vanishing.
MAX_EVENT_BYTES = 240 * 1024

# What `_fit` actually measures against, deliberately under the ceiling above. The id
# the service appends counts toward that ceiling, so an envelope sized to exactly 240 KB
# is over budget by the time the id lands — and an over-budget event is dropped by the
# service without a word. 1 KB covers the id and the keys wrapped around it.
_EVENT_BUDGET_BYTES = MAX_EVENT_BYTES - 1024

# Text deltas arrive per token. One call per token would spend the whole call budget
# animating text, so they are batched to this cadence. Every other event type goes out
# immediately: a tool call or a terminal event is what a reader is actually waiting for.
DELTA_FLUSH_SECONDS = 0.1

# Long enough for a signed POST plus the TLS handshake urllib pays on every publish — it
# opens a fresh connection each time — and short enough that a hung publish cannot
# outlive the segment it belongs to.
PUBLISH_TIMEOUT_SECONDS = 5

# Channel segments are alphanumeric-and-dash, up to 50 characters — AppSync's grammar,
# not ours. Every segment of a channel is checked against it; a segment that does not fit
# names no channel, so no publisher is built for it.
_CHANNEL_SEGMENT = re.compile(r"^[A-Za-z0-9-]{1,50}$")

_THROTTLED_EVENT_TYPES = frozenset({"TEXT_MESSAGE_CONTENT"})

# The event keys big enough to be worth cutting.
_TRUNCATABLE_KEYS = ("content", "delta", "message", "result")

# What is left of an over-budget string, before the marker.
_TRUNCATED_TO = 1024


def _fit(envelope: dict) -> dict | None:
    """`envelope` inside the per-event budget, or None when it cannot be made to fit."""
    if len(json.dumps(envelope).encode("utf-8")) <= _EVENT_BUDGET_BYTES:
        return envelope
    trimmed = copy.deepcopy(envelope)
    event = trimmed.get("event")
    if isinstance(event, dict):
        for key in _TRUNCATABLE_KEYS:
            value = event.get(key)
            if isinstance(value, str) and len(value) > _TRUNCATED_TO:
                event[key] = value[:_TRUNCATED_TO] + "…[truncated]"
    if len(json.dumps(trimmed).encode("utf-8")) <= _EVENT_BUDGET_BYTES:
        return trimmed
    return None


def build_publish_request(
    *,
    http_domain: str,
    channel: str,
    events: list[str],
    region: str,
    credentials,
) -> AWSRequest:
    """A SigV4-signed POST /event for `events` on `channel`.

    Separate from the send so the signing and the wire shape are testable without a
    network. AppSync Events has no boto3 client, hence the hand-rolled request.
    """
    request = AWSRequest(
        method="POST",
        url=f"https://{http_domain}/event",
        data=json.dumps({"channel": channel, "events": events}),
        headers={
            "Host": http_domain,
            "Content-Type": "application/json; charset=UTF-8",
            "Content-Encoding": "amz-1.0",
            "Accept": "application/json, text/javascript",
        },
    )
    SigV4Auth(credentials, "appsync", region).add_auth(request)
    return request


def sigv4_publisher(
    *, http_domain: str, region: str
) -> Callable[[str, list[str]], None]:
    """A publish callable that signs with this task's role and POSTs.

    Credentials are resolved per call rather than pinned at construction, so a
    container credential refresh is picked up mid-run.
    """
    session = get_session()

    def publish(channel: str, events: list[str]) -> None:
        credentials = session.get_credentials()
        if credentials is None:
            raise RuntimeError("no AWS credentials available")
        request = build_publish_request(
            http_domain=http_domain,
            channel=channel,
            events=events,
            region=region,
            credentials=credentials.get_frozen_credentials(),
        )
        # No caller can pick the scheme or the target: `https://` is a literal in
        # build_publish_request and the host is a CDK-supplied env var. The pragma has to
        # be a trailing comment on the flagged line — bandit matches it by line number, so
        # one sitting on the line above suppresses nothing, which was the original bug
        # here. Prose after the test id is fine; the sibling pragmas carry some.
        urlopen(  # nosec B310  # nosemgrep: dynamic-urllib-use-detected
            Request(
                request.url,
                # Already bytes: AWSRequest encodes the str it was given, and the signed
                # body must go out byte-for-byte or the signature stops matching.
                data=request.body,
                headers=dict(request.headers),
                method="POST",
            ),
            timeout=PUBLISH_TIMEOUT_SECONDS,
        ).close()

    return publish


class RunEventsPublisher:
    """One run's events, on the channel the run names.

    Never raises. Publishing runs on a single worker thread so the event loop never waits
    on the network, and so the batches leave in the order they were built. They do not
    necessarily arrive that way: each batch is its own request, and AppSync Events promises
    delivery but not ordering. Which is what the envelope's `seq` is for — a subscriber puts
    them back in order.
    """

    def __init__(
        self,
        *,
        channel: str,
        run_id: str,
        publish: Callable[[str, list[str]], None],
        clock: Callable[[], float] = time.monotonic,
        flush_interval: float = DELTA_FLUSH_SECONDS,
        seq_start: int = 1,
    ):
        self._channel = channel
        # The channel's key is on every envelope: one wildcard subscription serves every
        # channel, so a subscriber needs the event itself to say which one it belongs to.
        self._key = channel.rsplit("/", 1)[-1]
        self._run_id = run_id
        self._publish = publish
        self._clock = clock
        self._flush_interval = flush_interval
        self._pending: list[str] = []
        # The envelope's sequence number. One counter per publisher, and there is one
        # publisher per run, so the sequence is per run: the scope the browser dedups and
        # orders at. `seq_start` is for a second publisher on the same run, the invoker's
        # closing RUN_ERROR, which numbers after the agent's events. No lock: `publish()`
        # is called only from the agent's event loop thread.
        self._seq = seq_start - 1
        self._last_flush: float | None = None
        self._closed = False
        self._worker = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="run-events"
        )

    def publish(self, event: dict) -> None:
        """Queue one AG-UI event, flushing when the event or the clock says so."""
        if self._closed:
            return
        try:
            # Numbered before the fit and committed only after it. An event `_fit` rejects is
            # dropped here and never reaches a subscriber, so consuming a number for it would
            # leave the delivered sequence holed where nothing was actually lost — and a gap
            # check downstream could not tell that from a frame the transport ate.
            seq = self._seq + 1
            envelope = _fit(
                {
                    "key": self._key,
                    "runId": self._run_id,
                    "seq": seq,
                    "event": event,
                }
            )
            if envelope is None:
                event_type = event.get("type")
                print(f"[CHANNEL] event too large for {self._channel}: {event_type}")
                self._count_failure("TooLarge")
                return
            self._seq = seq
            self._pending.append(json.dumps(envelope))
            now = self._clock()
            window_open = (
                self._last_flush is None
                or now - self._last_flush >= self._flush_interval
            )
            batch_full = len(self._pending) >= MAX_EVENTS_PER_CALL
            throttled = event.get("type") in _THROTTLED_EVENT_TYPES
            if not throttled or window_open or batch_full:
                self._flush(now)
        # Distinct from the send's own failure below: this is an event that never got
        # onto the wire at all — an unserializable payload from the caller, say.
        except Exception as error:  # noqa: BLE001
            print(f"[CHANNEL] event not queued for {self._channel}: {error}")
            self._count_failure("NotQueued")

    def close(self, wait: bool = False) -> None:
        """Flush what is left, then stop accepting events.

        `wait` blocks until the last batch is sent: a Lambda function freezes its
        threads when the handler returns.
        """
        if self._closed:
            return
        try:
            self._flush(self._clock())
        except Exception as error:  # noqa: BLE001
            print(f"[CHANNEL] final flush failed for {self._channel}: {error}")
            self._count_failure("FinalFlush")
        self._closed = True
        # Queued sends still run — shutdown only declines new work — so the last
        # batch is not thrown away by returning immediately. Ordered after the flush
        # above for the same reason.
        self._worker.shutdown(wait=wait)

    def _flush(self, now: float) -> None:
        if not self._pending:
            return
        self._last_flush = now
        batch, self._pending = self._pending, []
        for start in range(0, len(batch), MAX_EVENTS_PER_CALL):
            self._worker.submit(self._send, batch[start : start + MAX_EVENTS_PER_CALL])

    def _send(self, events: list[str]) -> None:
        try:
            self._publish(self._channel, events)
        except Exception as error:  # noqa: BLE001
            print(f"[CHANNEL] publish failed for {self._channel}: {error}")
            self._count_failure("Publish")

    def _count_failure(self, kind: str) -> None:
        """Count one lost-events failure, on the worker rather than the caller's thread.

        The worker exists so the event loop never waits on the network, and PutMetricData
        is a network call like any other — `publish()` runs on that thread, and an
        oversized event can arrive per token. Nothing waits on the result.
        """
        try:
            self._worker.submit(emit_failure_metric, PUBLISH_FAILURE_METRIC, kind)
        except RuntimeError:
            # The worker is shut down, so this is a batch that failed after close() —
            # already off the event loop, and the end of a run is the last moment worth
            # dropping the count. emit_failure_metric swallows its own failures.
            emit_failure_metric(PUBLISH_FAILURE_METRIC, kind)


def emit_failure_metric(metric_name: str, kind: str) -> None:
    """Count one lost-events failure in `METRICS_NAMESPACE`, by `Kind`. Never raises.

    Emitted twice, with the `Kind` dimension and with none, because CloudWatch cannot
    aggregate across a dimension subset and an alarm wants the total. Without
    `METRICS_NAMESPACE` nothing is counted, and the `[CHANNEL]` line is the only trace.
    """
    namespace = os.environ.get("METRICS_NAMESPACE", "")
    if not namespace:
        return
    datum = {"MetricName": metric_name, "Value": 1, "Unit": "Count"}
    try:
        import boto3

        boto3.client("cloudwatch").put_metric_data(
            Namespace=namespace,
            MetricData=[
                {**datum, "Dimensions": [{"Name": "Kind", "Value": kind}]},
                {**datum, "Dimensions": []},
            ],
        )
    except Exception as error:  # noqa: BLE001 - a metric never fails the run
        print(f"[METRICS] Failed to emit {metric_name}: {error}")


def channel_for(key: str, prefix: str = "") -> str | None:
    """`/<namespace>/<key>`, or `/<namespace>/<prefix>/<key>` for a run about a subject.

    None, with a `[CHANNEL]` line, when a segment is not a legal channel segment.
    """
    namespace = os.environ.get("RUN_EVENTS_NAMESPACE", "runs")
    segments = [namespace, *([prefix] if prefix else []), key]
    for segment in segments:
        if not _CHANNEL_SEGMENT.fullmatch(segment):
            print(
                f"[CHANNEL] no channel for {key!r}: "
                f"{segment!r} is not a legal channel segment"
            )
            return None
    return "/" + "/".join(segments)


def publisher(
    channel: str, run_id: str, *, seq_start: int = 1
) -> RunEventsPublisher | None:
    """A publisher for this run's `channel`, or None when there is nothing to publish to.

    None is the normal state for a deployment without the Events API
    (`RUN_EVENTS_HTTP_DOMAIN` unset) and for a run that names no channel; neither logs.
    A channel outside `/<namespace>/<segment>[/<segment>]` is a misconfiguration that
    would publish nothing for every run, so that one logs.
    """
    http_domain = os.environ.get("RUN_EVENTS_HTTP_DOMAIN")
    if not http_domain or not channel:
        return None
    namespace = os.environ.get("RUN_EVENTS_NAMESPACE", "runs")
    segments = channel.split("/")[1:] if channel.startswith("/") else []
    if not (
        2 <= len(segments) <= 3
        and segments[0] == namespace
        and all(_CHANNEL_SEGMENT.fullmatch(s) for s in segments)
    ):
        print(
            f"[CHANNEL] no publisher for {channel!r}: "
            f"not /{namespace}/<key> or /{namespace}/<prefix>/<key>"
        )
        return None
    region = (
        os.environ.get("AWS_REGION")
        or os.environ.get("AWS_DEFAULT_REGION")
        or "us-east-1"
    )
    # Construction is inside the guard too: this runs on the request path, and anything
    # that escapes here costs the run the module exists not to cost.
    try:
        publish = sigv4_publisher(http_domain=http_domain, region=region)
        return RunEventsPublisher(
            channel=channel, run_id=run_id, publish=publish, seq_start=seq_start
        )
    except Exception as error:  # noqa: BLE001
        print(f"[CHANNEL] no publisher for {channel}: {error}")
        return None
