# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Regression coverage for the web ui report of a single task result (ara.ui.views.Result).
"""

import datetime

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from ara.api.tests import factories


class ResultReportTestCase(APITestCase):
    def _record_result(self, started, ended):
        playbook = factories.PlaybookFactory(status="running")
        return factories.ResultFactory(
            playbook=playbook,
            task=factories.TaskFactory(playbook=playbook, status="running"),
            host=factories.HostFactory(playbook=playbook),
            started=started,
            ended=ended,
        )

    def test_the_moment_a_result_ended_is_displayed_as_the_server_keeps_it(self):
        # Pinned a few hours before midnight utc, the hour where the two disagree: the report
        # displays the moment as the timezone of the server keeps it, the evening of the day
        # before, so a report displaying utc fails, and so does one displaying a date alone
        # since the moment is displayed whole.
        ended = datetime.datetime(2026, 1, 1, 2, 30, tzinfo=datetime.timezone.utc)
        result = self._record_result(started=ended - datetime.timedelta(minutes=5), ended=ended)
        response = self.client.get(reverse("ui:result", args=[result.pk]))

        self.assertEqual(200, response.status_code)
        self.assertIn(timezone.localtime(ended).strftime("%d %b %Y %H:%M:%S"), response.content.decode("utf-8"))

    def test_report_of_a_result_that_never_ended(self):
        # A run interrupted while a task was in flight records that task with a start and no
        # end. Its report has to render, and the date it does not have must stay blank instead
        # of displaying python's None to the user.
        started = timezone.now()
        result = self._record_result(started=started, ended=None)
        response = self.client.get(reverse("ui:result", args=[result.pk]))

        self.assertEqual(200, response.status_code)
        page = response.content.decode("utf-8")
        # The label of the row whose value has to stay blank: the report holds the moment under
        # this title, so finding the title is what makes the absence below mean something.
        self.assertIn("Date at which the task ended", page)
        # A filter handed a value it cannot format renders python's None where the value belongs.
        # Where a template writes a value between tags on a line of its own, what it renders
        # arrives wrapped in the indentation of the template, and that space belongs to the
        # layout rather than to the value.
        self.assertNotRegex(page, r">\s*None\s*<", "the report displayed a moment it does not have")
