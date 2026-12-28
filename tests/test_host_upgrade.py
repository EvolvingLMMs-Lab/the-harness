"""An old running host cannot bypass a new client's execution contract."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import helpers
from harness.host import Host, RemoteError, _same_code, identity, installed_packages, login
from harness.host.server import HostServer
from harness.packages import Packages


class UpgradeTests(unittest.TestCase):
    def old(self, running=True):
        return mock.Mock(state={'version': '0.78.2', 'source': 'old-checkout', 'running': running})

    def test_busy_old_host_rejects_new_work_without_stopping_sessions(self):
        host = self.old()
        with self.assertRaisesRegex(RuntimeError, 'nothing new was started'):
            _same_code(host, mock.Mock())
        host.stop.assert_not_called()
        host.post.assert_not_called()

    def test_read_only_connection_can_still_manage_old_sessions(self):
        host = self.old()
        with mock.patch('harness.host.read_address'), mock.patch('harness.host._reachable', return_value=host):
            self.assertIs(Host.connect(start=False), host)
        host.stop.assert_not_called()

    def test_host_appearing_inside_start_lock_is_also_checked(self):
        host = self.old()
        with mock.patch('harness.host.read_address'), \
                mock.patch('harness.host._reachable', side_effect=[None, host]), \
                mock.patch('harness.host._start_lock', return_value=nullcontext()), \
                mock.patch('harness.host._spawn') as spawn:
            with self.assertRaisesRegex(RuntimeError, 'nothing new was started'):
                Host.connect()
            spawn.assert_not_called()

    def test_idle_old_host_can_be_replaced(self):
        host = self.old(False)
        with mock.patch('harness.host.wait_until', return_value=True):
            self.assertIsNone(_same_code(host, mock.Mock()))
        host.stop.assert_called_once_with()

    def test_failed_shutdown_cannot_start_second_host(self):
        host = self.old(False)
        with mock.patch('harness.host.wait_until', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'no new one was started'):
                _same_code(host, mock.Mock())

    def test_current_host_reused(self):
        host = mock.Mock(state={**identity(), 'running': True})
        self.assertIs(_same_code(host, mock.Mock()), host)
        host.stop.assert_not_called()


class OtherHomeTests(unittest.TestCase):
    """A host that was started with another HARNESS_HOME has the identities and packages of that one."""

    def other(self, running):
        return mock.Mock(state={**identity(), 'home': str(Path(identity()['home']) / 'other'), 'running': running})

    def test_the_host_says_which_home_it_was_started_with(self):
        from harness.paths import home

        self.assertEqual(identity()['home'], str(home()))
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {'HARNESS_HOME': folder}):
            self.assertEqual(identity()['home'], str(Path(folder).resolve()))

    def test_an_idle_host_of_another_home_is_replaced(self):
        host, log = self.other(False), mock.Mock()
        with mock.patch('harness.host.wait_until', return_value=True):
            self.assertIsNone(_same_code(host, log))
        host.stop.assert_called_once_with()
        self.assertIn(host.state['home'], log.call_args.args[0])

    def test_a_busy_host_of_another_home_takes_no_new_work(self):
        host = self.other(True)
        with self.assertRaisesRegex(RuntimeError, 'another HARNESS_HOME.*nothing new was started') as raised:
            _same_code(host, mock.Mock())
        self.assertIn(host.state['home'], str(raised.exception))
        host.stop.assert_not_called()
        host.post.assert_not_called()


class AppOwnerTests(unittest.TestCase):
    app = os.path.realpath("/Applications/The Harness.app/Contents/MacOS/the-harness")
    terminal = "/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal"

    def setUp(self):
        self.host = Host("http://old", "old")
        self.host.state = {**identity(), "running": False, "pid": 123}
        self.fresh = Host("http://new", "new")
        self.enterContext(mock.patch.dict(os.environ, {login.COMMAND_ENV: json.dumps([self.app, "--host"])}))
        self.system = self.enterContext(mock.patch.object(login, "system", return_value="macos"))
        self.caller = self.enterContext(mock.patch.object(login, "responsible_process_path",
                                                          return_value=self.app))
        self.owner = self.enterContext(mock.patch("harness.host.responsible_process_path",
                                                  return_value=self.terminal))
        self.enterContext(mock.patch("harness.host.check_data"))
        self.enterContext(mock.patch("harness.host.read_address"))
        self.enterContext(mock.patch("harness.host._reachable", return_value=self.host))
        self.enterContext(mock.patch("harness.host._start_lock", return_value=nullcontext()))
        self.stop = self.enterContext(mock.patch.object(self.host, "stop"))
        self.spawn = self.enterContext(mock.patch("harness.host._spawn", return_value=self.fresh))
        self.wait = self.enterContext(mock.patch("harness.host.wait_until", return_value=True))

    def test_app_replaces_idle_host_owned_by_another_executable(self):
        self.assertEqual(login.page()["page"], self.fresh.page())
        self.owner.assert_called_once_with(123)
        self.stop.assert_called_once_with()
        self.spawn.assert_called_once()

    def test_same_or_unknown_owner_keeps_the_host(self):
        for owner in (self.app, None):
            with self.subTest(owner=owner):
                self.owner.return_value = owner
                self.assertEqual(login.page()["page"], self.host.page())
        self.stop.assert_not_called()
        self.spawn.assert_not_called()

    def test_busy_host_keeps_its_sessions(self):
        self.host.state["running"] = True
        self.assertEqual(login.page()["page"], self.host.page())
        self.stop.assert_not_called()

    def test_host_that_becomes_busy_before_stop_is_reused(self):
        def became_busy():
            self.host.state["running"] = True
            raise RemoteError("sessions are open")

        self.stop.side_effect = became_busy
        self.assertEqual(login.page()["page"], self.host.page())
        self.stop.assert_called_once_with()
        self.wait.assert_not_called()
        self.spawn.assert_not_called()

    def test_cli_and_other_platforms_do_not_check_the_host_owner(self):
        self.assertIs(Host.connect(), self.host)
        for platform in ("linux", "windows"):
            self.system.return_value = platform
            self.assertEqual(login.page()["page"], self.host.page())
        self.caller.assert_not_called()
        self.owner.assert_not_called()
        self.stop.assert_not_called()

    def test_page_helper_itself_must_run_under_the_app(self):
        for caller in (self.terminal, None):
            self.caller.return_value = caller
            self.assertEqual(login.page()["page"], self.host.page())
        self.owner.assert_not_called()
        self.stop.assert_not_called()

    def test_missing_or_invalid_shell_launcher_keeps_the_host(self):
        for launcher in ("", "invalid JSON", "[]"):
            with self.subTest(launcher=launcher), mock.patch.dict(os.environ, {login.COMMAND_ENV: launcher}):
                self.assertEqual(login.page()["page"], self.host.page())
        self.caller.assert_not_called()
        self.stop.assert_not_called()


class PackageChangeTests(unittest.TestCase):
    """A host loads the packages once: one installed, removed or updated by another process
    (harness install, remove) reaches new conversations through a new host."""

    loaded = ['computer 0.5.14 /cache/packages/computer/0.5.14-a']

    def current(self, running=False, packages=None):
        return mock.Mock(state={**identity(), 'running': running,
                                'packages': self.loaded if packages is None else packages})

    def test_an_idle_host_of_other_packages_is_replaced(self):
        host, log = self.current(), mock.Mock()
        with mock.patch('harness.host.installed_packages', return_value=[]), \
                mock.patch('harness.host.wait_until', return_value=True):
            self.assertIsNone(_same_code(host, log))
        host.stop.assert_called_once_with()
        self.assertIn('restarting the session host', log.call_args.args[0])

    def test_a_busy_host_of_other_packages_goes_on(self):
        host, log = self.current(running=True), mock.Mock()
        with mock.patch('harness.host.installed_packages', return_value=[]):
            self.assertIs(_same_code(host, log), host)
        host.stop.assert_not_called()
        self.assertIn('until its sessions end', log.call_args.args[0])

    def test_a_package_list_that_cannot_be_read_keeps_the_host(self):
        host = self.current()
        with mock.patch('harness.host.installed_packages', side_effect=ValueError('config.toml: bad TOML')):
            self.assertIs(_same_code(host, mock.Mock()), host)
        host.stop.assert_not_called()

    def test_a_host_of_the_installed_packages_is_reused(self):
        host = self.current()
        with mock.patch('harness.host.installed_packages', return_value=list(self.loaded)):
            self.assertIs(_same_code(host, mock.Mock()), host)
        host.stop.assert_not_called()

    def test_the_installed_packages_are_the_users_enabled_ones_in_name_order(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'config.toml').write_text(
                '[packages.installed.workspace]\nversion = "0.2.1"\npath = "/p/workspace"\n\n'
                '[packages.installed.browser]\nversion = "0.5.1"\npath = "/p/browser"\n\n'
                '[packages.installed.game]\nversion = "0.5.1"\npath = "/p/game"\nenabled = false\n',
                encoding='utf-8')
            self.assertEqual(installed_packages(Path(directory)),
                             ['browser 0.5.1 /p/browser', 'workspace 0.2.1 /p/workspace'])

    def test_a_package_the_host_adds_itself_counts_as_loaded_and_a_removal_does_not(self):
        server = SimpleNamespace(loaded=['a 1 /a'], app=SimpleNamespace(directory='.'))
        with mock.patch('harness.host.server.installed_packages', return_value=['a 1 /a', 'b 1 /b']):
            HostServer._packages_changed(server)
        self.assertEqual(server.loaded, ['a 1 /a', 'b 1 /b'])
        for now in (['b 1 /b'], ['a 2 /a2', 'b 1 /b']):
            with mock.patch('harness.host.server.installed_packages', return_value=now):
                HostServer._packages_changed(server)
            self.assertEqual(server.loaded, ['a 1 /a', 'b 1 /b'])

    def test_a_change_of_packages_tells_who_asked(self):
        packages, told = Packages('.'), mock.Mock()
        packages.on_change = told
        with mock.patch('harness.packages.manager.activate') as activate:
            packages.changed()
        activate.assert_called_once_with(packages)
        told.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
