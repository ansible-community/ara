# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Regression coverage for how the web ui displays the `results` key of a task's content.

ansible-core reserves `results` for the nested items of a looped task, but modules are free
to return arbitrary data under that key: the package/dnf/yum modules return a flat list of
strings and other modules return a plain dict. The report has to display every shape
instead of silently rendering empty tables (issue #541).

The assertions check the shape of the rendering, not only that the payload appears in the
page: any data at all appears in the page when `results` falls through to the generic json
formatting, which is not the same thing as being displayed as nested results.
"""

import re

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from ara.api.tests import factories, utils
from ara.ui.templatetags.nested_results import categorize


class CategorizeResultsTestCase(SimpleTestCase):
    def test_flat_values_display_as_list_items(self):
        strings, mappings = categorize(["Installed: kernel-4.18.el8", "Removed: kernel-4.18.el7"])
        self.assertEqual(strings, ["Installed: kernel-4.18.el8", "Removed: kernel-4.18.el7"])
        self.assertEqual(mappings, [])

    def test_a_bare_string_displays_as_a_single_list_item(self):
        strings, mappings = categorize("nothing to do")
        self.assertEqual(strings, ["nothing to do"])
        self.assertEqual(mappings, [])

    def test_loop_items_display_as_nested_tables(self):
        first = {"item": "alpha", "changed": False}
        second = {"item": "beta", "changed": True}
        strings, mappings = categorize([first, second])
        self.assertEqual(strings, [])
        self.assertEqual(mappings, [first, second])

    def test_a_dict_displays_as_one_nested_table(self):
        strings, mappings = categorize({"nginx": "ok"})
        self.assertEqual(strings, [])
        self.assertEqual(mappings, [{"nginx": "ok"}])

    def test_mixed_items_are_split_by_kind(self):
        entry = {"item": "beta"}
        strings, mappings = categorize(["a string", entry])
        self.assertEqual(strings, ["a string"])
        self.assertEqual(mappings, [entry])

    def test_scalars_are_displayed_rather_than_crashing(self):
        self.assertEqual(categorize(42), ([42], []))
        self.assertEqual(categorize(None), ([None], []))


class ResultNestedResultsTestCase(APITestCase):
    def _record_result(self, content):
        playbook = factories.PlaybookFactory(status="running")
        return factories.ResultFactory(
            playbook=playbook,
            task=factories.TaskFactory(playbook=playbook, status="ok"),
            host=factories.HostFactory(playbook=playbook),
            content=utils.compressed_obj(content),
        )

    def _page(self, result):
        response = self.client.get(reverse("ui:result", args=[result.pk]))
        self.assertEqual(200, response.status_code)
        return response.content.decode("utf-8")

    def test_loop_results_are_displayed_as_nested_tables(self):
        result = self._record_result(
            {
                "changed": True,
                "results": [
                    {"item": "alpha", "changed": False, "stdout": "hello alpha"},
                    {"item": "beta", "changed": True, "stdout": "hello beta"},
                ],
            }
        )
        page = self._page(result)

        # The anchors of the nested tables, one per field of each loop item: only the nested
        # result rendering produces them, a json dump of the whole list does not.
        for index in ("1", "2"):
            for field in ("item", "changed", "stdout"):
                self.assertIn(f'id="{field}_{index}"', page)
        self.assertNotIn("&quot;", page, "the loop items were dumped as json instead of displayed")

    def test_package_results_of_strings_are_displayed_as_a_list(self):
        # The package/dnf/yum modules return the transactions as a list of strings under
        # `results`: every one of them has to be displayed rather than an empty table.
        packages = [
            "Installed: kernel-4.18.0-513.18.1.el8_9.x86_64",
            "Installed: systemd-239-78.0.4.el8.x86_64",
            "Removed: systemd-239-78.0.3.el8.x86_64",
        ]
        result = self._record_result({"changed": True, "results": packages})
        page = self._page(result)

        for package in packages:
            # Displayed as a list item rather than nested tables: the anchor of the nested
            # tables is only produced by the loop rendering.
            self.assertRegex(page, rf"<li>.{{0,120}}?{re.escape(package)}")
        self.assertNotIn('<h4 id="result_1">', page)

    def test_dict_results_are_displayed_as_a_nested_table(self):
        # Modules returning a plain dict under `results` cannot be displayed as nested task
        # results item by item: display it as a single set of fields instead of nothing.
        result = self._record_result({"changed": True, "results": {"nginx": "ok", "httpd": "failed"}})
        page = self._page(result)

        self.assertIn('id="nginx_1"', page)
        self.assertIn('id="httpd_1"', page)
        self.assertIn("failed", page)
