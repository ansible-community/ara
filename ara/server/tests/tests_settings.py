# Copyright (c) 2026 The ARA Records Ansible authors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

import contextlib
import importlib
import io
import os
import tempfile

from django.db.backends.sqlite3.base import DatabaseWrapper as SQLiteWrapper
from django.test import SimpleTestCase
from ruamel.yaml import YAML

from ara.server import settings as server_settings


@contextlib.contextmanager
def reloaded_settings(**env):
    """Reloads ara.server.settings with ARA_* overrides for a settings module import.

    The environment dynaconf reads is only captured at module import time so testing resolved
    settings requires re-importing the module. Every reload starts from an environment with all
    ARA_* variables removed so results never depend on what the caller's shell or CI happened to
    export, and runs in a throwaway ARA_BASE_DIR so the auto-generated settings file never touches
    the one from the test session. The module is reloaded one last time with the original
    environment so other tests keep seeing pristine settings.
    """
    saved = os.environ.copy()
    with tempfile.TemporaryDirectory(prefix="ara-server-tests-") as base_dir:
        try:
            for key in list(os.environ):
                if key.startswith("ARA_"):
                    del os.environ[key]
            os.environ["ARA_BASE_DIR"] = base_dir
            for key, value in env.items():
                os.environ["ARA_%s" % key.upper()] = str(value)
            with contextlib.redirect_stdout(io.StringIO()):
                importlib.reload(server_settings)
                yield server_settings
        finally:
            os.environ.clear()
            os.environ.update(saved)
            with contextlib.redirect_stdout(io.StringIO()):
                importlib.reload(server_settings)


def generated_settings(module):
    """Returns the settings ara auto-generated in the module's throwaway base dir, parsed and raw."""
    with open(module.DEFAULT_SETTINGS) as settings_file:
        contents = settings_file.read()
    return YAML(typ="safe").load(contents)["default"], contents


class DatabaseOptionsTestCase(SimpleTestCase):
    """The database options ara resolves at import time, which Django passes to the driver."""

    def test_sqlite_gets_immediate_transactions_by_default(self):
        with reloaded_settings() as module:
            self.assertEqual(module.DATABASES["default"]["ENGINE"], "django.db.backends.sqlite3")
            self.assertEqual(module.DATABASES["default"]["OPTIONS"], {"transaction_mode": "IMMEDIATE"})

    def test_provided_transaction_mode_has_priority(self):
        with reloaded_settings(DATABASE_OPTIONS='@json {"transaction_mode": "DEFERRED"}') as module:
            self.assertEqual(module.DATABASES["default"]["OPTIONS"], {"transaction_mode": "DEFERRED"})

    def test_other_options_are_kept_and_the_default_still_applies(self):
        # Options are merged, not replaced: a user who configured only a timeout, like the example
        # in the documentation, keeps it and gains the transaction mode default.
        with reloaded_settings(DATABASE_OPTIONS='@json {"timeout": 0.1}') as module:
            self.assertEqual(module.DATABASES["default"]["OPTIONS"], {"timeout": 0.1, "transaction_mode": "IMMEDIATE"})

    def test_postgresql_options_are_untouched(self):
        # transaction_mode is a sqlite-only option and passing it to another driver would raise.
        with reloaded_settings(
            DATABASE_ENGINE="django.db.backends.postgresql", DATABASE_OPTIONS='@json {"connect_timeout": 5}'
        ) as module:
            self.assertEqual(module.DATABASES["default"]["OPTIONS"], {"connect_timeout": 5})

    def test_mysql_options_are_untouched(self):
        with reloaded_settings(
            DATABASE_ENGINE="django.db.backends.mysql", DATABASE_OPTIONS='@json {"charset": "utf8mb4"}'
        ) as module:
            self.assertEqual(module.DATABASES["default"]["OPTIONS"], {"charset": "utf8mb4"})


class GeneratedSettingsFileTestCase(SimpleTestCase):
    """The default is resolved at runtime and must never leak into the settings file ara writes."""

    def test_transaction_mode_is_not_written_to_the_generated_file(self):
        with reloaded_settings() as module:
            generated, contents = generated_settings(module)
            self.assertEqual(generated["DATABASE_OPTIONS"], {})
            # The generated file is a template users copy into settings.yaml: it documents what ara
            # was *given*, not what it resolved, so the option must not show up anywhere in it.
            self.assertNotIn("transaction_mode", contents)

    def test_generated_file_keeps_provided_options_as_they_are(self):
        with reloaded_settings(DATABASE_OPTIONS='@json {"timeout": 0.1}') as module:
            generated, contents = generated_settings(module)
            self.assertEqual(generated["DATABASE_OPTIONS"], {"timeout": 0.1})
            self.assertNotIn("transaction_mode", contents)


@contextlib.contextmanager
def connected_wrapper(wrapper_class, **env):
    """Opens a throwaway in-memory database with the resolved configuration, yields the wrapper.

    ara injects the option without asking the driver anything about it, so asserting on
    DATABASES only proves ara resolved a dictionary. Handing the configuration to the real
    wrapper proves the driver accepted it, and in-memory databases keep it free of files,
    locks and leftover state.
    """
    with reloaded_settings(**env) as module:
        config = dict(module.DATABASES["default"], NAME=":memory:")
        wrapper = wrapper_class(config, "default")
        connection = wrapper.get_new_connection(wrapper.get_connection_params())
        try:
            yield wrapper
        finally:
            connection.close()


class DatabaseWrapperTestCase(SimpleTestCase):
    """What the sqlite wrapper Django ships and ara defaults actually ends up using."""

    def test_django_sqlite_resolves_the_mode(self):
        with connected_wrapper(SQLiteWrapper) as wrapper:
            self.assertEqual(wrapper.transaction_mode, "IMMEDIATE")

    def test_provided_mode_reaches_the_connection(self):
        with connected_wrapper(
            SQLiteWrapper, DATABASE_OPTIONS='@json {"transaction_mode": "DEFERRED"}'
        ) as wrapper:
            self.assertEqual(wrapper.transaction_mode, "DEFERRED")
