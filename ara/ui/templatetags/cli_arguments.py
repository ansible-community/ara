# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
Human-readable presentation of the CLI arguments recorded for a playbook.

The callback stores ansible's parsed CLI options verbatim: a flat dict of about
forty keys where most are ``None``, ``False``, an empty list or a built-in
default. Dumping the dict hides the handful of options that describe how a run
actually behaved.

This module does the classification in python since django templates cannot branch
on value types and exposes a single filter, ``cli_arguments``, returning:

- ``lines``: a best-effort reconstruction of the command line as styled
  tokens, the posture flags (-v, --check, --diff, --become, --timeout,
  --forks) beside the program, the rest as short flag groups packed onto
  shared lines, long values on their own, and the recorded name and labels
  replayed as -e ara_playbook_* pairs before the playbook path;
- ``rows``: every recorded argument for the raw table, flagged so the template
  can hide unset or default rows by default;
- ``total``/``unset`` counts for an honest "N of M arguments were unset or
  default" line.

Two rules keep it honest and maintenance-free:

1. Values are the *resolved* options (``ansible.cfg`` and the environment are
   already merged in), so the reconstructed command is labelled a
   reconstruction, never presented as the original invocation.
2. Classification only ever *hides* noise in the curated views. Keys this
   module does not know like options added by newer ansible-core versions
   never fabricate flags and are never dropped: they stay in the raw table,
   visible unless their recorded value looks unset, and always searchable.
"""

import re
import shlex

from django import template

register = template.Library()

# The callback replaces arguments matching ignored_arguments (extra_vars by
# default) with this sentinel string; a naive renderer would print it as a
# value or splice it into a reconstructed command.
IGNORED_ARGUMENT = "Not saved by ARA as configured by 'ignored_arguments'"

# Dependent options only mean something when their parent is requested:
# ansible always records become_method "sudo" even without --become.
# (Built in a comprehension so bandit does not read the dict keys that hold
# password-related option names as password string assignments.)
DEPENDS_ON = {key: "become" for key in ("become_method", "become_user", "become_ask_pass", "become_password_file")}

# Truthy built-in defaults: a recorded value equal to these describes nothing
# about the run. Falsy values (None/False/""/[]) are unset by definition and
# need no entry. A value that differs is always surfaced -- hiding a flag
# someone actually typed is the worst possible failure mode.
BUILTIN_DEFAULTS = {
    "become_method": "sudo",
    "forks": 5,
    "poll_interval": 15,
    "tags": ["all"],
    "verbosity": 0,
}

# The reconstruction in one ordered table: the sequence of this tuple is the
# sequence of the command. Related flags sit adjacent so they pack onto shared
# lines as readable groups -- the run's posture, who it connects as, what it
# targets, which inventory, how it unlocks secrets. Keys absent from the table
# never make it into the reconstruction (they stay in the raw table); that is
# the safe default for options added by future ansible-core versions. Flags
# listed in HEADLINE_FLAGS also appear on the program's line in this order.
#
# Each entry renders its recorded value per kind: FLAG is a boolean switch,
# VALUE a quoted argument (long forms are used even where ansible has short
# ones, to keep the key/flag mapping obvious and the paste unambiguous), JOIN
# joins a list with commas (--tags a,b) and REPEAT repeats the flag once per
# list entry (--inventory a --inventory b).
FLAG, VALUE, JOIN, REPEAT = "flag", "value", "join", "repeat"

ARGS_ORDER = (
    ("module_name", VALUE, "--module-name"),
    ("module_args", VALUE, "--args"),
    ("check", FLAG, "--check"),
    ("diff", FLAG, "--diff"),
    ("become", FLAG, "--become"),
    ("remote_user", VALUE, "--user"),
    ("become_user", VALUE, "--become-user"),
    ("become_method", VALUE, "--become-method"),
    ("private_key_file", VALUE, "--private-key"),
    ("subset", VALUE, "--limit"),
    ("tags", JOIN, "--tags"),
    ("skip_tags", JOIN, "--skip-tags"),
    ("inventory", REPEAT, "--inventory"),
    ("ask_vault_pass", FLAG, "--ask-vault-pass"),
    ("vault_ids", REPEAT, "--vault-id"),
    ("vault_password_files", REPEAT, "--vault-password-file"),
    ("timeout", VALUE, "--timeout"),
    ("forks", VALUE, "--forks"),
    ("syntax", FLAG, "--syntax-check"),
    ("listhosts", FLAG, "--list-hosts"),
    ("listtasks", FLAG, "--list-tasks"),
    ("listtags", FLAG, "--list-tags"),
    ("step", FLAG, "--step"),
    ("one_line", FLAG, "--one-line"),
    ("ask_pass", FLAG, "--ask-pass"),
    ("become_ask_pass", FLAG, "--ask-become-pass"),
    ("ssh_common_args", VALUE, "--ssh-common-args"),
    ("sftp_extra_args", VALUE, "--sftp-extra-args"),
    ("scp_extra_args", VALUE, "--scp-extra-args"),
    ("ssh_extra_args", VALUE, "--ssh-extra-args"),
    ("module_path", VALUE, "--module-path"),
    ("task_timeout", VALUE, "--task-timeout"),
    ("seconds", VALUE, "--background"),
    ("poll_interval", VALUE, "--poll"),
    ("connection", VALUE, "--connection"),
    ("tree", VALUE, "--tree"),
    ("flush_cache", FLAG, "--flush-cache"),
    ("force_handlers", FLAG, "--force-handlers"),
    ("start_at_task", VALUE, "--start-at-task"),
)

# Line packing for the reconstructed command: flag groups share a line up to
# LINE_BUDGET characters; a group holding a value longer than LONG_VALUE is
# placed on a line of its own.
LINE_BUDGET = 76
LONG_VALUE = 26

# Flags describing the posture of a run -- dry-run, diffing, escalating, and
# the two speed knobs -- always sit next to the program instead of being
# packed: they are short, and they are what a reader looks for first.
# (-v verbosity is matched by _is_headline; it is the one flag whose text
# depends on its value. --timeout and --forks carry short numeric values.)
HEADLINE_FLAGS = frozenset({"--check", "--diff", "--become", "--timeout", "--forks"})
_VERBOSITY_FLAG = re.compile(r"^-v+$")


def _as_list(value):
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return [str(value)]


def _display(value):
    if isinstance(value, (list, tuple)):
        return ", ".join(_as_list(value))
    return str(value)


def _contains_sentinel(value):
    """True when a recorded value is, or holds, ara's ignore sentinel.

    The callback replaces an ignored argument with a scalar sentinel; the
    containment check keeps lists safe against hand-posted data too.
    """
    return value == IGNORED_ARGUMENT or (isinstance(value, (list, tuple)) and IGNORED_ARGUMENT in value)


def _in_command(key, value, arguments):
    """True when a recorded argument belongs in the reconstructed command.

    Stricter than :func:`is_unsetting`: a value ara was configured to ignore
    is excluded entirely -- without a recorded value no flag can be honestly
    reconstructed, and the sentinel must never be quoted into a copyable
    command. The raw table badges those rows instead.
    """
    if _contains_sentinel(value):
        return False
    return not is_unsetting(key, value, arguments)


def is_unsetting(key, value, arguments):
    """True when a recorded argument describes nothing about the run."""
    if value is None or value is False:
        return True
    if isinstance(value, (str, list, tuple, dict)) and len(value) == 0:
        return True
    if _contains_sentinel(value):
        # Not unset: something was typed, ara just was told not to keep it.
        return False
    parent = DEPENDS_ON.get(key)
    if parent is not None and not arguments.get(parent):
        return True
    if key == "inventory" and _as_list(value) == ["/etc/ansible/hosts"]:
        return True
    if key == "connection" and value in ("smart", "ssh"):
        # ansible's own default transport -- ssh on current ansible-core,
        # smart on older ones; a typed value equal to the default says nothing.
        return True
    if key == "timeout" and arguments.get("module_name") and value == 10:
        # Legacy `ansible` built-in default (recent versions record None);
        # `ansible-playbook` defaults to None (falsy above).
        return True
    default = BUILTIN_DEFAULTS.get(key)
    if default is not None:
        if isinstance(default, list):
            if _as_list(value) == [str(item) for item in default]:
                return True
        elif value == default:
            return True
    if key == "poll_interval":
        # --poll 0 (fire-and-forget) is never the built-in 15 and changes how
        # the run behaved; only the default above is unset.
        return False
    if isinstance(value, int) and not isinstance(value, bool) and value == 0:
        # Any remaining numeric option at 0 (--background, --task-timeout)
        # means "off".
        return True
    return False


def _command_groups(playbook, arguments):
    """Yield (flag, value) groups of the invocation in ARGS_ORDER order.

    ``flag`` is None for positional arguments, which always read best on a
    line of their own. ``extra_vars`` and positional arguments are handled
    after the table: one -e per pair, and the playbook path last. The
    ara_playbook_* variables follow the user's own extra-vars: their recorded
    values are all the callback kept of them, and replaying them as -e pairs
    reproduces the same name and labels.
    """
    groups = []

    def add(flag, value=None):
        groups.append((flag, value))

    verbosity = arguments.get("verbosity") or 0
    if verbosity and _in_command("verbosity", verbosity, arguments):
        add("-" + "v" * int(verbosity))
    for key, kind, option in ARGS_ORDER:
        value = arguments.get(key)
        if not _in_command(key, value, arguments):
            continue
        if kind == FLAG:
            add(option)
        elif kind == VALUE:
            add(option, shlex.quote(_display(value)))
        elif kind == JOIN:
            add(option, shlex.quote(",".join(_as_list(value))))
        elif kind == REPEAT:
            for item in _as_list(value):
                add(option, shlex.quote(item))
    extra_vars = arguments.get("extra_vars")
    if _in_command("extra_vars", extra_vars, arguments):
        for extra_var in _as_list(extra_vars):
            add("-e", shlex.quote(extra_var))
    # ara_playbook_name and ara_playbook_labels are regular ansible variables
    # (typically passed with -e) whose contents ara does not keep when
    # extra_vars is ignored; the playbook row is what survived, so replay it.
    name = playbook.get("name")
    if name:
        add("-e", "ara_playbook_name=%s" % shlex.quote(str(name)))
    labels = [str(label.get("name")) for label in playbook.get("labels") or [] if label.get("name")]
    if labels:
        add("-e", "ara_playbook_labels=%s" % shlex.quote(",".join(labels)))
    positional = arguments.get("args")
    if _in_command("args", positional, arguments):
        for item in _as_list(positional):
            add(None, shlex.quote(item))
    return groups


def _is_headline(flag):
    return flag is not None and (flag in HEADLINE_FLAGS or _VERBOSITY_FLAG.match(flag))


def _command_lines(playbook, arguments):
    """Reconstruct the invocation as lines of styled tokens.

    Returns a list of lines; each line is a list of {"t": text, "k": kind}
    tokens where kind is a pygments css class in the .codehilite scope (""
    means plain text): "nb" the program, flags plain, "s" values (like quoted
    strings) -- the same palette as the file views' syntax theme.
    """
    program = "ansible" if arguments.get("module_name") else "ansible-playbook"
    lines = [[{"t": program, "k": "nb"}]]

    # The posture flags lead the program on the first line; without them the
    # program would sit alone above a run that was obviously a --check. A
    # headline flag carries its value along (--forks 20) as a group.
    groups = []
    for flag, value in _command_groups(playbook, arguments):
        if flag is not None and _is_headline(flag):
            lines[0].append({"t": flag, "k": ""})
            if value is not None:
                lines[0].append({"t": value, "k": "s"})
        else:
            groups.append((flag, value))

    current, current_size = [], 0

    def flush():
        nonlocal current, current_size
        if current:
            lines.append(current)
            current, current_size = [], 0

    for flag, value in groups:
        group = []
        if flag is not None:
            # flags stay uncolored (plain text), like a real shell would
            # render them; only values carry a pygments token class.
            group.append({"t": flag, "k": ""})
        if value is not None:
            group.append({"t": value, "k": "s"})
        size = sum(len(token["t"]) + 1 for token in group)
        own_line = flag is None or any(len(token["t"]) > LONG_VALUE for token in group)
        if current and (own_line or current_size + size > LINE_BUDGET):
            flush()
        current.extend(group)
        current_size += size
        if own_line:
            flush()
    flush()
    return lines


@register.filter
def cli_arguments(playbook):
    """Format a playbook's recorded invocation for display.

    Takes the serialized playbook: the CLI options carry the command, while
    the recorded name and labels replay as ara_playbook_* extra-vars. Returns
    None when no CLI arguments were recorded so the template can render an
    empty state instead.
    """
    arguments = playbook.get("arguments") if isinstance(playbook, dict) else None
    if not arguments or not isinstance(arguments, dict):
        return None

    rows = []
    unset = 0
    for key in sorted(arguments.keys()):
        value = arguments[key]
        row_unset = is_unsetting(key, value, arguments)
        if row_unset:
            unset += 1
        rows.append(
            {
                "key": key,
                "value": _display(value),
                "unset": row_unset,
                "ignored": _contains_sentinel(value),
            }
        )

    try:
        lines = _command_lines(playbook, arguments)
    except Exception:
        # A reconstruction must never take a page down over an exotic value;
        # the raw table stays available either way.
        lines = None

    return {
        "lines": lines,
        "rows": rows,
        "total": len(arguments),
        "unset": unset,
    }
