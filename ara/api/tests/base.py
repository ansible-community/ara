# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""
One rich synthetic playbook recording, shared by the api, cli and ui test suites.

The recording imitates what the ``ara_default`` callback posts for a mid sized run of
``site.yml``: a playbook with four plays, fourteen tasks across four of the seven recorded
files, seven hosts
(with facts), file contents, records, labels, and thirty results covering every status
combination ara can store and report.

It exists so the ui smoke suite, the templatetag tests and the prometheus exporter count test
all assert against **the same recording**. One
recording means one set of numbers to reason about, and a schema break that quietly moves a row
between statuses has to move it in every one of those tests at once.

Usage::

    from ara.api.tests import base


    class PlaybookViewTest(base.RecordedPlaybookTestCase):
        def test_playbook_page(self):
            response = self.client.get(reverse("ui:playbook", args=[self.playbook.id]))
            ...

    # or, when no test case behaviour is wanted:
    recording = base.build_recording()

The module lives in the api test package, not next to the ui tests that motivated it: it is
built from api factories and returns api models, it knows nothing about views or templates, and
the tests that need it most are api tests too. Keeping the dependency direction ui -> api is
worth more than putting it next to its first consumer.

Status is deliberately unambiguous. ara stores four ``Result.status`` values plus its own
``unknown`` and derives two more when reading (``changed`` for ok+changed, ``ignored`` for
failed+ignore_errors, see ``ara.api.serializers.ResultStatusSerializer.get_status``); the
prometheus exporter reports those seven derived statuses. In this recording every derived status
has a **pairwise distinct** number of results (:data:`EXPECTED_RESULT_COUNTS`), so a consumer
that mixes two statuses up cannot pass a count assertion by accident.

The recording is synthetic in one direction: no single ansible run could have produced it. The
last play is left in the state an interrupted run leaves (play and task ``running``, one result
still at the model default ``unknown``) while the rest of the run shows the state a run that
reached stats leaves (host counters, a failed playbook): one interrupted run never yields both,
because the stats it never reached are exactly what would have written those counters. Every
derivation the recording does imitate (task status from results, host counters from outcomes,
the read time status derivation) is the real one and is asserted in ``tests_base.py``.

What the recording guarantees, and therefore what tests may rely on:

* every result has exactly one host and one task, and each task's ``status`` is derived from its
  results the way the callback derives it: one failed or unreachable result that was not ignored
  fails the task, ignored failures and skipped results never do.
* a task whose every result failed with ``ignore_errors`` stays ``completed``: a task whose
  failures were ignored must never be reported as a failed task.
* per-host counters follow ansible's own counting rules (:func:`expected_host_stats`). Note that
  a host's ``ok`` counter counts more than ``status=ok`` results: changed ones are included, and
  so are the failures whose errors were ignored.
* unreachable results feed only the host ``unreachable`` counter, and ``unknown`` results feed
  no counter at all.
* timestamps nest the way a run's nest: a result inside its task, a task inside its play, plays
  one after the other, all of it inside the playbook window. The unfinished play, task and
  result have no ``ended``.
* one task is delegated to localhost (delegation does not move results or counters off the
  inventory host), one task is a loop (nested results inside its content), one task has
  warnings, one has deprecations, one has exceptions, one play and one task are still
  ``running`` with no ``ended``, and one file was withheld by ``ignored_files``.

Keep this module free of api/cli/ui assertions: it is data plus the rules that make the data
coherent, and the invariants it has to satisfy are tested in ``ara/api/tests/tests_base.py``.
"""

import datetime
import uuid
from collections import namedtuple

from django.test import TestCase
from django.utils import timezone

from ara.api.tests import factories, utils

# ---------------------------------------------------------------------------
# Playbook, labels and records
# ---------------------------------------------------------------------------
PLAYBOOK_NAME = "site.yml"
PLAYBOOK_PATH = "/srv/git/ara-demo/site.yml"
PLAYBOOK_USER = "zuul"
PLAYBOOK_CONTROLLER = "runner.example.com"
ANSIBLE_VERSION = "2.18.4"
PYTHON_VERSION = "3.13.5"

# The keys are the CLI options ansible exposes and the callback records. The callback replaces
# anything matching ignored_arguments (extra_vars by default) with the hint below.
IGNORED_ARGUMENT = "Not saved by ARA as configured by 'ignored_arguments'"
PLAYBOOK_ARGUMENTS = {
    "ansible_version": ANSIBLE_VERSION,
    "check": False,
    "connection": "ssh",
    "diff": False,
    "extra_vars": IGNORED_ARGUMENT,
    "forks": 10,
    "inventory": ["/srv/git/ara-demo/inventory"],
    "list_hosts": False,
    "poll": 15,
    "remote_user": PLAYBOOK_USER,
    "roles_path": "/srv/git/ara-demo/roles",
    "subset": ["web"],
    "syntax": False,
    "tags": ["web", "config"],
    "timeout": 10,
    "verbosity": 1,
}

# The first two labels are what ara_label/default_labels produce; the last two are what the
# callback would derive from --tags and --limit were ARA_ARGUMENT_LABELS narrowed to
# tags+subset (its default also derives remote_user and check labels from the playbook
# arguments).
LABELS = ("env:staging", "site:ottawa", "tags:web,config", "subset:web")

# ara_record accepts these value types; the recording covers each one exactly once.
RECORDS = (
    {"key": "pipeline_url", "type": "url", "value": "https://ci.example.com/pipelines/4471"},
    {"key": "release", "type": "text", "value": "2.4.1"},
    {"key": "web_group", "type": "list", "value": ["web01", "web02", "web03"]},
    {"key": "capacity", "type": "dict", "value": {"web": 3, "db": 1}},
    {
        "key": "endpoints",
        "type": "json",
        "value": {"api": "https://api.example.com/v1", "healthz": "/healthz", "port": 8443},
    },
)

# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
PLAYBOOK_FILE = PLAYBOOK_PATH
WEB_TASKS_FILE = "/srv/git/ara-demo/roles/web/tasks/main.yml"
WEB_HANDLERS_FILE = "/srv/git/ara-demo/roles/web/handlers/main.yml"
WEB_TEMPLATE_FILE = "/srv/git/ara-demo/roles/web/templates/nginx.conf.j2"
DB_TASKS_FILE = "/srv/git/ara-demo/roles/db/tasks/main.yml"
GROUP_VARS_FILE = "/srv/git/ara-demo/group_vars/all.yml"
# The callback refuses to read files matching ignored_files (the ansible local tmpdir by
# default) and records the hint below as their content instead. No task is defined in it: it is
# here so views and filters have a withheld file to render.
IGNORED_FILE = "/home/zuul/.ansible/tmp/ansible-tmp-1731704481.16-2291-1963947343/source"
IGNORED_FILE_CONTENT = "Not saved by ARA as configured by 'ignored_files'"

SITE_YML = """---
- name: Gather facts
  hosts: all
  gather_facts: true

  tasks:
    - name: Gather facts
      ansible.builtin.setup:
        gather_subset:
          - "!all"
          - "!min"
          - network
          - hardware

- name: Configure web tier
  hosts: web
  vars_files:
    - group_vars/all.yml
  roles:
    - role: web

- name: Database and validation
  hosts: db
  roles:
    - role: db

- name: Decommission legacy hosts
  hosts: db
  any_errors_fatal: true

  tasks:
    - name: Drain the node
      ansible.builtin.command:
        cmd: /usr/local/bin/drain-node.sh --wait 300
      changed_when: false
"""

WEB_TASKS_YML = """---
- name: Install nginx
  ansible.builtin.package:
    name: "{{ item }}"
    state: present
  loop:
    - nginx
    - nginx-mod-http-brotli
  tags:
    - web

- name: Deploy nginx configuration
  ansible.builtin.template:
    src: nginx.conf.j2
    dest: /etc/nginx/nginx.conf
    owner: root
    group: root
    mode: "0644"
    backup: true
    validate: nginx -t -c %s
  notify: Reload nginx
  tags:
    - web
    - config

- name: Verify the site responds
  ansible.builtin.uri:
    url: "https://{{ inventory_hostname }}:8443/healthz"
    status_code: 200
    timeout: 5
  ignore_errors: true
  tags:
    - verify

- name: Deploy beta virtual host
  ansible.builtin.template:
    src: beta-vhost.conf.j2
    dest: /etc/nginx/conf.d/beta.conf
  when: release_channel | default('stable') == 'beta'
  tags:
    - web
    - beta

- name: Register the node in dns
  community.general.nsupdate:
    record: "{{ inventory_hostname }}.example.com"
    value: "{{ ansible_default_ipv4.address }}"
    zone: example.com
    server: ns1.example.com
    type: A
  delegate_to: localhost
  tags:
    - dns
"""

WEB_HANDLERS_YML = """---
- name: Reload nginx
  ansible.builtin.service:
    name: nginx
    state: reloaded
"""

WEB_TEMPLATE_J2 = """user nginx;
worker_processes {{ ansible_processor_nproc }};

events {
    worker_connections {{ web_worker_connections }};
}

http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;

    server {
        listen 8443 ssl;
        server_name {{ inventory_hostname }}.example.com;

        location /healthz {
            return 200 "ok\\n";
        }
    }
}
"""

DB_TASKS_YML = """---
- name: Apply migrations
  ansible.builtin.command:
    cmd: /srv/www/venv/bin/manage.py migrate --noinput
    chdir: /srv/www
  become_user: www
  tags:
    - db

- name: Seed the database
  ansible.builtin.script:
    cmd: files/seed.sql
  args:
    executable: /usr/bin/psql
  tags:
    - db

- name: Rebuild indexes
  ansible.builtin.command:
    cmd: reindexdb --all
  become_user: postgres
  tags:
    - db

- name: Check replication
  ansible.builtin.command:
    cmd: psql -c "SELECT pg_is_in_recovery()"
  become_user: postgres
  ignore_errors: true
  tags:
    - db

- name: Rotate secrets
  ansible.builtin.command:
    cmd: /srv/www/venv/bin/manage.py rotate-secret-key
  when: rotate_secrets | default(false) | bool
  tags:
    - secrets

- name: Expand the data volume
  community.general.lvg:
    vg: vg-data
    pvs: /dev/sdb1
    pvresize: true
  when: db_data_volume_expand | default(false) | bool
  tags:
    - storage
"""

GROUP_VARS_YML = """---
# Shared defaults for the demo deployment.
web_worker_connections: 1024
release_channel: stable
rotate_secrets: false
db_data_volume_expand: false
ntp_servers:
  - time1.example.com
  - time2.example.com
"""

# (path, contents) pairs. The playbook itself is a file like any other. Task linenos are looked
# up in these contents, so every task anchor has to match exactly one line of its file.
FILES = (
    (PLAYBOOK_FILE, SITE_YML),
    (WEB_TASKS_FILE, WEB_TASKS_YML),
    (WEB_HANDLERS_FILE, WEB_HANDLERS_YML),
    (WEB_TEMPLATE_FILE, WEB_TEMPLATE_J2),
    (DB_TASKS_FILE, DB_TASKS_YML),
    (GROUP_VARS_FILE, GROUP_VARS_YML),
    (IGNORED_FILE, IGNORED_FILE_CONTENT),
)

# ---------------------------------------------------------------------------
# Hosts and facts
# ---------------------------------------------------------------------------
# Facts are what the callback would have saved: ansible_env is replaced by the hint below
# because it is in ignored_facts by default. Hosts that were never reached have no facts, web03
# has a deliberately short set so that views, filters and templatetags have to cope with missing
# keys, and localhost only ever shows up as a delegation target.
IGNORED_FACTS_HINT = "Not saved by ARA as configured by 'ignored_facts'"
HOST_NAMES = ("web01", "web02", "web03", "db01", "legacy01", "legacy02", "localhost")


def _full_facts(name, address, distribution, version, kernel, processors, memtotal):
    prefix = ".".join(address.split(".")[:3])
    return {
        "ansible_date_time": {"date": "2026-11-14", "time": "14:22:07", "tz": "EST"},
        "ansible_default_ipv4": {
            "address": address,
            "broadcast": "%s.255" % prefix,
            "gateway": "%s.1" % prefix,
            "interface": "enp1s0",
            "macaddress": "52:54:00:0a:00:%s" % name[-2:].upper(),
            "mtu": 1500,
            "netmask": "255.255.255.0",
            "type": "ether",
        },
        "ansible_dns": {"nameservers": ["192.168.1.1", "8.8.8.8"], "search": ["example.com"]},
        "ansible_distribution": distribution,
        "ansible_distribution_version": version,
        "ansible_env": IGNORED_FACTS_HINT,
        "ansible_fqdn": "%s.example.com" % name,
        "ansible_hostname": name,
        "ansible_interfaces": ["lo", "enp1s0"],
        "ansible_kernel": kernel,
        "ansible_loadavg": {"1m": 42752, "15m": 40960, "5m": 41984},
        "ansible_memory_mb": {
            "real": {"total": memtotal, "used": int(memtotal * 0.4)},
            "swap": {"cached": 0, "total": 0},
        },
        # size_available is part of what ansible reports for a mount and the ui subtracts it
        # from size_total to draw the disk usage bar.
        "ansible_mounts": [
            {
                "device": "/dev/nvme0n1p2",
                "fstype": "xfs",
                "mount": "/",
                "options": "rw,seclabel",
                "size_available": 421680627712,
                "size_total": 512110190592,
            },
            {
                "device": "/dev/nvme0n1p1",
                "fstype": "vfat",
                "mount": "/boot/efi",
                "options": "rw",
                "size_available": 670433280,
                "size_total": 671088640,
            },
            # A mount whose statvfs failed, a stale nfs handle for instance, is reported with its
            # device and its path but with no size at all, and the usage bar of the host report has
            # to skip such a mount instead of reaching for a size that is not there.
            {
                "device": "nfs.example.com:/backup",
                "fstype": "nfs4",
                "mount": "/mnt/backup",
                "options": "rw",
            },
        ],
        "ansible_processor": ["0", "0", "AMD EPYC 9654 96-Core Processor"],
        "ansible_processor_cores": processors,
        "ansible_processor_nproc": processors,
        "ansible_python": {"version": {"major": 3, "micro": 5, "minor": 13, "version_string": "3.13.5"}},
        "ansible_selinux": {"config_mode": "enforcing", "mode": "enforcing", "status": "enabled"},
        "ansible_uptime_seconds": 1862341,
        "ansible_user_id": PLAYBOOK_USER,
        "ansible_user_shell": "/bin/bash",
        "ansible_virtualization_role": "guest",
        "ansible_virtualization_type": "kvm",
    }


HOST_FACTS = {
    "web01": _full_facts("web01", "192.168.1.21", "Fedora", "41", "6.12.117-200.fc41.x86_64", 8, 15891),
    "web02": _full_facts("web02", "192.168.1.22", "Rocky", "9.5", "5.14.0-503.15.1.el9_5.x86_64", 8, 15891),
    "web03": {
        "ansible_distribution": "Debian",
        "ansible_distribution_version": "13",
        "ansible_env": IGNORED_FACTS_HINT,
        "ansible_fqdn": "web03.example.com",
        "ansible_hostname": "web03",
    },
    "db01": _full_facts("db01", "192.168.1.31", "Debian", "13", "6.12.117+deb13-amd64", 16, 64128),
    "legacy01": {},
    "legacy02": {},
    "localhost": {},
}

# ---------------------------------------------------------------------------
# Outcomes
# ---------------------------------------------------------------------------
Outcome = namedtuple("Outcome", "status changed ignore_errors")

OK = Outcome("ok", False, False)
CHANGED = Outcome("ok", True, False)
FAILED = Outcome("failed", False, False)
IGNORED = Outcome("failed", False, True)
SKIPPED = Outcome("skipped", False, False)
UNREACHABLE = Outcome("unreachable", False, False)
UNKNOWN = Outcome("unknown", False, False)
ALL_OUTCOMES = (OK, CHANGED, FAILED, IGNORED, SKIPPED, UNREACHABLE, UNKNOWN)


def derived_status(outcome):
    """
    The status ara reports for an outcome, after the read time derivation.

    Mirror of ``ara.api.serializers.ResultStatusSerializer.get_status``; tests_base.py asserts
    the mirror and the serializer cannot drift apart.
    """
    if outcome.status == "ok" and outcome.changed:
        return "changed"
    if outcome.status == "failed" and outcome.ignore_errors:
        return "ignored"
    return outcome.status


DERIVED_STATUSES = tuple(derived_status(outcome) for outcome in ALL_OUTCOMES)

# Failure messages and traces, keyed by task name: what the module reported when it failed.
TASK_FAILURES = {
    "Apply migrations": "non-zero return code",
    "Seed the database": "psql: fatal error while reading seed.sql",
    "Rebuild indexes": 'reindexdb: error: could not reindex database "www": some indexes could not be reindexed',
    "Check replication": 'connection to server at "db02.example.com" failed: Connection refused',
    "Verify the site responds": "Status code was 503 and not [200]: HTTP Error 503: Service Unavailable",
}
SEED_EXCEPTION = (
    'Traceback (most recent call last):\n  File "/usr/bin/psql", line 4, in <module>\n'
    '    sys.exit(main())\npsycopg2.errors.UndefinedTable: relation "django_migrations" does not exist\n'
)
UNREACHABLE_MESSAGE = (
    "Failed to connect to the host via ssh: ssh: Could not resolve hostname "
    "%s.example.com: Name or service not known"
)


def result_status(result):
    """Derived status of a stored ``Result`` row."""
    return derived_status(Outcome(result.status, result.changed, result.ignore_errors))


# How long a result with this outcome took, so started/ended look like a real run.
DURATION = {
    OK: 1.5,
    CHANGED: 2.5,
    FAILED: 3.0,
    IGNORED: 0.75,
    SKIPPED: 0.05,
    UNREACHABLE: 10.0,
    UNKNOWN: 0.0,
}

# ---------------------------------------------------------------------------
# The recording: plays, tasks and the outcome of every task on every host
# ---------------------------------------------------------------------------
# A task lists the hosts it produced a result for, and that is not always every host of the
# play: a handler only reports for the hosts that notified it. The last play is the synthetic
# interrupted half of the recording (see the module docstring): its only task has a single
# result that never got an outcome.
#
#   name           task name, has to appear exactly once in the task's file
#   action         ansible module name
#   path           file the task is defined in, must be one of FILES
#   at             line anchor used to look the task lineno up in that file's contents
#   tags/handler   as ansible reports them
#   status         task status, derived from the results when omitted (see task_status)
#   warnings/deprecations/exceptions  as the callback posts them
#   looped         items, so content carries nested results
#   delegate       delegated_to for every result of the task
#   skip_reason    reported by skipped results
#   results        (host, outcome) pairs
PLAYS = (
    {
        "name": "Gather facts",
        "status": "completed",
        "tasks": (
            {
                "name": "Gather facts",
                "action": "setup",
                "path": PLAYBOOK_FILE,
                "at": "ansible.builtin.setup:",
                "tags": [],
                "results": (
                    ("web01", OK),
                    ("web02", OK),
                    ("web03", OK),
                    ("db01", OK),
                    # The two legacy hosts are gone from dns: the callback never got a result,
                    # only an unreachable, and no facts were ever recorded for them.
                    ("legacy01", UNREACHABLE),
                    ("legacy02", UNREACHABLE),
                ),
            },
        ),
    },
    {
        "name": "Configure web tier",
        "status": "completed",
        "tasks": (
            {
                "name": "Install nginx",
                "action": "package",
                "path": WEB_TASKS_FILE,
                "at": "name: Install nginx",
                "tags": ["web"],
                # A loop: content carries one nested result per item, which is what the ui
                # nested results partial renders.
                "looped": ["nginx", "nginx-mod-http-brotli"],
                "results": (("web01", CHANGED), ("web02", CHANGED), ("web03", CHANGED)),
            },
            {
                "name": "Deploy nginx configuration",
                "action": "template",
                "path": WEB_TASKS_FILE,
                "at": "name: Deploy nginx configuration",
                "tags": ["web", "config"],
                "warnings": ["two undetermined variables were used as bare variables and converted to strings"],
                "results": (("web01", CHANGED), ("web02", CHANGED), ("web03", CHANGED)),
            },
            {
                "name": "Reload nginx",
                "action": "service",
                "path": WEB_HANDLERS_FILE,
                "at": "name: Reload nginx",
                "tags": ["web"],
                "handler": True,
                # Only web01 and web02 notified the handler, so web03 has no result for it.
                "results": (("web01", CHANGED), ("web02", CHANGED)),
            },
            {
                "name": "Verify the site responds",
                "action": "uri",
                "path": WEB_TASKS_FILE,
                "at": "name: Verify the site responds",
                "tags": ["verify"],
                # Every result failed and every failure was ignored: the task stays completed.
                "results": (("web01", IGNORED), ("web02", IGNORED), ("web03", IGNORED)),
            },
            {
                "name": "Deploy beta virtual host",
                "action": "template",
                "path": WEB_TASKS_FILE,
                "at": "name: Deploy beta virtual host",
                "tags": ["web", "beta"],
                "skip_reason": "evaluated because release_channel is not beta",
                "results": (("web01", SKIPPED), ("web02", SKIPPED), ("web03", SKIPPED)),
            },
            {
                "name": "Register the node in dns",
                "action": "nsupdate",
                "path": WEB_TASKS_FILE,
                "at": "name: Register the node in dns",
                "tags": ["dns"],
                "delegate": "localhost",
                "results": (("web01", OK), ("web02", OK), ("web03", OK)),
            },
        ),
    },
    {
        "name": "Database and validation",
        "status": "completed",
        "tasks": (
            {
                "name": "Apply migrations",
                "action": "command",
                "path": DB_TASKS_FILE,
                "at": "name: Apply migrations",
                "tags": ["db"],
                "deprecations": [
                    {
                        "collection_name": "community.general",
                        "msg": "Passing 'chdir' to 'ansible.builtin.command' is deprecated",
                        "mode": "all",
                        "version": "2.19",
                    }
                ],
                "results": (("db01", FAILED),),
            },
            {
                "name": "Seed the database",
                "action": "script",
                "path": DB_TASKS_FILE,
                "at": "name: Seed the database",
                "tags": ["db"],
                "exceptions": [SEED_EXCEPTION],
                "results": (("db01", FAILED),),
            },
            {
                "name": "Rebuild indexes",
                "action": "command",
                "path": DB_TASKS_FILE,
                "at": "name: Rebuild indexes",
                "tags": ["db"],
                "results": (("db01", FAILED),),
            },
            {
                "name": "Check replication",
                "action": "command",
                "path": DB_TASKS_FILE,
                "at": "name: Check replication",
                "tags": ["db"],
                # Failed, ignored, and the only failing task of its play that does not fail the
                # task or the host.
                "results": (("db01", IGNORED),),
            },
            {
                "name": "Rotate secrets",
                "action": "command",
                "path": DB_TASKS_FILE,
                "at": "name: Rotate secrets",
                "tags": ["secrets"],
                "skip_reason": "evaluated because rotate_secrets is false",
                "results": (("db01", SKIPPED),),
            },
            {
                "name": "Expand the data volume",
                "action": "lvg",
                "path": DB_TASKS_FILE,
                "at": "name: Expand the data volume",
                "tags": ["storage"],
                "skip_reason": "evaluated because db_data_volume_expand is false",
                "results": (("db01", SKIPPED),),
            },
        ),
    },
    {
        "name": "Decommission legacy hosts",
        # The synthetic interrupted half of the recording: the play and its only task never
        # ended and the single result has ara's default status because no outcome ever arrived.
        # Everything before it, including the playbook's own failure and the host counters, is
        # stats-time state a run interrupted here would never have reached (module docstring).
        "status": "running",
        "tasks": (
            {
                "name": "Drain the node",
                "action": "command",
                "path": PLAYBOOK_FILE,
                "at": "name: Drain the node",
                "tags": [],
                "status": "running",
                "results": (("db01", UNKNOWN),),
            },
        ),
    },
)


# ---------------------------------------------------------------------------
# Expected shape
# ---------------------------------------------------------------------------
# Hand written on purpose. A test that compared the database against numbers derived from the
# same data would still pass if the recording lost a row, and the pairwise distinct result
# counts per status are what makes a count assertion able to catch mixed up statuses.
EXPECTED_ITEM_COUNTS = {
    "plays": 4,
    "tasks": 14,
    "hosts": 7,
    "files": 7,
    "file_contents": 7,
    "records": 5,
    "labels": 4,
    "results": 30,
}
EXPECTED_RESULT_COUNTS = {
    "ok": 7,
    "changed": 8,
    "failed": 3,
    "ignored": 4,
    "skipped": 5,
    "unreachable": 2,
    "unknown": 1,
}
EXPECTED_TASK_STATUS_COUNTS = {"completed": 9, "failed": 4, "running": 1}
EXPECTED_PLAY_STATUS_COUNTS = {"completed": 3, "running": 1}
# Counters as ara stores them on Host. Read them together with
# :func:`expected_host_stats`: ``ok`` counts every success, changed ones included, and the
# failures whose errors were ignored too; ``failed`` counts only failures that were not ignored;
# ``unreachable`` comes from ansible's dark; the unknown result feeds nothing.
EXPECTED_HOST_STATS = {
    "web01": {"changed": 3, "failed": 0, "ok": 6, "skipped": 1, "unreachable": 0},
    "web02": {"changed": 3, "failed": 0, "ok": 6, "skipped": 1, "unreachable": 0},
    "web03": {"changed": 2, "failed": 0, "ok": 5, "skipped": 1, "unreachable": 0},
    "db01": {"changed": 0, "failed": 3, "ok": 2, "skipped": 2, "unreachable": 0},
    "legacy01": {"changed": 0, "failed": 0, "ok": 0, "skipped": 0, "unreachable": 1},
    "legacy02": {"changed": 0, "failed": 0, "ok": 0, "skipped": 0, "unreachable": 1},
    "localhost": {"changed": 0, "failed": 0, "ok": 0, "skipped": 0, "unreachable": 0},
}


# ---------------------------------------------------------------------------
# Rules that make the data coherent
# ---------------------------------------------------------------------------
def file_contents(path):
    """Contents recorded for a file, or None when the path was never recorded."""
    for file_path, contents in FILES:
        if file_path == path:
            return contents
    return None


def line_number(path, needle):
    """
    One based line number of ``needle`` in the contents of ``path``.

    Used instead of hardcoded linenos so the recording can never point at a line that does not
    exist: an anchor has to match exactly one line of the file it lives in.
    """
    contents = file_contents(path)
    if contents is None:
        raise ValueError("no recorded file at %s" % path)
    matches = [index for index, line in enumerate(contents.splitlines(), start=1) if needle in line]
    if len(matches) != 1:
        raise ValueError("%r matched %s line(s) in %s, expected exactly 1" % (needle, len(matches), path))
    return matches[0]


def task_status(outcomes, running=False):
    """
    Task status derived from its outcomes, exactly like the callback patches it.

    One failed or unreachable outcome that was not ignored fails the task; ignored failures and
    skipped outcomes never do; a task that never finished is running.
    """
    if running:
        return "running"
    for outcome in outcomes:
        if outcome.status in ("failed", "unreachable") and not outcome.ignore_errors:
            return "failed"
    return "completed"


def expected_host_stats(outcomes):
    """
    Per host counters the recording would have produced for an iterable of outcomes.

    The rules come from ansible's strategy (inline around ``_process_pending_results`` in
    ``ansible/plugins/strategy/__init__.py``), not from ara, and they are subtler than the
    columns look: every ok outcome increments ``ok`` and also ``changed`` when it changed, so
    ``changed`` is a subset of ``ok`` and never a separate bucket. A failure increments
    ``failed``. A failure whose errors were ignored counts as a success: it increments ``ok`` and
    ``ignored`` (and ``changed`` if it changed) but never ``failed``. Skipped increments
    ``skipped``, unreachable increments ansible's ``dark`` (stored as ``unreachable``), and an
    outcome that never arrived increments nothing; an ``ignore_unreachable`` failure gets the
    ignored treatment instead, a combination the recording never produces.

    ara copies ok, changed, failed, skipped and dark onto the Host row and drops ``ignored`` on
    the floor (see ``_load_stats`` in the callback), so ``ignored`` is reported here for tests
    that want to assert on it but is not stored.
    """
    stats = {"changed": 0, "failed": 0, "ignored": 0, "ok": 0, "skipped": 0, "unreachable": 0}
    for outcome in outcomes:
        if outcome.status == "ok":
            stats["ok"] += 1
            if outcome.changed:
                stats["changed"] += 1
        elif outcome.status == "failed":
            if outcome.ignore_errors:
                stats["ok"] += 1
                stats["ignored"] += 1
                if outcome.changed:
                    stats["changed"] += 1
            else:
                stats["failed"] += 1
        elif outcome.status == "skipped":
            stats["skipped"] += 1
        elif outcome.status == "unreachable":
            stats["unreachable"] += 1
    return stats


def expected_result_counts():
    """Number of results per derived status in the recording."""
    counts = dict((status, 0) for status in DERIVED_STATUSES)
    for host, outcome in all_outcomes():
        counts[derived_status(outcome)] += 1
    return counts


def all_outcomes():
    """Every (host, outcome) pair of the recording, in the order it happened."""
    for play in PLAYS:
        for task in play["tasks"]:
            for host, outcome in task["results"]:
                yield host, outcome


def all_tasks():
    """Every (play, task) pair of the recording."""
    for play in PLAYS:
        for task in play["tasks"]:
            yield play, task


def outcomes_for(host):
    """Every outcome the recording produced for one host."""
    for outcome_host, outcome in all_outcomes():
        if outcome_host == host:
            yield outcome


# ---------------------------------------------------------------------------
# Result contents
# ---------------------------------------------------------------------------
def result_content(task, host, outcome):
    """
    A plausible module payload for one result of ``task`` on ``host``.

    Realistic enough to exercise the ui (diffs, nested loop results, facts, traces, withheld
    values) without pretending to be a captured run: the shape follows what the modules post and
    the values are generated from the task and host so every result is distinguishable.
    """
    name = task["name"]
    action = task["action"]

    if outcome is UNREACHABLE:
        return {"changed": False, "connection": False, "msg": UNREACHABLE_MESSAGE % host, "unreachable": True}
    if outcome is UNKNOWN:
        # ara created the row with its default status because the run never reported an outcome.
        return {}
    if outcome is SKIPPED:
        return {"changed": False, "skip_reason": task.get("skip_reason", "Conditional check failed")}
    if outcome is FAILED:
        content = {"changed": False, "failed": True, "msg": TASK_FAILURES[name], "rc": 1, "stdout": ""}
        content["stderr"] = task["exceptions"][0] if "exceptions" in task else "%s: error\n" % action
        return content
    if outcome is IGNORED:
        content = {"changed": False, "failed": True, "msg": TASK_FAILURES[name]}
        if action == "uri":
            content.update({"connection": "close", "content_type": "text/html", "elapsed": 0.42, "status_code": 503})
        else:
            content.update({"cmd": 'psql -c "SELECT pg_is_in_recovery()"', "rc": 2, "stderr": "", "stdout": ""})
        return content
    if action == "setup":
        facts = dict(HOST_FACTS[host])
        facts["ansible_env"] = IGNORED_FACTS_HINT
        return {"changed": False, "ansible_facts": facts}
    if "looped" in task:
        return {
            "changed": outcome.changed,
            "msg": "All items completed",
            "results": [
                {"changed": outcome.changed, "item": item, "label": str(item), "msg": "OK"} for item in task["looped"]
            ],
        }
    if outcome is CHANGED:
        content = {"changed": True}
        if action == "template":
            contents = file_contents(WEB_TEMPLATE_FILE)
            content["backup_file"] = "/etc/nginx/nginx.conf.1045.2026-11-14@14:22:09~"
            content["diff"] = {
                "after": contents.replace("{{ web_worker_connections }}", "1024"),
                "after_header": WEB_TEMPLATE_FILE,
                "before": "user nginx;\nworker_processes auto;\n",
                "before_header": "/etc/nginx/nginx.conf",
            }
            content["gid"] = 0
            content["group"] = 0
            content["md5sum"] = "9f2c0eb0d4be1cbd1a0d41153c99b3f1"
            content["mode"] = "0644"
            content["owner"] = "root"
            content["size"] = len(contents)
            content["uid"] = 0
        elif action == "service":
            content["name"] = "nginx"
            content["state"] = "reloaded"
            content["status"] = {"changed": True}
        else:
            content["msg"] = "changed"
        return content
    if action == "nsupdate":
        return {"changed": False, "msg": "record %s.example.com already exists" % host}
    return {"changed": False, "msg": "OK"}


# ---------------------------------------------------------------------------
# Building it
# ---------------------------------------------------------------------------
class Recording:
    """Every row :func:`build_recording` created, indexed by name for assertions."""

    def __init__(self, playbook, plays, tasks, hosts, files, file_contents, records, labels, results):
        self.playbook = playbook
        self.plays = plays
        self.tasks = tasks
        self.hosts = hosts
        self.files = files
        self.file_contents = file_contents
        self.records = records
        self.labels = labels
        self.results = results

    def play(self, name):
        return self.plays[name]

    def task(self, name):
        return self.tasks[name]

    def host(self, name):
        return self.hosts[name]

    def file(self, path):
        return self.files[path]

    def result(self, task, host):
        """The single result of ``task`` (name) on ``host`` (name)."""
        matches = [r for r in self.results if r.task.name == task and r.host.name == host]
        if len(matches) != 1:
            raise ValueError("expected exactly one result for %s on %s, found %s" % (task, host, len(matches)))
        return matches[0]

    def results_for(self, task=None, host=None, status=None):
        """Results of ``task`` (name), on ``host`` (name), with a derived ``status``."""
        results = self.results
        if task is not None:
            results = [r for r in results if r.task.name == task]
        if host is not None:
            results = [r for r in results if r.host.name == host]
        if status is not None:
            results = [r for r in results if result_status(r) == status]
        return results


class _Timeline:
    """Hands out increasing timestamps so started and ended look like an actual run."""

    def __init__(self, start):
        self.cursor = start

    def advance(self, seconds):
        self.cursor = self.cursor + datetime.timedelta(seconds=seconds)
        return self.cursor


def _deterministic_uuid(key):
    """
    A stable uuid derived from a name.

    Random uuids make a failed assertion unreproducible; uuid5 gives the same recording over and
    over without having to thread a seed around.
    """
    return uuid.uuid5(uuid.NAMESPACE_OID, "ara-tests/%s" % key)


def build_recording():
    """
    Create the rich recording and return it as a :class:`Recording`.

    Every row is created through the existing factories with explicit values so nothing depends
    on a factory default drifting. Timestamps come from one :class:`_Timeline` and nest: play
    and task rows get their ``ended`` once the rows they contain are created, so every window
    contains its children. Call it from a test case that rolls its own transaction
    (``django.test.TestCase``, like :class:`RecordedPlaybookTestCase`) or through
    ``django.test.utils.captureOnCommitCallbacks``/a transactional test case.
    """
    clock = _Timeline(timezone.now() - datetime.timedelta(minutes=15))
    playbook_started = clock.cursor

    playbook = factories.PlaybookFactory(
        name=PLAYBOOK_NAME,
        path=PLAYBOOK_PATH,
        status="failed",
        user=PLAYBOOK_USER,
        controller=PLAYBOOK_CONTROLLER,
        ansible_version=ANSIBLE_VERSION,
        python_version=PYTHON_VERSION,
        arguments=utils.compressed_obj(PLAYBOOK_ARGUMENTS),
        started=playbook_started,
    )
    labels = {}
    for label in LABELS:
        label = factories.LabelFactory(name=label)
        playbook.labels.add(label)
        labels[label.name] = label
    records = {}
    for record in RECORDS:
        records[record["key"]] = factories.RecordFactory(
            playbook=playbook,
            key=record["key"],
            type=record["type"],
            value=utils.compressed_obj(record["value"]),
        )

    files = {}
    file_contents = {}
    for path, contents in FILES:
        # FileContent is deduplicated by sha1 across playbooks: the same file contents posted
        # twice is one row, which is why sha1 has to come from the contents themselves.
        content = factories.FileContentFactory(
            contents=utils.compressed_str(contents),
            sha1=utils.sha1(contents),
        )
        file_contents[path] = content
        files[path] = factories.FileFactory(path=path, content=content, playbook=playbook)

    hosts = {}
    for name in HOST_NAMES:
        outcomes = list(outcomes_for(name))
        stats = expected_host_stats(outcomes)
        hosts[name] = factories.HostFactory(
            name=name,
            facts=utils.compressed_obj(HOST_FACTS[name]),
            playbook=playbook,
            changed=stats["changed"],
            failed=stats["failed"],
            ok=stats["ok"],
            skipped=stats["skipped"],
            unreachable=stats["unreachable"],
        )
        factories.LatestHostFactory(name=name, host=hosts[name])

    plays = {}
    tasks = {}
    results = []
    for play_spec in PLAYS:
        play_started = clock.advance(1)
        running_play = play_spec["status"] == "running"
        play = factories.PlayFactory(
            name=play_spec["name"],
            status=play_spec["status"],
            uuid=_deterministic_uuid("play/%s" % play_spec["name"]),
            playbook=playbook,
            started=play_started,
        )
        plays[play_spec["name"]] = play
        for task_spec in play_spec["tasks"]:
            running_task = task_spec.get("status") == "running"
            file = files[task_spec["path"]]
            task = factories.TaskFactory(
                name=task_spec["name"],
                action=task_spec["action"],
                lineno=line_number(task_spec["path"], task_spec["at"]),
                tags=utils.compressed_obj(task_spec.get("tags", [])),
                handler=task_spec.get("handler", False),
                status=task_status([outcome for _, outcome in task_spec["results"]], running=running_task),
                uuid=_deterministic_uuid("task/%s" % task_spec["name"]),
                file=file,
                play=play,
                playbook=playbook,
                started=clock.advance(1),
                warnings=list(task_spec.get("warnings", [])),
                deprecations=list(task_spec.get("deprecations", [])),
                exceptions=list(task_spec.get("exceptions", [])),
            )
            tasks[task_spec["name"]] = task
            for host_name, outcome in task_spec["results"]:
                started = clock.advance(0.5)
                result = factories.ResultFactory(
                    changed=outcome.changed,
                    content=utils.compressed_obj(result_content(task_spec, host_name, outcome)),
                    status=outcome.status,
                    ignore_errors=outcome.ignore_errors,
                    host=hosts[host_name],
                    task=task,
                    play=play,
                    playbook=playbook,
                    started=started,
                    ended=None if outcome is UNKNOWN else clock.advance(DURATION[outcome]),
                )
                if "delegate" in task_spec:
                    result.delegated_to.set([hosts[task_spec["delegate"]]])
                results.append(result)
            # A task closes when its last result did and a play when its last task did, so the
            # windows of the recording nest: nothing ever ends before its own contents do.
            if not running_task:
                task.ended = clock.cursor
                task.save()
        if not running_play:
            play.ended = clock.cursor
            play.save()

    playbook.ended = clock.advance(5)
    playbook.save()

    return Recording(
        playbook=playbook,
        plays=plays,
        tasks=tasks,
        hosts=hosts,
        files=files,
        file_contents=file_contents,
        records=records,
        labels=labels,
        results=results,
    )


class RecordedPlaybookTestCase(TestCase):
    """
    Test case with the rich recording already created.

    Subclasses get ``self.recording`` (a :class:`Recording`) and ``self.playbook``, and inherit
    an isolated database per test like any ``django.test.TestCase``. The class declares no tests
    of its own, so it is never collected on its own.
    """

    def setUp(self):
        super().setUp()
        self.recording = build_recording()
        self.playbook = self.recording.playbook
