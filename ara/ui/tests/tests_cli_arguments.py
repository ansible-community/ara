# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Rendering tests for the CLI arguments modal the playbook pages carry.

The modal's job is to show a reconstructed command line and the raw recorded arguments behind
it, so these tests assert what a reader of the page can rely on: the flags and values of the
reconstruction and the indent of its continuation lines, the honesty count about the defaults
it hides, the default rows that stay in the page for the search box to find, and above all
that an argument ara was told to ignore never appears on the page as if it had been recorded.
"""

import re

from rest_framework.test import APITestCase

from ara.api.tests import factories, utils
from ara.ui.templatetags.cli_arguments import IGNORED_ARGUMENT


class CLIArgumentsModalTestCase(APITestCase):
    def playbook_with_arguments(self, arguments):
        return factories.PlaybookFactory(arguments=utils.compressed_obj(arguments))

    def get_index(self):
        response = self.client.get("/")
        self.assertEqual(200, response.status_code, "GET / answered %s" % response.status_code)
        return response.content.decode("utf-8")

    def test_index_reconstructs_the_command_with_indented_continuations(self):
        self.playbook_with_arguments(
            {
                "forks": 7,
                "become": True,
                # Built-in defaults: hidden from the command, kept in the raw table below.
                "become_method": "sudo",
                "connection": "smart",
                "args": ["tests/integration/benchmark.yaml"],
            }
        )
        page = self.get_index()
        self.assertIn(">ansible-playbook<", page)
        self.assertIn(">--forks<", page)
        self.assertIn(">--become<", page)
        self.assertIn(">tests/integration/benchmark.yaml<", page)
        # A wrapped command continues after a backslash and two spaces of indent, the way a
        # shell continuation reads -- the page shows exactly what copying yields.
        self.assertIn(" \\\n  ", page)
        # The defaults the command hides stay in the raw table, searchable, and the count
        # line says how many were hidden.
        self.assertIn("<code>connection</code>", page)
        self.assertIn("<code>become_method</code>", page)
        self.assertIn("recorded arguments were unset", page)

    def test_index_badges_ignored_arguments_and_keeps_them_out_of_the_command(self):
        self.playbook_with_arguments({"extra_vars": IGNORED_ARGUMENT, "forks": 7})
        page = self.get_index()
        # The sentinel is ara's internal note, never a recorded value: no flag for it in the
        # command, and its sentence never printed for the user to read.
        self.assertNotIn("--extra-vars", page)
        self.assertNotIn(IGNORED_ARGUMENT, page)
        # What the user gets instead is the badge on the raw table row.
        self.assertIn("ignored by ara", page)
        self.assertIn("--forks", page)

    def chip(self, page):
        # The modal header chip: one link whose text is `#<id> · name-or-path`.
        match = re.search(r"<a [^>]*>#1 · [^<]*</a>", page)
        chip = match.group(0) if match else ""
        self.assertTrue(chip, "no modal chip found in the page")
        return chip

    def test_modal_chip_shows_the_name_with_a_path_tooltip(self):
        self.playbook_with_arguments({"forks": 7})
        chip = self.chip(self.get_index())
        self.assertIn("#1 · test-playbook</a>", chip)
        self.assertIn('title="/path/playbook.yml"', chip)

    def test_modal_chip_falls_back_to_the_path_without_a_name(self):
        # A playbook recorded without ara_playbook_name has name=None: the chip shows the
        # path; the tooltip stays because that path is itself truncated.
        factories.PlaybookFactory(name=None, arguments=utils.compressed_obj({"forks": 7}))
        page = self.get_index()
        chip = self.chip(page)
        self.assertIn("#1 · /path/playbook.yml</a>", chip)
        self.assertNotIn("None", chip)
        self.assertIn('title="/path/playbook.yml"', chip)

    def test_index_says_so_when_nothing_was_recorded(self):
        self.playbook_with_arguments({})
        page = self.get_index()
        self.assertIn("No CLI arguments were recorded", page)
