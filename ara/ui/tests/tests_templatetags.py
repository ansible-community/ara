# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Unit tests for the template tags and filters the reporting ui is built from.

Every page of the ui renders through the modules of ara/ui/templatetags, and the route and crawl
suites only ever exercise them with the inputs a single recording happens to hold. A filter
starting to print None, a diff formatter giving up on a shape ansible really produces, or a path
formatter crashing on a short path breaks the ui for some hosts and no rendered page of the
fixture notices. Each module is tested the way a template uses it: through its registered name so
the {% load %} binding is pinned, and on its inputs and edge cases directly, with assertions on
what a caller downstream can rely on rather than on exact markup.
"""

import datetime

from django.template import engines
from django.test import SimpleTestCase
from django.utils.dateparse import parse_datetime

from ara.ui.templatetags import (
    cli_arguments,
    datetime_formatting,
    diff_result,
    exception_escape,
    filetree,
    host_interface,
    number_utils,
    pygments_highlights,
    static_url,
    strip_db,
    truncatepath,
)


def filter_of(module, name):
    """
    Return the callable a template invokes for ``{{ x|name }}``, resolved from the module's
    register by the registered name -- which is what the templates bind to, python names aside.
    """
    return module.register.filters[name]


MODULES = [
    cli_arguments,
    datetime_formatting,
    diff_result,
    exception_escape,
    filetree,
    host_interface,
    number_utils,
    pygments_highlights,
    static_url,
    strip_db,
    truncatepath,
]


class TemplateTagLoadingTestCase(SimpleTestCase):
    """
    The ui templates reach these modules by name; the binding between the two is worth pinning.
    """

    def test_every_module_loads_and_exposes_tags(self):
        for module in MODULES:
            self.assertTrue(
                module.register.tags or module.register.filters,
                "%s exposes no template tag or filter" % module.__name__,
            )

    def test_registry_exposes_exactly_the_names_templates_use(self):
        # The ui templates load these modules and call names written as literals in them. Pinning
        # the whole surface catches a rename or a typo in a registration, which would otherwise
        # render as a missing filter error or, worse, silently change what a page shows.
        expected = {
            "cli_arguments": {"cli_arguments"},
            "datetime_formatting": {"duration_from_seconds", "format_duration", "format_date", "past_timestamp"},
            "diff_result": {"diff_result"},
            "exception_escape": {"escape_for_exception"},
            "filetree": {"as_filetree"},
            "host_interface": {"host_interface"},
            "number_utils": {"percentage", "subtract"},
            "pygments_highlights": {"format_yaml", "format_data"},
            "static_url": {"static_url"},
            "strip_db": {"strip_db"},
            "truncatepath": {"truncatepath"},
        }
        modules = {module.__name__.split(".")[-1]: module for module in MODULES}
        self.assertEqual(set(expected), set(modules))
        for name, module in modules.items():
            registered = set(module.register.tags) | set(module.register.filters)
            self.assertEqual(registered, expected[name], "template surface of %s moved" % name)

    def test_tags_render_through_their_registered_names(self):
        # One render per module is what a template actually does: {% load %} then a call by the
        # registered name, proving the engine resolves every module the templates ask for. The
        # separator is a character no tag output can contain, so the fields split cleanly.
        html = (
            engines["django"]
            .from_string(
                "{% load cli_arguments datetime_formatting diff_result exception_escape filetree host_interface "
                "number_utils pygments_highlights static_url strip_db truncatepath %}"
                '{{ "0:05.000700"|format_duration }}§'
                "{{ 90.5|duration_from_seconds }}§"
                '{{ "2026-01-01T02:30:00+00:00"|format_date }}§'
                "{{ diffs|diff_result }}§"
                '{{ "a & b"|escape_for_exception }}§'
                "{% for node in files|as_filetree %}{{ node.name }},{% endfor %}§"
                "{{ facts|host_interface:'eth0' }}§{{ 2|percentage:4 }}§{{ 10|subtract:3 }}§"
                "{{ 'key: value'|format_yaml }}§{{ 42|format_data }}§"
                "{% static_url '/playbooks/1.html' %}§"
                '{{ "/srv/ara-report/ansible.sqlite"|strip_db }}§'
                '{{ "/a/very/long/path/to/file.yml"|truncatepath:15 }}§'
                "{{ empty_args|cli_arguments }}"
            )
            .render(
                {
                    "static_generation": False,
                    "page": "index",
                    "diffs": {"prepared": "kept"},
                    "files": [],
                    "facts": {},
                    "empty_args": {},
                }
            )
        )
        fields = html.split("§")
        self.assertEqual(fields[0], "0:05.00")
        self.assertEqual(fields[1], "0:01:30.500000")
        self.assertEqual(fields[2], "01 Jan 2026 02:30:00 +0000")
        self.assertEqual(fields[3], "kept")
        # autoescape runs on top of the filter here; the ui templates interpolate this filter
        # inside {% %}, where only the filter's own escaping applies.
        self.assertEqual(fields[4], "a &amp;amp; b")
        self.assertEqual(fields[5], "")  # empty file list, no nodes
        # A missing interface renders the string "None" -- every real call site guards with
        # {% if interface_data %}, which is what keeps this harmless; pinned either way.
        self.assertEqual(fields[6], "None")
        self.assertEqual(fields[7], "50.0")
        self.assertEqual(fields[8], "7.0")
        self.assertIn("key", fields[9])
        self.assertIn("42", fields[10])
        self.assertEqual(fields[11], "/playbooks/1.html")
        self.assertEqual(fields[12], "/srv/ara-report")
        self.assertEqual(fields[13], "...to/file.yml")
        # Nothing recorded means nothing to reconstruct: the filter returns None so the
        # template renders its empty state, and the template prints python's None --
        # every call site guards with {% if cli %}.
        self.assertEqual(fields[14], "None")


class CliArgumentsTestCase(SimpleTestCase):
    """
    The CLI arguments filter the modal is built from: what reaches the reconstructed command,
    what only the raw table shows, and what nothing may present as if it had been recorded.
    """

    SENTINEL = cli_arguments.IGNORED_ARGUMENT

    def cli(self, arguments, name=None, labels=()):
        # The filter takes the serialized playbook; this is the shape it reads.
        return filter_of(cli_arguments, "cli_arguments")(
            {
                "arguments": arguments,
                "name": name,
                "labels": [{"id": i, "name": label} for i, label in enumerate(labels, start=1)],
            }
        )

    def reconstruct(self, result):
        """
        Render ``lines`` back to the plain text of each command line -- the same tokens, joined
        by the same single spaces, that the template lays out.
        """
        return [" ".join(token["t"] for token in line) for line in result["lines"]]

    def test_nothing_recorded_or_nonsense_renders_nothing(self):
        # A playbook from before arguments were recorded, or a value that is not the dict the
        # callback stores: the caller renders its empty state instead of an empty command.
        for arguments in (None, {}, [], "forks=1"):
            with self.subTest(arguments=arguments):
                self.assertIsNone(self.cli(arguments))
        for playbook in (None, "deploy.yaml"):
            with self.subTest(playbook=playbook):
                self.assertIsNone(filter_of(cli_arguments, "cli_arguments")(playbook))

    def test_reconstruction_keeps_what_describes_the_run(self):
        result = self.cli(
            {
                "forks": 7,
                "become": True,
                "become_method": "sudo",
                "verbosity": 0,
                "connection": "smart",
                "inventory": ["/etc/ansible/hosts"],
                "tags": ["all"],
                "args": ["site.yml"],
            }
        )
        lines = self.reconstruct(result)
        self.assertEqual(lines[0].split()[0], "ansible-playbook")
        full = " ".join(lines)
        self.assertIn("--forks 7", full)
        self.assertIn("--become", full)
        self.assertIn("site.yml", full)
        # Defaults and ansible's own settings describe nothing about this run: forks, become
        # and the playbook file stay, everything equal to a built-in default disappears.
        for hidden in ("--connection", "--inventory", "--tags"):
            self.assertNotIn(hidden, full)
        self.assertNotIn("-v", [token for line in lines for token in line.split() if token.startswith("-")])
        # An unset become_method says nothing even though the flag could be printed.
        self.assertNotIn("--become-method", full)
        rows = {row["key"]: row for row in result["rows"]}
        self.assertEqual(rows["forks"]["value"], "7")
        self.assertEqual(rows["become_method"]["value"], "sudo")
        self.assertEqual(result["total"], 8)
        self.assertEqual(result["unset"], 5)

    def test_become_dependents_only_mean_something_with_become(self):
        # ansible always records become_method and become_user even without --become; printing
        # them alone would reconstruct a command that never asked for privilege escalation.
        full = " ".join(self.reconstruct(self.cli({"become_method": "firejail", "become_user": "root"})))
        self.assertEqual(full, "ansible-playbook")
        full = " ".join(
            self.reconstruct(self.cli({"become": True, "become_method": "firejail", "become_user": "root"}))
        )
        self.assertIn("--become-method firejail", full)
        self.assertIn("--become-user root", full)

    def test_ad_hoc_run_is_the_ansible_program(self):
        # The callback records module_name for `ansible` invocations; timeout 10 was that
        # command's built-in default, so it says nothing about the run either.
        result = self.cli({"module_name": "ping", "timeout": 10, "args": ["all"]})
        lines = self.reconstruct(result)
        self.assertEqual(lines[0].split()[0], "ansible")
        full = " ".join(lines)
        self.assertIn("--module-name ping", full)
        self.assertNotIn("--timeout", full)
        # A timeout that is not the default is the user's and does show; ansible-playbook
        # has no built-in timeout default at all.
        full = " ".join(self.reconstruct(self.cli({"module_name": "ping", "timeout": 30})))
        self.assertIn("--timeout 30", full)
        full = " ".join(self.reconstruct(self.cli({"timeout": 10})))
        self.assertIn("--timeout 10", full)

    def test_ignored_arguments_never_reach_the_command(self):
        # The callback replaces ignored arguments with a sentinel sentence; quoting it into a
        # copyable command would reconstruct an argument nobody typed with a value that is not
        # one. Only the raw table's badge may mention it.
        result = self.cli({"extra_vars": self.SENTINEL, "forks": 7})
        full = " ".join(self.reconstruct(result))
        self.assertNotIn("--extra-vars", full)
        self.assertNotIn("-e ", full)
        self.assertNotIn("ignored", full)
        rows = {row["key"]: row for row in result["rows"]}
        self.assertTrue(rows["extra_vars"]["ignored"])
        # Ignored is not unset: something was typed, ara just did not keep it.
        self.assertFalse(rows["extra_vars"]["unset"])
        self.assertIn("--forks 7", full)
        # The same holds for a positional: ignored_arguments is configurable and the callback
        # replaces whatever key it names, playbook path included.
        result = self.cli({"args": self.SENTINEL, "check": True})
        self.assertEqual(self.reconstruct(result), ["ansible-playbook --check"])
        rows = {row["key"]: row for row in result["rows"]}
        self.assertTrue(rows["args"]["ignored"])
        # And for a list holding the sentinel (hand-posted data): badged, never printed.
        result = self.cli({"inventory": [self.SENTINEL]})
        self.assertEqual(self.reconstruct(result), ["ansible-playbook"])
        rows = {row["key"]: row for row in result["rows"]}
        self.assertTrue(rows["inventory"]["ignored"])

    def test_extra_vars_are_quoted_one_flag_per_pair(self):
        full = " ".join(self.reconstruct(self.cli({"extra_vars": ["env=prod", "motd=hello world"]})))
        # -e, not --extra-vars: the short form keeps the reconstruction short
        # even for runs with many pairs, and pastes back identically.
        self.assertEqual(full.count("-e"), 2)
        self.assertIn("-e env=prod", full)
        # Values with characters a shell would take apart are quoted, so the copied
        # command pastes back intact.
        self.assertIn("'motd=hello world'", full)

    def test_recorded_name_and_labels_replay_as_extra_vars(self):
        # ara_playbook_name and ara_playbook_labels are variables that usually ride in on -e;
        # their contents are ignored with extra_vars by default, and the playbook row is what
        # survived. Replaying them as -e pairs completes the reconstruction and pastes back
        # with the same name and labels.
        result = self.reconstruct(
            self.cli({"args": ["/srv/deploy.yaml"]}, name="deploy web tier", labels=["ui-demo", "somethingelse"])
        )
        self.assertIn("-e ara_playbook_name='deploy web tier'", result)
        self.assertIn("-e ara_playbook_labels=ui-demo,somethingelse", result)
        self.assertEqual(result[-1], "/srv/deploy.yaml")
        # Name and labels follow the user's own extra-vars and precede the path.
        both = self.reconstruct(self.cli({"extra_vars": ["env=prod"], "args": ["/srv/deploy.yaml"]}, name="nightly"))
        both_text = " ".join(both)
        self.assertLess(both_text.index("-e env=prod"), both_text.index("-e ara_playbook_name=nightly"))
        # Nothing recorded, nothing fabricated: labels start empty and name defaults null.
        self.assertEqual(
            self.reconstruct(self.cli({"args": ["/srv/deploy.yaml"]})),
            ["ansible-playbook", "/srv/deploy.yaml"],
        )

    def test_list_flags_join_or_repeat(self):
        full = " ".join(
            self.reconstruct(
                self.cli(
                    {
                        "tags": ["web", "db"],
                        "inventory": ["/infra/a.ini", "/infra/b.ini"],
                        "vault_ids": ["@prompt:1", "prompt:2"],
                    }
                )
            )
        )
        self.assertIn("--tags web,db", full)
        self.assertEqual(full.count("--inventory"), 2)
        self.assertEqual(full.count("--vault-id"), 2)

    def test_poll_zero_is_the_user_s_fire_and_forget(self):
        # The zero-means-off rule is for --background and --task-timeout; --poll 0 is never
        # the built-in 15 and changes how the run behaved, so hiding it would silently alter
        # the meaning of the pasted command.
        full = " ".join(self.reconstruct(self.cli({"poll_interval": 0})))
        self.assertIn("--poll 0", full)
        # The built-in default still disappears.
        full = " ".join(self.reconstruct(self.cli({"poll_interval": 15})))
        self.assertNotIn("--poll", full)

    def test_unknown_options_stay_visible_but_unflagged(self):
        # Options added by future ansible-core versions must not be dropped and must not be
        # guessed at: they skip the reconstruction and count as set in the raw table.
        result = self.cli({"some_future_option": 7, "another_one": {"nested": [1]}})
        self.assertEqual(self.reconstruct(result), ["ansible-playbook"])
        rows = {row["key"]: row for row in result["rows"]}
        self.assertEqual(sorted(rows), ["another_one", "some_future_option"])
        self.assertFalse(rows["some_future_option"]["unset"])
        self.assertEqual(rows["some_future_option"]["value"], "7")
        self.assertEqual(result["unset"], 0)
        self.assertEqual(result["total"], 2)

    def test_rows_carry_display_values_for_the_table(self):
        rows = self.cli({"tags": ["all"], "verbosity": 0, "forks": 7})["rows"]
        # Rows are sorted by argument name; values render the way a table cell reads them.
        self.assertEqual([row["key"] for row in rows], ["forks", "tags", "verbosity"])
        self.assertEqual(rows[1], {"key": "tags", "value": "all", "unset": True, "ignored": False})
        self.assertEqual(rows[0]["value"], "7")
        self.assertFalse(rows[0]["unset"])

    def test_long_values_get_a_line_of_their_own(self):
        # The display wraps the command with backslash continuations: the program leads its
        # line with the posture flags, short flags pack onto a shared line while a long path
        # is placed alone where it cannot break mid-path.
        lines = self.reconstruct(self.cli({"check": True, "diff": True}))
        self.assertEqual(lines, ["ansible-playbook --check --diff"])
        lines = self.reconstruct(self.cli({"forks": 7, "args": ["tests/integration/benchmark.yaml"]}))
        self.assertEqual(lines, ["ansible-playbook --forks 7", "tests/integration/benchmark.yaml"])
        # A long value travels alone even on a flag group, not just as a positional.
        long_task = "Configure web tier for the staging environment"
        lines = self.reconstruct(self.cli({"check": True, "start_at_task": long_task}))
        self.assertEqual(lines[0], "ansible-playbook --check")
        self.assertEqual(lines[-1], "--start-at-task '%s'" % long_task)

    def test_headline_flags_lead_the_program_line(self):
        # The flags describing the posture of a run -- how verbose, dry-run, diffing,
        # escalating, how fast -- are what a reader scans for first, so they share the
        # program's line instead of being packed, in this order.
        lines = self.reconstruct(
            self.cli(
                {
                    "verbosity": 2,
                    "check": True,
                    "diff": True,
                    "become": True,
                    "timeout": 30,
                    "forks": 20,
                    "flush_cache": True,
                    "force_handlers": True,
                    "args": ["/srv/deploy.yaml"],
                }
            )
        )
        self.assertEqual(lines[0], "ansible-playbook -vv --check --diff --become --timeout 30 --forks 20")
        self.assertIn("--flush-cache --force-handlers", " ".join(lines))
        self.assertEqual(lines[-1], "/srv/deploy.yaml")
        # Verbosity renders its flag at any level, and even a lone -vvv earns the first line
        # -- the program never sits alone above a run whose loudest trait was verbosity.
        self.assertEqual(self.reconstruct(self.cli({"verbosity": 3})), ["ansible-playbook -vvv"])
        # Flags outside the list are packed like always: only the posture of the run leads.
        lines = self.reconstruct(self.cli({"step": True, "syntax": True}))
        self.assertEqual(lines, ["ansible-playbook", "--syntax-check --step"])

    def test_related_flags_are_printed_as_groups(self):
        # ARGS_ORDER is the print order: identity flags neighbor each other, targeting flags
        # follow, then inventory, then the vault family -- so the packed command reads as
        # themed lines instead of an alphabetical scatter.
        result = self.reconstruct(
            self.cli(
                {
                    "check": True,
                    "start_at_task": "web",
                    "tags": ["web"],
                    "remote_user": "deploy",
                    "vault_ids": ["staging@prompt"],
                    "skip_tags": ["packages"],
                    "ask_vault_pass": True,  # nosec B105, not a password
                    "inventory": ["/infra/prod.ini", "/infra/group_vars"],
                    "become": True,
                    "become_user": "root",
                    "subset": "web:!db",
                    "flush_cache": True,
                }
            )
        )
        # Flat text order (headline line first, then packed groups in table order).
        full = " ".join(result).split()
        positions = {flag: full.index(flag) for flag in ("--user", "--become-user", "--limit", "--tags", "--skip-tags")}
        self.assertLess(positions["--user"], positions["--become-user"])
        self.assertLess(positions["--become-user"], positions["--limit"])
        self.assertLess(positions["--limit"], positions["--tags"])
        self.assertLess(positions["--tags"], positions["--skip-tags"])
        sequence = " ".join(result)
        self.assertLess(sequence.index("--skip-tags"), sequence.index("--inventory"))
        # The vault family stays together, and nothing else interleaves between the two.
        self.assertIn("--ask-vault-pass --vault-id staging@prompt", sequence)


class DurationFormattingTestCase(SimpleTestCase):
    def test_duration_from_seconds_formats_timedelta(self):
        self.assertEqual(filter_of(datetime_formatting, "duration_from_seconds")(0), "0:00:00")
        self.assertEqual(filter_of(datetime_formatting, "duration_from_seconds")(3661.5), "1:01:01.500000")

    def test_format_duration_drops_the_microseconds(self):
        # Templates pipe model durations, always "H:MM:SS.ffffff", straight into the cell.
        self.assertEqual(filter_of(datetime_formatting, "format_duration")("0:05.000700"), "0:05.00")
        self.assertEqual(filter_of(datetime_formatting, "format_duration")("1:01:01.500000"), "1:01:01.50")

    def test_format_duration_of_nothing_is_empty(self):
        # A task interrupted in flight has no duration: the cell stays empty rather than
        # rendering python's None for the user to read.
        self.assertEqual(filter_of(datetime_formatting, "format_duration")(None), "")

    def test_format_date_renders_the_instant(self):
        self.assertEqual(
            filter_of(datetime_formatting, "format_date")("2026-01-01T02:30:00+00:00"), "01 Jan 2026 02:30:00 +0000"
        )
        # The api also serves the Zulu spelling of the same instant.
        self.assertEqual(
            filter_of(datetime_formatting, "format_date")("2026-01-01T02:30:00Z"), "01 Jan 2026 02:30:00 +0000"
        )

    def test_format_date_of_nothing_is_empty(self):
        # An interrupted task has no end to parse either; parsing None is a hard error.
        self.assertEqual(filter_of(datetime_formatting, "format_date")(None), "")

    def test_past_timestamp_is_parseable_and_in_the_past(self):
        # Templates feed the output into api query parameters, so it has to parse as an
        # instant, and a range is only useful if the timestamp really is that far back.
        for name, value, expected in (
            ("weeks", datetime_formatting.past_timestamp(weeks=2), datetime.timedelta(weeks=2)),
            ("days", datetime_formatting.past_timestamp(days=1), datetime.timedelta(days=1)),
            ("hours", datetime_formatting.past_timestamp(hours=6), datetime.timedelta(hours=6)),
            # The "Last 60 minutes" search buttons across the ui feed minutes directly.
            ("minutes", datetime_formatting.past_timestamp(minutes=60), datetime.timedelta(minutes=60)),
            ("seconds", datetime_formatting.past_timestamp(seconds=30), datetime.timedelta(seconds=30)),
            ("none", datetime_formatting.past_timestamp(), datetime.timedelta(0)),
        ):
            with self.subTest(range=name):
                timestamp = parse_datetime(value)
                self.assertIsNotNone(timestamp)
                self.assertLess(timestamp, datetime.datetime.now())
                self.assertGreater(timestamp, datetime.datetime.now() - expected - datetime.timedelta(minutes=5))


class DiffResultTestCase(SimpleTestCase):
    def test_string_diff_is_unified_with_headers(self):
        diff = diff_result.diff_result({"before": "a\nb", "after": "a\nc", "before_header": "bh", "after_header": "ah"})
        lines = diff.splitlines()
        self.assertEqual(lines[0], "--- bh")
        self.assertEqual(lines[2], "+++ ah")
        self.assertIn("-b", lines)
        self.assertIn("+c", lines)

    def test_dict_diff_is_serialized_then_unified(self):
        # Modules like file report their diff as two dicts; the headers name each side.
        diff = diff_result.diff_result(
            {"before": {"state": "absent"}, "after": {"state": "file"}, "before_header": "b", "after_header": "a"}
        )
        lines = diff.splitlines()
        self.assertEqual(lines[0], "--- b")
        self.assertIn('+    "state": "file"', lines)
        self.assertIn('-    "state": "absent"', lines)

    def test_prepared_diff_is_kept_verbatim(self):
        # Modules like apt or git hand over a diff they rendered themselves; we add nothing.
        self.assertEqual(diff_result.diff_result({"prepared": "l1\nl2"}), "l1\nl2")

    def test_list_of_diffs_is_rendered_together(self):
        # lineinfile and friends report one diff per changed item.
        diff = diff_result.diff_result(
            [
                {"before": "a", "after": "b"},
                {"prepared": "prepared line"},
            ]
        )
        self.assertIn("-a", diff.splitlines())
        self.assertIn("+b", diff.splitlines())
        self.assertIn("prepared line", diff.splitlines())

    def test_conforming_diff_without_headers_uses_defaults(self):
        diff = diff_result.diff_result({"before": "a", "after": "b"})
        lines = diff.splitlines()
        self.assertEqual(lines[0], "--- before")
        self.assertEqual(lines[2], "+++ after")

    def test_non_conforming_diff_is_passed_through(self):
        # A module free to shape its diff key however it likes must not turn the page into a 500:
        # whatever we cannot render is displayed as the module provided it.
        unexpected = {"unexpected": "shape"}
        self.assertIs(diff_result.diff_result(unexpected), unexpected)


class EscapeForExceptionTestCase(SimpleTestCase):
    def test_markup_significant_characters_are_escaped(self):
        self.assertEqual(
            filter_of(exception_escape, "escape_for_exception")("a & b < c > d \"e\" 'f'"),
            "a &amp; b &lt; c &gt; d &quot;e&quot; &#x27;f&#x27;",
        )

    def test_ampersands_are_escaped_first(self):
        # & must be escaped before the other entities exist, or it would escape them again:
        # an input already spelling &amp; comes back with the ampersand alone re-escaped.
        self.assertEqual(filter_of(exception_escape, "escape_for_exception")("&amp;"), "&amp;amp;")

    def test_newlines_become_breaks(self):
        # Exceptions are multi line and land inside an html attribute rendered as a popover.
        self.assertEqual(filter_of(exception_escape, "escape_for_exception")("first\nsecond"), "first<br>second")

    def test_falsy_values_are_returned_as_they_came(self):
        # The empty state of an exception cell is nothing, not the string "None".
        self.assertEqual(filter_of(exception_escape, "escape_for_exception")(""), "")
        self.assertIsNone(filter_of(exception_escape, "escape_for_exception")(None))
        self.assertEqual(filter_of(exception_escape, "escape_for_exception")(0), 0)


class FileTreeTestCase(SimpleTestCase):
    def test_paths_become_nested_nodes(self):
        nodes = filetree.build_tree([{"path": "/a/b/c.yml", "id": 1}, {"path": "/a/d.txt", "id": 2}])
        self.assertEqual(len(nodes), 1)
        directory = nodes[0]
        self.assertEqual((directory["name"], directory["path"], directory["is_file"]), ("a", "/a", False))
        self.assertEqual([child["name"] for child in directory["children"]], ["b", "d.txt"])
        nested = directory["children"][0]
        self.assertEqual(nested["children"][0]["file_id"], 1)

    def test_directories_sort_before_files_case_insensitively(self):
        # The file tree is a listing people scan by eye: a directory and a file sharing a stem
        # must not scatter, and capitalisation must not decide order.
        nodes = filetree.build_tree(
            [
                {"path": "/B.txt", "id": 1},
                {"path": "/a.txt", "id": 2},
                {"path": "/a/file", "id": 3},
            ]
        )
        self.assertEqual([node["name"] for node in nodes], ["a", "a.txt", "B.txt"])

    def test_serialized_objects_work_like_dicts(self):
        # Templates receive serializer output, and wherever a queryset survives it is walked by
        # attribute instead of key.

        class File:
            path = "/playbooks/site.yml"
            id = 7

        nodes = filetree.build_tree([File()])
        self.assertEqual(nodes[0]["name"], "playbooks")
        self.assertEqual(nodes[0]["children"][0]["file_id"], 7)

    def test_nothing_to_tree_is_empty(self):
        self.assertEqual(filetree.build_tree([]), [])
        self.assertEqual(filter_of(filetree, "as_filetree")([]), [])

    def test_file_whose_path_prefixes_another_file_crashes_today(self):
        # Known bug, pinned deliberately: a leaf is marked with children=None, so a recorded
        # file whose path is also a directory prefix of another recorded file raises when the
        # colliding path is walked next, turning the playbook page into a 500. The fix belongs
        # to the module (start children at {} on collision); until then a silent pass is worse
        # than a red pin here.
        with self.assertRaises(TypeError):
            filetree.build_tree([{"path": "/a/b", "id": 1}, {"path": "/a/b/c", "id": 2}])

    def test_directory_that_later_looks_like_a_file_keeps_both_flags(self):
        # The reverse collision order does not crash but produces a hybrid node: is_file True
        # while children is populated. filetree_node.html branches on is_file first, so the
        # subtree below silently disappears from the page. Same known bug family.
        nodes = filetree.build_tree([{"path": "/a/b/c", "id": 1}, {"path": "/a/b", "id": 2}])
        hybrid = nodes[0]["children"][0]
        self.assertTrue(hybrid["is_file"])
        self.assertEqual([child["name"] for child in hybrid["children"]], ["c"])

    def test_nodes_link_files_by_id_and_directories_by_path(self):
        # A template renders one link per node: files need their id for the url, directories
        # only ever need their path.
        nodes = filetree.build_tree([{"path": "/one/two/file.yml", "id": 42}])
        node = nodes[0]["children"][0]["children"][0]
        self.assertEqual(node["path"], "/one/two/file.yml")
        self.assertEqual(node["file_id"], 42)
        self.assertIsNone(nodes[0]["file_id"])
        self.assertIsNone(node["children"])


class HostInterfaceTestCase(SimpleTestCase):
    FACTS = {
        "ansible_eth0": {"device": "eth0", "ipv4": {"address": "10.0.0.1"}},
        "ansible_enp0s3": {},
        "ansible_distribution": "Fedora",
    }

    def test_interface_data_comes_from_the_prefixed_fact(self):
        self.assertEqual(
            filter_of(host_interface, "host_interface")(self.FACTS, "eth0"),
            {"device": "eth0", "ipv4": {"address": "10.0.0.1"}},
        )

    def test_missing_or_empty_interface_is_none(self):
        # A host without the interface, or with the fact collected empty, renders the same
        # empty row rather than a KeyError deep in a template.
        self.assertIsNone(filter_of(host_interface, "host_interface")(self.FACTS, "wlan0"))
        self.assertIsNone(filter_of(host_interface, "host_interface")(self.FACTS, "enp0s3"))

    def test_nothing_to_look_at_is_none(self):
        self.assertIsNone(filter_of(host_interface, "host_interface")(None, "eth0"))
        self.assertIsNone(filter_of(host_interface, "host_interface")({}, "eth0"))
        self.assertIsNone(filter_of(host_interface, "host_interface")(self.FACTS, None))
        self.assertIsNone(filter_of(host_interface, "host_interface")(self.FACTS, ""))


class NumberUtilsTestCase(SimpleTestCase):
    def test_percentage_of_a_part(self):
        # A computed percentage is a float; the clamp and fallback paths return plain ints.
        self.assertIsInstance(filter_of(number_utils, "percentage")(2, 4), float)
        self.assertEqual(filter_of(number_utils, "percentage")(2, 4), 50.0)
        self.assertEqual(filter_of(number_utils, "percentage")("7.5", 10), 75.0)

    def test_percentage_stays_a_percentage(self):
        # Bars are drawn with the result as a css width, so anything outside 0..100 is a
        # broken layout; nonsense inputs fall back to an empty bar instead of a crash.
        self.assertIsInstance(filter_of(number_utils, "percentage")(-1, 4), int)
        self.assertEqual(filter_of(number_utils, "percentage")(-1, 4), 0)
        self.assertEqual(filter_of(number_utils, "percentage")(200, 4), 100)
        self.assertEqual(filter_of(number_utils, "percentage")(5, 0), 0)
        self.assertEqual(filter_of(number_utils, "percentage")("x", 4), 0)
        self.assertEqual(filter_of(number_utils, "percentage")(None, 4), 0)

    def test_subtract(self):
        self.assertEqual(filter_of(number_utils, "subtract")(10, 3), 7.0)
        self.assertEqual(filter_of(number_utils, "subtract")("7.5", 2.5), 5.0)

    def test_subtract_of_nonsense_is_zero(self):
        # The disk usage bar computes used from reported sizes; a mount missing a size must
        # draw an empty bar, not raise inside a {% with %}.
        self.assertEqual(filter_of(number_utils, "subtract")("x", 1), 0)
        self.assertEqual(filter_of(number_utils, "subtract")(None, 1), 0)


class PygmentsHighlightsTestCase(SimpleTestCase):
    def test_format_yaml_renders_with_line_anchors(self):
        # File views promise deep links like file.html#line-7, which only work if yaml is
        # highlighted with line anchors.
        html = pygments_highlights.format_yaml("key: value")
        self.assertIn('href="#line-1"', html)
        self.assertIn("key", html)

    def test_format_yaml_of_nothing_renders_a_table_anywhere(self):
        # An empty file is still a file page; it renders the chrome with nothing in it rather
        # than a bare None.
        html = pygments_highlights.format_yaml("")
        self.assertIn("codehilite", html)
        self.assertNotIn("None", html)

    def test_format_data_of_nothing_is_nothing(self):
        self.assertIsNone(pygments_highlights.format_data(None))

    def test_format_data_renders_scalars_plaintly(self):
        for value in (42, True, 3.5):
            with self.subTest(value=value):
                html = pygments_highlights.format_data(value)
                self.assertIn("codehilite", html)
                self.assertIn(str(value), html)

    def test_format_data_pretty_prints_and_sorts_structures(self):
        # Facts and results arrive as dicts, lists and json strings; keys sorted alphabetically
        # is what makes two renders of the same fact comparable side by side.
        from_dict = pygments_highlights.format_data({"b": 1, "a": 2})
        from_string = pygments_highlights.format_data('{"b": 1, "a": 2}')
        for html in (from_dict, from_string):
            self.assertLess(html.index('"a"'), html.index('"b"'))
            self.assertIn('"a"', html)

    def test_format_data_highlights_diff_looking_strings(self):
        # Some modules store a raw diff as a string; the diff lexer colours the --- and +++
        # headers (and only they get the deletion/insertion token classes).
        html = pygments_highlights.format_data("--- before\n+++ after")
        self.assertIn('class="gd">--- before', html)
        self.assertIn('class="gi">+++ after', html)

    def test_format_data_keeps_plain_strings_plain(self):
        html = pygments_highlights.format_data("plain text")
        self.assertIn("plain text", html)


class StaticUrlTestCase(SimpleTestCase):
    def test_live_server_links_stay_absolute(self):
        context = {"static_generation": False, "page": "playbook"}
        self.assertEqual(static_url.static_url(context, "/playbooks/1.html"), "/playbooks/1.html")

    def test_generated_index_links_are_relative(self):
        # The statically generated site has to work from any directory, so the index keeps
        # bare relative links.
        context = {"static_generation": True, "page": "index"}
        self.assertEqual(static_url.static_url(context, "/playbooks/1.html"), "playbooks/1.html")

    def test_generated_detail_pages_climb_out_of_their_directory(self):
        # Generated pages live in per-type directories, so links from them go up one level.
        context = {"static_generation": True, "page": "playbook"}
        self.assertEqual(static_url.static_url(context, "/playbooks/1.html"), "../playbooks/1.html")
        self.assertEqual(static_url.static_url(context, "css/ara.css"), "../css/ara.css")

    def test_missing_context_keys_raise_a_keyerror(self):
        # The tag indexes the context directly. Every current view sets both keys, so this is
        # latent rather than live; pinned so switching to .get() stays a conscious change.
        with self.assertRaises(KeyError):
            static_url.static_url({"static_generation": True}, "/x/1.html")
        with self.assertRaises(KeyError):
            static_url.static_url({"page": "index"}, "/x/1.html")


class StripDbTestCase(SimpleTestCase):
    def test_database_file_is_stripped_from_the_path(self):
        # The distributed sqlite listing links the directory holding the databases, not the
        # sqlite file itself.
        self.assertEqual(
            filter_of(strip_db, "strip_db")("/srv/reports/ara-report/ansible.sqlite"), "/srv/reports/ara-report"
        )

    def test_paths_without_a_database_are_left_alone(self):
        self.assertEqual(filter_of(strip_db, "strip_db")("/no/match.db"), "/no/match.db")


class TruncatePathTestCase(SimpleTestCase):
    def test_paths_that_fit_are_returned_as_they_came(self):
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/a/b/c.yml", 50), "/a/b/c.yml")

    def test_long_paths_keep_their_tail_and_advertise_the_cut(self):
        # Playbook paths in tables and titles have to stay readable at the interesting end:
        # the deepest directories and the file, with leading separators dropped whole.
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/a/very/long/path/to/file.yml", 15), "...to/file.yml")

    def test_basename_too_long_for_the_budget_is_cut_itself(self):
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/abc/def/xyz.txt", 5), "...t")

    def test_non_paths_lose_their_tail(self):
        # A label or a URL with no separator looks better cut from the end than dotted off.
        self.assertEqual(filter_of(truncatepath, "truncatepath")("abcdefghij", 6), "ab...")

    def test_a_budget_that_is_not_a_number_disables_truncation(self):
        # Templates pass literals; a nonsense budget must not raise and must not cut.
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/a/b/c.yml", "notanint"), "/a/b/c.yml")

    def test_path_exactly_as_long_as_the_budget_is_still_cut(self):
        # The fits-the-budget comparison is strict, so a path exactly as long as the budget is
        # truncated even though it would fit; one character more keeps it whole.
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/a/b", 4), "...b")
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/a/b", 5), "/a/b")

    def test_basename_exactly_as_long_as_the_budget_is_cut_itself(self):
        # Same strictness on the basename comparison: equality takes the "too long" branch.
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/dir/file.yml", 8), "....yml")

    def test_tiny_budgets_violate_the_budget_they_were_given(self):
        # Known bug, pinned: when the basename itself is cut the formula is
        # "..." + basename[4 - budget:], which grows past a budget of 4 and even as the
        # budget shrinks, contradicting the docstring. Templates never pass budgets below 25,
        # so this stays latent; a clamp fix must update these pins on purpose.
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/some/dir/file.txt", 4), "...file.txt")
        self.assertEqual(filter_of(truncatepath, "truncatepath")("/some/dir/file.txt", 1), "...e.txt")

    def test_truncation_happens_on_separators_not_mid_word(self):
        # A path is cut between components, never through a file name: components are dropped
        # from the front until the kept tail fits the budget.
        truncated = filter_of(truncatepath, "truncatepath")("/verylong/directoryname/file.yml", 14)
        self.assertEqual(truncated, "...file.yml")
        self.assertTrue(truncated.endswith("file.yml"))
        self.assertNotIn("directoryname", truncated)
