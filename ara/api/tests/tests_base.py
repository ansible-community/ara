# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Tests for the shared rich recording in ``ara.api.tests.base``.

These do not test api, cli or ui behaviour: they test the fixture the suites that do are built
on. A fixture that quietly stops meaning what its docstring says is worse than no fixture, so
everything ``base`` promises about the recording is asserted here, including the two tables
(``EXPECTED_RESULT_COUNTS`` and friends) that consumers are allowed to hardcode against.
"""

import json
import zlib
from collections import Counter

from ara.api import models, serializers
from ara.api.tests import base


class RecordingShapeTest(base.RecordedPlaybookTestCase):
    """The recording has the shape its expected tables promise."""

    def test_expected_shape_matches_the_spec(self):
        # The tables consumers assert against are hand written on purpose; this is what keeps
        # them honest against the spec they describe.
        self.assertEqual(len(base.PLAYS), base.EXPECTED_ITEM_COUNTS["plays"])
        self.assertEqual(len(list(base.all_tasks())), base.EXPECTED_ITEM_COUNTS["tasks"])
        self.assertEqual(len(base.HOST_NAMES), base.EXPECTED_ITEM_COUNTS["hosts"])
        self.assertEqual(len(base.FILES), base.EXPECTED_ITEM_COUNTS["files"])
        self.assertEqual(len(base.RECORDS), base.EXPECTED_ITEM_COUNTS["records"])
        self.assertEqual(len(base.LABELS), base.EXPECTED_ITEM_COUNTS["labels"])
        self.assertEqual(len(list(base.all_outcomes())), base.EXPECTED_ITEM_COUNTS["results"])

        # Rows are indexed by name, so a duplicate name would quietly collapse at build time;
        # catch it here rather than through a confusing DB count elsewhere.
        self.assertEqual(len(self.recording.plays), base.EXPECTED_ITEM_COUNTS["plays"])
        self.assertEqual(len(self.recording.tasks), base.EXPECTED_ITEM_COUNTS["tasks"])

        self.assertEqual(base.expected_result_counts(), base.EXPECTED_RESULT_COUNTS)
        self.assertEqual(
            Counter(
                base.task_status([outcome for _, outcome in task["results"]], running=task.get("status") == "running")
                for play in base.PLAYS
                for task in play["tasks"]
            ),
            Counter(base.EXPECTED_TASK_STATUS_COUNTS),
        )
        self.assertEqual(
            Counter(play["status"] for play in base.PLAYS),
            Counter(base.EXPECTED_PLAY_STATUS_COUNTS),
        )
        stored = {}
        for host in base.HOST_NAMES:
            stats = dict(base.expected_host_stats(list(base.outcomes_for(host))))
            # ignored is what ansible counted but ara never stores.
            stats.pop("ignored")
            stored[host] = stats
        self.assertEqual(stored, base.EXPECTED_HOST_STATS)

    def test_status_counts_are_pairwise_distinct(self):
        # Every derived status has to have a distinct number of results, otherwise a consumer
        # that confuses two statuses can still pass a count assertion.
        counts = list(base.EXPECTED_RESULT_COUNTS.values())
        self.assertEqual(len(set(counts)), len(counts))
        self.assertEqual(sorted(base.EXPECTED_RESULT_COUNTS), sorted(base.DERIVED_STATUSES))

    def test_database_has_the_expected_number_of_items(self):
        playbook = self.playbook
        self.assertEqual(models.Playbook.objects.count(), 1)
        self.assertEqual(models.Play.objects.filter(playbook=playbook).count(), base.EXPECTED_ITEM_COUNTS["plays"])
        self.assertEqual(models.Task.objects.filter(playbook=playbook).count(), base.EXPECTED_ITEM_COUNTS["tasks"])
        self.assertEqual(models.Host.objects.filter(playbook=playbook).count(), base.EXPECTED_ITEM_COUNTS["hosts"])
        self.assertEqual(models.Result.objects.filter(playbook=playbook).count(), base.EXPECTED_ITEM_COUNTS["results"])
        self.assertEqual(models.File.objects.filter(playbook=playbook).count(), base.EXPECTED_ITEM_COUNTS["files"])
        self.assertEqual(models.FileContent.objects.count(), base.EXPECTED_ITEM_COUNTS["file_contents"])
        self.assertEqual(models.Record.objects.filter(playbook=playbook).count(), base.EXPECTED_ITEM_COUNTS["records"])
        self.assertEqual(playbook.labels.count(), base.EXPECTED_ITEM_COUNTS["labels"])

    def test_every_status_is_represented_in_the_database(self):
        counts = Counter(base.result_status(result) for result in self.recording.results)
        self.assertEqual(dict(counts), base.EXPECTED_RESULT_COUNTS)


class RecordingCoherenceTest(base.RecordedPlaybookTestCase):
    """The rows of the recording agree with each other and with what ara computes."""

    def test_derived_status_matches_the_api(self):
        # base.derived_status is a mirror of the api's read time derivation: a change to the
        # serializer has to be a change to the fixture, and this catches the drift.
        serializer = serializers.ResultStatusSerializer
        for outcome in base.ALL_OUTCOMES:
            result = models.Result(status=outcome.status, changed=outcome.changed, ignore_errors=outcome.ignore_errors)
            self.assertEqual(serializer.get_status(result), base.derived_status(outcome))

    def test_task_status_is_derived_from_its_results(self):
        for play, spec in base.all_tasks():
            task = self.recording.task(spec["name"])
            expected = base.task_status(
                [outcome for _, outcome in spec["results"]], running=spec.get("status") == "running"
            )
            self.assertEqual(task.status, expected)

        statuses = Counter(task.status for task in models.Task.objects.filter(playbook=self.playbook))
        self.assertEqual(dict(statuses), base.EXPECTED_TASK_STATUS_COUNTS)

    def test_play_status_matches_the_spec(self):
        statuses = Counter(play.status for play in models.Play.objects.filter(playbook=self.playbook))
        self.assertEqual(dict(statuses), base.EXPECTED_PLAY_STATUS_COUNTS)

    def test_host_counters_follow_ansible(self):
        for name in base.HOST_NAMES:
            host = self.recording.host(name)
            stats = base.expected_host_stats(list(base.outcomes_for(name)))
            self.assertEqual(
                (host.changed, host.failed, host.ok, host.skipped, host.unreachable),
                (stats["changed"], stats["failed"], stats["ok"], stats["skipped"], stats["unreachable"]),
            )
            expected = base.EXPECTED_HOST_STATS[name]
            self.assertEqual(
                (host.changed, host.failed, host.ok, host.skipped, host.unreachable),
                (expected["changed"], expected["failed"], expected["ok"], expected["skipped"], expected["unreachable"]),
            )

    def test_ignored_failures_keep_hosts_and_tasks_out_of_trouble(self):
        # The whole point of the two ignore_errors tasks: their failures count as ok on the host
        # and never fail their task.
        ignored = self.recording.results_for(status="ignored")
        self.assertEqual(len(ignored), base.EXPECTED_RESULT_COUNTS["ignored"])
        for result in ignored:
            self.assertTrue(result.ignore_errors)
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.task.status, "completed")

        host = self.recording.host("db01")
        self.assertEqual(host.failed, 3)
        self.assertEqual(host.ok, 2)

    def test_one_result_per_task_and_host(self):
        pairs = [(result.task_id, result.host_id) for result in self.recording.results]
        self.assertEqual(len(set(pairs)), len(pairs))
        for result in self.recording.results:
            self.assertEqual(result.play_id, result.task.play_id)
            self.assertEqual(result.playbook_id, result.task.playbook_id)
            self.assertEqual(result.playbook_id, self.playbook.id)

    def test_timestamps_agree_with_status(self):
        play = self.recording.play("Decommission legacy hosts")
        self.assertIsNone(play.ended)
        self.assertIsNone(play.duration)
        self.assertEqual(play.status, "running")

        task = self.recording.task("Drain the node")
        self.assertIsNone(task.ended)
        self.assertIsNone(task.duration)

        # The run never reported an outcome for that one result: it has no end and its status
        # is the model default, standing in for the outcome that never arrived.
        result = self.recording.result("Drain the node", "db01")
        self.assertIsNone(result.ended)
        self.assertEqual(result.status, "unknown")

        for result in self.recording.results:
            if result is self.recording.result("Drain the node", "db01"):
                continue
            self.assertIsNotNone(result.ended)
            self.assertGreater(result.duration.total_seconds(), 0)

        self.playbook.refresh_from_db()
        self.assertIsNotNone(self.playbook.ended)
        self.assertGreater(self.playbook.duration.total_seconds(), 0)

    def test_timestamps_nest_within_the_run(self):
        # Consumers sort and filter on started/ended; the windows have to nest: results inside
        # their task, tasks inside their play, plays one after the other, all inside the
        # playbook. Unfinished rows simply carry no ended to nest by.
        self.assertLess(self.playbook.started, self.playbook.ended)
        previous_play = None
        for play_spec in base.PLAYS:
            play = self.recording.play(play_spec["name"])
            self.assertGreater(play.started, self.playbook.started)
            self.assertLess(play.started, self.playbook.ended)
            if previous_play is not None and previous_play.ended is not None:
                self.assertGreater(play.started, previous_play.ended)
            for task_spec in play_spec["tasks"]:
                task = self.recording.task(task_spec["name"])
                self.assertGreater(task.started, play.started)
                if play.ended is not None:
                    self.assertIsNotNone(task.ended)
                    self.assertLessEqual(task.ended, play.ended)
                for result in self.recording.results_for(task=task_spec["name"]):
                    self.assertGreaterEqual(result.started, task.started)
                    if task.ended is not None:
                        self.assertLessEqual(result.ended, task.ended)
            previous_play = play
        for result in self.recording.results:
            self.assertGreaterEqual(result.started, self.playbook.started)
            self.assertLessEqual(result.started, self.playbook.ended)

    def test_task_linenos_point_at_their_anchor(self):
        for play, spec in base.all_tasks():
            task = self.recording.task(spec["name"])
            contents = base.file_contents(spec["path"])
            line = contents.splitlines()[task.lineno - 1]
            self.assertIn(spec["at"], line)
            self.assertEqual(task.file.path, spec["path"])

    def test_delegation_does_not_move_results_or_counters(self):
        results = self.recording.results_for(task="Register the node in dns")
        self.assertEqual(len(results), 3)
        for result in results:
            self.assertNotEqual(result.host.name, "localhost")
            self.assertEqual([host.name for host in result.delegated_to.all()], ["localhost"])
        # The delegate has no results and no counters of its own.
        self.assertEqual(self.recording.results_for(host="localhost"), [])
        localhost = self.recording.host("localhost")
        self.assertEqual(
            (localhost.changed, localhost.failed, localhost.ok, localhost.skipped, localhost.unreachable),
            (0, 0, 0, 0, 0),
        )

    def test_loop_results_are_nested_in_the_content(self):
        results = self.recording.results_for(task="Install nginx")
        self.assertEqual(len(results), 3)
        for result in results:
            content = json.loads(zlib.decompress(result.content))
            self.assertEqual([item["item"] for item in content["results"]], ["nginx", "nginx-mod-http-brotli"])
            self.assertTrue(content["changed"])

    def test_unreachable_hosts_have_no_facts_and_no_ok(self):
        for name in ("legacy01", "legacy02"):
            host = self.recording.host(name)
            self.assertEqual(json.loads(zlib.decompress(host.facts)), {})
            self.assertEqual(host.ok, 0)
            self.assertEqual(host.unreachable, 1)
            self.assertEqual(len(self.recording.results_for(host=name, status="unreachable")), 1)

    def test_ignored_facts_and_arguments_are_withheld(self):
        arguments = json.loads(zlib.decompress(self.playbook.arguments))
        self.assertEqual(arguments["extra_vars"], base.IGNORED_ARGUMENT)

        facts = json.loads(zlib.decompress(self.recording.host("web01").facts))
        self.assertEqual(facts["ansible_env"], base.IGNORED_FACTS_HINT)

    def test_ignored_file_keeps_its_content_but_no_tasks(self):
        content = zlib.decompress(self.recording.file(base.IGNORED_FILE).content.contents).decode("utf8")
        self.assertEqual(content, base.IGNORED_FILE_CONTENT)
        self.assertEqual(models.Task.objects.filter(playbook=self.playbook, file__path=base.IGNORED_FILE).count(), 0)

    def test_records_and_labels_round_trip(self):
        for spec in base.RECORDS:
            record = self.recording.records[spec["key"]]
            self.assertEqual(record.type, spec["type"])
            self.assertEqual(json.loads(zlib.decompress(record.value)), spec["value"])

        self.assertEqual(sorted(self.playbook.labels.values_list("name", flat=True)), sorted(base.LABELS))
