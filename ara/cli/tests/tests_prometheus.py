# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Unit tests for the ara prometheus exporter.

The counter and histogram tests do not touch a database or the network: they
drive AraCollector with a small fake client that returns a canned playbook
listing, so they run wherever prometheus_client is installed without any ara
server setup. Their focus is the ara_recorded_playbooks_by_* counters and their
zero-seeding, which is what keeps the by-controller/user/version breakdown
panels consistent with each other (see contrib/prometheus/README.rst).

The exporter count test drives AraCollector against the shared synthetic
recording (ara.api.tests.base) over the Django test client, so the exported
counts per status are pinned end to end: real API filters, real serializers and
the exporter's status derivation, all against one recording whose exact object
counts the fixture module already declares.
"""

import json
import logging
import unittest

from django.test import Client

from ara.api.tests import base
from ara.cli.prometheus import HAS_PROMETHEUS_CLIENT, PLAYBOOK_STATUSES, TERMINAL_PLAYBOOK_STATUSES

if HAS_PROMETHEUS_CLIENT:
    from ara.cli.prometheus import AraCollector


class FakeClient(object):
    """A stand-in for the ara http/offline client.

    Only implements the get() calls _collect_playbook_breakdowns and
    _collect_task_durations make. The playbook listing it returns can be swapped
    between refreshes to simulate playbooks starting and later finalizing.
    """

    def __init__(self, playbooks, tasks=None):
        self.playbooks = playbooks
        self.tasks = tasks or []

    def get(self, path, **params):
        if path == "/api/v1/playbooks":
            return {"results": list(self.playbooks)}
        if path == "/api/v1/tasks":
            return {"results": list(self.tasks)}
        raise AssertionError("unexpected client call: %s %r" % (path, params))


def _playbook(pk, status, controller="aio1", user="root", ansible="2.19.6", python="3.12.3"):
    return {
        "id": pk,
        "status": status,
        "controller": controller,
        "ansible_version": ansible,
        "python_version": python,
        "user": user,
        "duration": "0:00:10.000000",
    }


def _counter_totals_by_dim(families):
    """Collect emitted ara_recorded_playbooks_by_* samples into {dim: {(value, status): value}}."""
    dim_for_suffix = {
        "ara_recorded_playbooks_by_controller_total": "controller",
        "ara_recorded_playbooks_by_ansible_version_total": "ansible_version",
        "ara_recorded_playbooks_by_python_version_total": "python_version",
        "ara_recorded_playbooks_by_user_total": "user",
    }
    out = {dim: {} for dim in dim_for_suffix.values()}
    for family in families:
        for sample in family.samples:
            dim = dim_for_suffix.get(sample.name)
            if dim is None:
                continue
            label = sample.labels.get(dim)
            out[dim][(label, sample.labels["status"])] = sample.value
    return out


@unittest.skipUnless(HAS_PROMETHEUS_CLIENT, "prometheus_client is not installed")
class RecordedCounterTestCase(unittest.TestCase):
    def _collector(self, client):
        return AraCollector(client=client, log=logging.getLogger("test"), playbook_limit=1000, host_limit=0)

    def test_dimensions_agree_after_finalizing(self):
        # Two controllers, several python versions, one user, one ansible version,
        # a mix of completed and failed. Every terminal playbook increments all
        # four dimensions once, so their totals must match.
        playbooks = [
            _playbook(1, "completed", controller="aio1", python="3.12.3"),
            _playbook(2, "failed", controller="aio1", python="3.14.4"),
            _playbook(3, "completed", controller="localhost", python="3.12.13"),
            _playbook(4, "completed", controller="aio1", python="3.13.5"),
            _playbook(5, "failed", controller="localhost", python="3.12.3"),
        ]
        collector = self._collector(FakeClient(playbooks))
        families = list(collector._collect_playbook_breakdowns())
        totals = _counter_totals_by_dim(families)

        sums = {dim: sum(cells.values()) for dim, cells in totals.items()}
        self.assertEqual(set(sums.values()), {len(playbooks)}, "counter totals differ across dimensions: %r" % sums)

    def test_running_playbook_is_not_counted_yet(self):
        # A running playbook must not contribute to any counter until it finalizes.
        playbooks = [_playbook(1, "completed"), _playbook(2, "running")]
        collector = self._collector(FakeClient(playbooks))
        totals = _counter_totals_by_dim(list(collector._collect_playbook_breakdowns()))
        self.assertEqual(sum(totals["user"].values()), 1)

    def test_new_value_is_zero_seeded_before_it_finalizes(self):
        # A value seen for the first time while its playbook is still running must
        # already have a zero-valued counter cell, so that when the playbook later
        # finalizes, increase() can observe the 0 -> 1 step. Without this, the
        # first playbook of a value born inside a Grafana range is lost.
        client = FakeClient([_playbook(1, "running", python="3.14.4")])
        collector = self._collector(client)
        totals = _counter_totals_by_dim(list(collector._collect_playbook_breakdowns()))

        for status in TERMINAL_PLAYBOOK_STATUSES:
            self.assertEqual(totals["python_version"].get(("3.14.4", status)), 0)

        # Finalize it: the same value now reads 1 under its terminal status and the
        # cell existed at 0 beforehand, which is the precondition increase() needs.
        client.playbooks = [_playbook(1, "completed", python="3.14.4")]
        totals = _counter_totals_by_dim(list(collector._collect_playbook_breakdowns()))
        self.assertEqual(totals["python_version"].get(("3.14.4", "completed")), 1)

    def test_counted_once_across_refreshes(self):
        # A playbook that stays in the window across refreshes is counted once.
        client = FakeClient([_playbook(1, "completed")])
        collector = self._collector(client)
        for _ in range(3):
            totals = _counter_totals_by_dim(list(collector._collect_playbook_breakdowns()))
        self.assertEqual(sum(totals["controller"].values()), 1)


def _task(pk, duration):
    return {"id": pk, "status": "completed", "duration": duration}


@unittest.skipUnless(HAS_PROMETHEUS_CLIENT, "prometheus_client is not installed")
class TaskDurationTestCase(unittest.TestCase):
    """The recent-window task duration histogram (ara_task_duration_seconds)."""

    def _families(self, tasks, task_limit=1000):
        collector = AraCollector(
            client=FakeClient([], tasks=tasks),
            log=logging.getLogger("test"),
            playbook_limit=1000,
            task_limit=task_limit,
            host_limit=0,
        )
        return {family.name: family for family in collector._collect_task_durations()}

    def test_histogram_buckets_and_max(self):
        # 0.2s and 0.4s land at le=0.5; 3s lands at le=5; 45s lands at le=60. The
        # buckets are cumulative, +Inf carries the total and gsum is the plain sum.
        tasks = [
            _task(1, "0:00:00.200000"),
            _task(2, "0:00:00.400000"),
            _task(3, "0:00:03"),
            _task(4, "0:00:45"),
        ]
        families = self._families(tasks)

        buckets = {
            sample.labels["le"]: sample.value
            for sample in families["ara_task_duration_seconds"].samples
            if sample.name.endswith("_bucket")
        }
        self.assertEqual(buckets["0.5"], 2)
        self.assertEqual(buckets["2.5"], 2)
        self.assertEqual(buckets["5"], 3)
        self.assertEqual(buckets["30"], 3)
        self.assertEqual(buckets["60"], 4)
        self.assertEqual(buckets["+Inf"], 4)

        gsum = [s.value for s in families["ara_task_duration_seconds"].samples if s.name.endswith("_gsum")]
        self.assertAlmostEqual(gsum[0], 0.2 + 0.4 + 3 + 45)

        self.assertEqual(families["ara_task_duration_seconds_max"].samples[0].value, 45)
        self.assertEqual(families["ara_tasks_window"].samples[0].value, 4)

    def test_tasks_without_a_duration_are_skipped(self):
        # A task that is still running (or predates duration tracking) has no
        # duration; it must count toward the window but not the distribution.
        tasks = [_task(1, "0:00:10"), _task(2, None)]
        families = self._families(tasks)

        self.assertEqual(families["ara_tasks_window"].samples[0].value, 2)
        buckets = {
            sample.labels["le"]: sample.value
            for sample in families["ara_task_duration_seconds"].samples
            if sample.name.endswith("_bucket")
        }
        self.assertEqual(buckets["+Inf"], 1)
        self.assertEqual(families["ara_task_duration_seconds_max"].samples[0].value, 10)

    def test_task_limit_zero_disables_the_collector(self):
        # --task-limit 0 must not query ara at all and must emit nothing.
        self.assertEqual(self._families([_task(1, "0:00:10")], task_limit=0), {})


class ApiTestClient(object):
    """
    A stand-in for the ara http/offline client backed by the Django test client.

    AraCollector calls client.get(path, **params) and reads "count" and
    "results" from the parsed response; this adapter forwards those as query
    parameters and returns the parsed JSON, so the exporter runs its real
    queries, against the real API views and filters, inside the test
    transaction.
    """

    def __init__(self):
        self._client = Client()

    def get(self, path, **params):
        response = self._client.get(path, params)
        if response.status_code != 200:
            raise RuntimeError("%s(%r) -> HTTP %s" % (path, params, response.status_code))
        return json.loads(response.content)


def _labeled_samples(family):
    return {sample.labels["status"]: sample.value for sample in family.samples}


@unittest.skipUnless(HAS_PROMETHEUS_CLIENT, "prometheus_client is not installed")
class ExporterCountTestCase(base.RecordedPlaybookTestCase):
    """
    Pin the exporter's exported numbers per status against the shared recording.

    The collector is driven with refresh_interval=0 so collect() builds fresh
    from the recording on each call. Expectations are the counts the fixture
    module declares (ara.api.tests.base) or the recording's own fields, so a
    fixture change moves them in lockstep, while a schema or derivation change
    that quietly moves a row between statuses turns this red.
    """

    def setUp(self):
        super().setUp()
        self.collector = AraCollector(
            client=ApiTestClient(),
            log=logging.getLogger("test"),
            refresh_interval=0,
        )
        families = {family.name: family for family in self.collector.collect()}
        # A refresh that raised swallows the error into ara_up=0 and simply
        # omits families; fail on that here instead of on a confusing KeyError.
        self.assertEqual(families["ara_up"].samples[0].value, 1.0)
        self.families = families

    def test_api_reports_the_fixture_counts(self):
        # Cross-check the fixture module against the API itself, using filter
        # combinations mirroring _collect_results: if this fails, the fixture
        # and the API disagree. Exporter drift is the partition test's job.
        client = ApiTestClient()
        queries = {
            "ok": {"status": "ok", "changed": "false"},
            "changed": {"status": "ok", "changed": "true"},
            "failed": {"status": "failed", "ignore_errors": "false"},
            "ignored": {"status": "failed", "ignore_errors": "true"},
            "skipped": {"status": "skipped"},
            "unreachable": {"status": "unreachable"},
            "unknown": {"status": "unknown"},
        }
        for status, filters in queries.items():
            self.assertEqual(
                client.get("/api/v1/results", limit=1, **filters)["count"], base.EXPECTED_RESULT_COUNTS[status]
            )

    def test_result_counts_per_derived_status(self):
        # ara derives the status it displays (ok+changed -> changed,
        # failed+ignore_errors -> ignored); the exporter partitions the whole
        # database by those seven derived statuses and they must form a clean
        # partition of the recording.
        counts = _labeled_samples(self.families["ara_results"])
        self.assertEqual(counts, {status: float(n) for status, n in base.EXPECTED_RESULT_COUNTS.items()})
        self.assertEqual(sum(counts.values()), float(base.EXPECTED_ITEM_COUNTS["results"]))

    def test_playbook_and_task_counts_per_status(self):
        # One playbook in the recording, under the status it ended with (the
        # interrupted run); every other status is exported at zero so the
        # series stay stable. Pin against the recording, not literals.
        playbooks = _labeled_samples(self.families["ara_playbooks"])
        self.assertEqual(playbooks, {status: float(status == self.playbook.status) for status in PLAYBOOK_STATUSES})

        # Task counts are keyed by the playbook-ish statuses ara exposes and
        # come straight from the fixture's declared task status counts.
        tasks = _labeled_samples(self.families["ara_tasks"])
        expected_tasks = {status: 0.0 for status in PLAYBOOK_STATUSES}
        for status, n in base.EXPECTED_TASK_STATUS_COUNTS.items():
            expected_tasks[status] = float(n)
        self.assertEqual(tasks, expected_tasks)
        self.assertEqual(sum(tasks.values()), float(base.EXPECTED_ITEM_COUNTS["tasks"]))

    def test_host_rollup_and_hostname_breakdown(self):
        self.assertEqual(self.families["ara_hosts"].samples[0].value, float(base.EXPECTED_ITEM_COUNTS["hosts"]))

        # The breakdown carries one sample per (hostname, status) pair, summing
        # the counters ara stores on each host row. Pin the full labelled
        # vector, not just the per-status sums: totals-preserving
        # misattribution of counts between hostnames must not pass.
        expected = {
            "%s/%s" % (name, status): float(value)
            for name, stats in base.EXPECTED_HOST_STATS.items()
            for status, value in stats.items()
        }
        actual = {
            "%s/%s" % (sample.labels["hostname"], sample.labels["status"]): sample.value
            for sample in self.families["ara_hosts_by_hostname"].samples
        }
        self.assertEqual(actual, expected)

    def test_counters_tally_the_playbook_once(self):
        # The monotonic counters fold the one terminal playbook in exactly once,
        # under its final status, across every breakdown dimension. prometheus_
        # client appends _total to the samples of a CounterMetricFamily, not to
        # the family name itself.
        for dimension in ("controller", "ansible_version", "python_version", "user"):
            counter = self.families["ara_recorded_playbooks_by_%s" % dimension]
            self.assertTrue(all(sample.name.endswith("_total") for sample in counter.samples))
            self.assertEqual(sum(sample.value for sample in counter.samples), 1.0)
            failed = [sample for sample in counter.samples if sample.labels["status"] == "failed"]
            self.assertEqual([sample.value for sample in failed], [1.0])

    def test_window_and_freshness_gauges(self):
        self.assertEqual(self.families["ara_playbooks_window"].samples[0].value, 1.0)
        self.assertEqual(self.families["ara_tasks_window"].samples[0].value, float(base.EXPECTED_ITEM_COUNTS["tasks"]))
        self.assertEqual(self.families["ara_hosts_window"].samples[0].value, float(base.EXPECTED_ITEM_COUNTS["hosts"]))

        # The recording holds a single playbook and it is not running, so the
        # gauge reports its start (ordering across playbooks is untested here)
        # and the stuck-playbook metric must not be emitted at all.
        started = [s.value for s in self.families["ara_last_playbook_started_timestamp_seconds"].samples]
        self.assertEqual(len(started), 1)
        self.assertAlmostEqual(started[0], self.playbook.started.timestamp(), places=6)
        self.assertNotIn("ara_running_playbook_oldest_started_timestamp_seconds", self.families)

    def test_collector_reports_itself_up(self):
        # A refresh against a reachable ara flips ara_up and records no errors;
        # this is the signal alerts page on, so it must survive the fixture run.
        up = {
            family.name: family.samples[0].value
            for family in self.collector.collect()
            if family.name in ("ara_up", "ara_scrape_errors")
        }
        self.assertEqual(up["ara_up"], 1.0)
        self.assertEqual(up["ara_scrape_errors"], 0.0)


if __name__ == "__main__":
    unittest.main()
