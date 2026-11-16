# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Route tests for the reporting ui.

Every page of the ui is a template rendered by a view that hands it the same serializer data the
rest api serves, so the ways a page breaks are the ways any api consumer breaks: a reverse url
that moved, a serializer that stopped providing a field a template reads, a template that cannot
render a value a recording actually holds. Every route of ara/ui/urls.py is rendered from the
single rich recording of ara.api.tests.base: one test each, more where a page behaves differently
depending on what it was asked for, and one test that walks every page the recording has.

Assertions are on what a page is there to show: the identifiers of the objects it lists (playbook,
host, task, file and record names), the status each result derived to, and the content ansible
reported for a task. Not on styling, layout or word order, so redesigning a page does not have to
touch these tests. Two kinds of assertion do reach for the markup, on purpose: a page whose job is
to link somewhere is pinned by the target it links to, and a page with nothing to display has
nothing left to pin but the sentence of its empty state.
"""

import os
import tempfile

from django.test import TestCase, override_settings
from django.urls import reverse

from ara.api import serializers
from ara.api.tests import base
from ara.api.tests.base import RecordedPlaybookTestCase


class UIRouteTestCase(RecordedPlaybookTestCase):
    """
    Every route of ara/ui/urls.py rendered from the rich recording.
    """

    def get_page(self, url):
        """
        GET ``url`` and return the page it rendered, asserting the view answered 200.
        """
        response = self.client.get(url)
        self.assertEqual(200, response.status_code, "GET %s answered %s" % (url, response.status_code))
        page = response.content.decode("utf-8")
        # A page displays what a recording holds and nothing else: python's None reaching the
        # browser means a filter was handed a value the recording does not have for this object.
        # A value written between tags on a line of its own arrives wrapped in the indentation
        # of the template, and that space belongs to the layout rather than to the value.
        self.assertNotRegex(page, r">\s*None\s*<", "GET %s displayed a value the recording does not hold" % url)
        return page

    def assertStatusesRendered(self, page, results):
        """
        Assert every status ``results`` derived is displayed for them.

        The status of a result is derived at read time and every page that lists results badges
        it, so it is the field most worth pinning: a report that quietly stops showing that a
        host was unreachable hides the one thing a user opens ara for. A badge is a link whose
        whole text is the status, in capitals, which is what makes it findable here.
        """
        for status in sorted({base.result_status(result) for result in results}):
            self.assertIn(">%s</a>" % status.upper(), page)

    def test_index_lists_the_recorded_playbook(self):
        page = self.get_page(reverse("ui:index"))
        self.assertIn(base.PLAYBOOK_NAME, page)
        self.assertIn(base.PLAYBOOK_PATH, page)
        self.assertIn(base.ANSIBLE_VERSION, page)
        self.assertIn(base.PLAYBOOK_CONTROLLER, page)
        self.assertIn(base.PLAYBOOK_USER, page)
        # The row links to the report of the very playbook that was recorded
        self.assertIn(reverse("ui:playbook", args=[self.playbook.pk]), page)

    def test_hosts_index_lists_the_latest_result_of_every_host(self):
        page = self.get_page(reverse("ui:host_index"))
        for name in base.HOST_NAMES:
            self.assertIn(name, page)
        self.assertIn(base.PLAYBOOK_NAME, page)
        # One row per host, each linking to that host's report
        for name, host in self.recording.hosts.items():
            self.assertIn(reverse("ui:host", args=[host.pk]), page)

    def test_hosts_index_can_list_every_host_of_the_playbook(self):
        # ?latest=false swaps the view to the Host rows, which carry facts the latest rows do not
        page = self.get_page("%s?latest=false" % reverse("ui:host_index"))
        for name in base.HOST_NAMES:
            self.assertIn(name, page)
        facts = base.HOST_FACTS["web01"]
        self.assertIn(facts["ansible_distribution"], page)
        self.assertIn(facts["ansible_kernel"], page)

    def test_tasks_index_lists_every_recorded_task(self):
        page = self.get_page(reverse("ui:task_index"))
        for name in sorted(self.recording.tasks):
            self.assertIn(name, page)
        self.assertIn(base.PLAYBOOK_NAME, page)
        # The table links every task back to the report it belongs to
        self.assertIn(reverse("ui:playbook", args=[self.playbook.pk]), page)

    def test_distributed_index_lists_the_databases_under_the_root(self):
        # The view has no database of its own to read: it walks DISTRIBUTED_SQLITE_ROOT looking
        # for the sqlite files a distributed deployment wrote and links each one.
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        database = os.path.join(root.name, "ara-report", "ansible.sqlite")
        os.makedirs(os.path.dirname(database))
        with open(database, "w") as fd:
            fd.write("{}")

        with override_settings(DISTRIBUTED_SQLITE_ROOT=root.name):
            page = self.get_page(reverse("ui:distributed"))
        self.assertIn(root.name, page)
        # Paths are displayed relative to the root, and linked without the database file
        self.assertIn("ara-report/ansible.sqlite", page)
        self.assertIn('href="ara-report"', page)

    def test_playbook_report_renders_the_recording(self):
        page = self.get_page(reverse("ui:playbook", args=[self.playbook.pk]))
        for expected in (
            base.PLAYBOOK_NAME,
            base.PLAYBOOK_PATH,
            base.PLAYBOOK_CONTROLLER,
            base.PLAYBOOK_USER,
            base.ANSIBLE_VERSION,
            base.PYTHON_VERSION,
        ):
            self.assertIn(expected, page)
        for label in base.LABELS:
            self.assertIn(label, page)
        # Every task of the recording is a row of the result table
        for name in sorted(self.recording.tasks):
            self.assertIn(name, page)
        for name in base.HOST_NAMES:
            self.assertIn(name, page)
        for key in self.recording.records:
            self.assertIn(key, page)
        self.assertStatusesRendered(page, self.recording.results)

    def test_host_report_renders_facts_and_task_results(self):
        host = self.recording.host("web01")
        page = self.get_page(reverse("ui:host", args=[host.pk]))
        self.assertIn(host.name, page)
        facts = base.HOST_FACTS[host.name]
        self.assertIn(facts["ansible_distribution"], page)
        self.assertIn(facts["ansible_distribution_version"], page)
        self.assertIn(facts["ansible_kernel"], page)
        mount = facts["ansible_mounts"][0]
        self.assertIn(mount["device"], page)
        # The usage bar computes the share of the mount in use out of the two sizes, and only the
        # rendered bar holds the result: the raw facts of the host are shown as json below it,
        # where the two sizes sit apart. Asserting the percentage is what proves it read them.
        used = mount["size_total"] - mount["size_available"]
        self.assertIn("%0.1f%% used" % (100.0 * used / mount["size_total"]), page)
        # A mount reported without any size, which ansible does for a stale handle, keeps its
        # place in the facts and gets no bar rather than a division by a size that is not there.
        stale = [entry for entry in facts["ansible_mounts"] if "size_total" not in entry]
        self.assertTrue(stale, "expected the fixture to report a mount without a size")
        self.assertIn(stale[0]["mount"], page)
        # The path of the mount is no anchor for this: the raw json of the facts below displays it
        # whether a bar was drawn or not. What a bar alone produces is the name it gives itself
        # for a screen reader, and that is what must be missing here.
        self.assertNotIn("Storage usage for %s" % stale[0]["mount"], page)
        # A host report is the run of every task that reported for it, handlers included
        results = self.recording.results_for(host=host.name)
        for result in results:
            self.assertIn(result.task.name, page)
        self.assertStatusesRendered(page, results)

    def test_host_report_without_facts(self):
        # The unreachable hosts were never contacted, so their facts are empty and the page has
        # to fall back to its empty state instead of rendering an empty fact grid.
        host = self.recording.host("legacy01")
        page = self.get_page(reverse("ui:host", args=[host.pk]))
        self.assertIn(host.name, page)
        self.assertIn("No host facts were recorded for this host.", page)
        results = self.recording.results_for(host=host.name)
        self.assertTrue(results, "expected the unreachable host to have results")
        self.assertStatusesRendered(page, results)

    def test_host_report_with_facts_that_are_not_all_there(self):
        # Hosts report what they can: this one has no mounts, no kernel and no virtualization
        # facts, and its report shows the facts it does have.
        host = self.recording.host("web03")
        page = self.get_page(reverse("ui:host", args=[host.pk]))
        facts = base.HOST_FACTS[host.name]
        self.assertIn(facts["ansible_distribution"], page)
        self.assertIn(facts["ansible_fqdn"], page)
        self.assertIn("web03", page)

    def test_host_report_of_a_host_that_never_ran_a_task(self):
        # Localhost was only ever the target of a delegated task, so it has neither facts nor
        # results of its own, and its report is two empty states rather than a crash.
        host = self.recording.host("localhost")
        page = self.get_page(reverse("ui:host", args=[host.pk]))
        self.assertIn(host.name, page)
        self.assertIn("No recorded results found for this host.", page)
        self.assertIn("No host facts were recorded for this host.", page)

    def test_result_report_renders_a_failed_task(self):
        result = self.recording.result("Apply migrations", "db01")
        page = self.get_page(reverse("ui:result", args=[result.pk]))
        self.assertIn("Apply migrations", page)
        self.assertIn("db01", page)
        self.assertIn(self.recording.play("Database and validation").name, page)
        # What the module reported is the reason the task failed
        self.assertIn(base.TASK_FAILURES["Apply migrations"], page)
        self.assertStatusesRendered(page, [result])
        # The report links the task definition to the line of the file it is defined at
        self.assertIn(result.task.file.path, page)
        self.assertIn(reverse("ui:file", args=[result.task.file.pk]), page)

    def test_result_report_renders_a_delegated_task(self):
        # Delegation does not move the result off the host it ran for: the page has to name the
        # host the module actually talked to and link it.
        result = self.recording.result("Register the node in dns", "web01")
        page = self.get_page(reverse("ui:result", args=[result.pk]))
        self.assertIn("Register the node in dns", page)
        self.assertIn("web01", page)
        delegated = self.recording.host("localhost")
        self.assertIn(delegated.name, page)
        self.assertIn(reverse("ui:host", args=[delegated.pk]), page)

    def test_result_report_renders_a_loop_of_items(self):
        # A loop records one result whose content nests a result per item, and the report renders
        # each of them rather than the raw nesting.
        result = self.recording.result("Install nginx", "web01")
        page = self.get_page(reverse("ui:result", args=[result.pk]))
        self.assertIn("Install nginx", page)
        self.assertIn("All items completed", page)
        for item in ("nginx", "nginx-mod-http-brotli"):
            self.assertIn(item, page)

    def test_result_report_renders_a_diff(self):
        # A task that changed a file reports the difference it made, and the report is where the
        # file it changed and the template it changed it from are named together.
        result = self.recording.result("Deploy nginx configuration", "web01")
        page = self.get_page(reverse("ui:result", args=[result.pk]))
        self.assertIn("Deploy nginx configuration", page)
        self.assertIn("/etc/nginx/nginx.conf", page)
        self.assertIn(base.WEB_TEMPLATE_FILE, page)

    def test_result_report_explains_why_a_task_was_skipped(self):
        # A skipped result carries the reason ansible decided not to run the task, which is the
        # whole point of opening its report.
        result = self.recording.result("Deploy beta virtual host", "web01")
        page = self.get_page(reverse("ui:result", args=[result.pk]))
        self.assertIn("Deploy beta virtual host", page)
        self.assertIn("evaluated because release_channel is not beta", page)
        self.assertStatusesRendered(page, [result])

    def test_file_report_renders_its_contents(self):
        file = self.recording.file(base.PLAYBOOK_FILE)
        page = self.get_page(reverse("ui:file", args=[file.pk]))
        self.assertIn(base.PLAYBOOK_PATH, page)
        # The contents are run through a syntax highlighter: these survive it intact
        self.assertIn("gather_subset", page)
        self.assertIn("Configure web tier", page)

    def test_file_report_renders_withheld_contents(self):
        # Files matching ignored_files are recorded with a hint instead of their contents.
        file = self.recording.file(base.IGNORED_FILE)
        page = self.get_page(reverse("ui:file", args=[file.pk]))
        self.assertIn(base.IGNORED_FILE, page)
        self.assertIn(base.IGNORED_FILE_CONTENT, page)

    def test_record_report_renders_its_value(self):
        record = self.recording.records["pipeline_url"]
        page = self.get_page(reverse("ui:record", args=[record.pk]))
        self.assertIn("pipeline_url", page)
        self.assertIn(dict((r["key"], r["value"]) for r in base.RECORDS)["pipeline_url"], page)

    def test_record_report_renders_a_structured_value(self):
        # A record page shows the value a task recorded, pretty printed as json whatever the type
        # it was recorded with. The values are asserted, not the keys of this one: "api" and
        # "port" are substrings of text almost every page carries (the api link, the word
        # report), whereas a value only a record holds.
        record = self.recording.records["endpoints"]
        page = self.get_page(reverse("ui:record", args=[record.pk]))
        self.assertIn("endpoints", page)
        # Read the value back the way the view does, from what it hands the template rather than
        # from the compressed blob the database holds.
        value = serializers.DetailedRecordSerializer(record).data["value"]
        for expected in value.values():
            self.assertIn(str(expected), page)

    def test_every_report_of_the_recording_has_a_page(self):
        """
        The tests above each take one page; this one takes them all.

        A recording has a result, a file and a record page each, so their number grows with the
        fixture and spelling out a test per page does not scale. What scales is the invariant that
        every object of a recorded run has a page that renders, from every fact and content shape
        the recording holds, including the ones a hand-picked page would have skipped.
        """
        for result in self.recording.results:
            self.get_page(reverse("ui:result", args=[result.pk]))
        for file in self.recording.files.values():
            self.get_page(reverse("ui:file", args=[file.pk]))
        for record in self.recording.records.values():
            self.get_page(reverse("ui:record", args=[record.pk]))
        for host in self.recording.hosts.values():
            self.get_page(reverse("ui:host", args=[host.pk]))
        self.get_page(reverse("ui:playbook", args=[self.playbook.pk]))

    def test_robots_txt(self):
        # The only route without a name, so it is asked for by path on purpose.
        response = self.client.get("/robots.txt")
        self.assertEqual(200, response.status_code)
        self.assertIn("text/plain", response["Content-Type"])
        page = response.content.decode("utf-8")
        self.assertIn("User-agent: *", page)
        self.assertIn("Disallow: /", page)


class EmptyDatabaseRouteTestCase(TestCase):
    """
    The routes that list rows, with nothing recorded at all.

    Every list page has an empty state and none of them may turn an empty result set into a 500:
    a fresh ara server answers the index before anyone has recorded anything.
    """

    def test_list_routes_answer_without_data(self):
        for url in (reverse("ui:index"), reverse("ui:host_index"), reverse("ui:task_index")):
            response = self.client.get(url)
            self.assertEqual(200, response.status_code, "GET %s answered %s" % (url, response.status_code))
            self.assertIn("No recorded results found.", response.content.decode("utf-8"))

    def test_distributed_index_answers_without_a_database(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        with override_settings(DISTRIBUTED_SQLITE_ROOT=root.name):
            response = self.client.get(reverse("ui:distributed"))
        self.assertEqual(200, response.status_code)
        self.assertIn(root.name, response.content.decode("utf-8"))
