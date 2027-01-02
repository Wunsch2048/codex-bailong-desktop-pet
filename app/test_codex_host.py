"""Regression coverage for Codex Store identity leaking into resident processes."""
import ctypes
import os
from pathlib import Path
import sys
import unittest
import uuid
from unittest.mock import Mock, patch

import codex_host as host
from process_launch import launch_own


class DesktopStartTests(unittest.TestCase):
    def test_only_real_codex_package_identity_requires_handoff(self):
        for name, result, expected in (
                ('OpenAI.Codex_2p2nqsd0c76g0', 0, True),
                ('OpenAI.CodexPrimaryRuntime.v26-1221-1159-0_3k8sg7r9htsxt', 0, True),
                ('OpenAI.ChatGPT_2p2nqsd0c76g0', 0, False),
                ('Other.OpenAI.Codex_any', 0, False),
                ('', 15700, False)):
            api = Mock()
            def family(size, buffer):
                buffer.value = name
                return result
            api.GetCurrentPackageFamilyName.side_effect = family
            with self.subTest(name=name), patch.object(sys, 'platform', 'win32'), \
                    patch.dict(os.environ, BAILONG_ISOLATED='0'), \
                    patch.object(ctypes, 'WinDLL', return_value=api, create=True):
                self.assertEqual(host.codex_package(), expected)

    def test_windows_ordinary_start_is_unchanged(self):
        for args in ([], ['--watch-codex'], ['--settings'], ['--from-codex']):
            argv = ['BailongEnhanced.exe', *args]
            with patch.object(host, 'codex_package', return_value=False), patch.object(host, '_desktop_execute') as start:
                self.assertFalse(host.redirect_start(argv))
                self.assertEqual(argv[1:], args)
                start.assert_not_called()

    def test_main_watcher_and_updater_use_exactly_one_desktop_launch(self):
        exe = Path.cwd() / '目录 空格' / 'BailongEnhanced.exe'
        for flags in ([], ['--watch-codex'], ['--from-codex'], ['--settings'], ['--manage'], ['--apply-program-update']):
            with self.subTest(flags=flags), patch.object(host, 'codex_package', return_value=True) as identity, \
                    patch.object(host, '_desktop_execute') as start, patch.object(sys, 'executable', str(exe)), \
                    patch.object(sys, 'frozen', True, create=True), patch.dict(os.environ, BAILONG_DEPLOY_TOKEN=''):
                self.assertTrue(host.redirect_start([str(exe), *flags]))
                start.assert_called_once_with(exe, [host._RELAY, *flags])
                forwarded = [str(exe), *start.call_args.args[1]]
                with self.assertRaises(OSError):
                    host.redirect_start(forwarded)
                identity.return_value = False
                self.assertFalse(host.redirect_start(forwarded))
                self.assertEqual(forwarded, [str(exe), *flags])
                self.assertEqual(start.call_count, 1)

    def test_short_lived_commands_and_isolated_runs_stay_local(self):
        with patch.object(host, '_desktop_execute') as start, patch.dict(os.environ, BAILONG_ISOLATED='1'):
            self.assertFalse(host.redirect_start(['app', '--watch-codex']))
            with patch.object(host, 'codex_package', return_value=True):
                for command in ('--quit', '--codex-compaction-hook', '--smoke-test', '--interaction-probe',
                                '--reset-diagnostics', '--cleanup-storage-migration', '--check-connection'):
                    self.assertFalse(host.redirect_start(['app', command]))
            start.assert_not_called()

    def test_explorer_failure_does_not_fall_back_to_resident_host_child(self):
        with patch.object(host, 'codex_package', return_value=True), \
                patch.object(host, '_desktop_execute', side_effect=OSError('offline')) as start, \
                patch.dict(os.environ, BAILONG_DEPLOY_TOKEN=''), patch('subprocess.Popen') as popen:
            with self.assertRaisesRegex(OSError, 'offline'):
                host.redirect_start(['app', '--watch-codex'])
            start.assert_called_once()
            popen.assert_not_called()

    @unittest.skipUnless(sys.platform == 'win32', 'Windows desktop')
    def test_deployment_uses_new_pid_with_private_one_time_receipt(self):
        import psutil
        exe = Path(sys.executable).with_name('BailongEnhanced.exe').resolve()
        token = uuid.uuid4().hex
        receipt = exe.with_name('.ready-' + token + '.json')
        env = dict(BAILONG_DEPLOY_TOKEN=token, BAILONG_DEPLOY_RECEIPT=str(receipt))
        child = Mock()
        child.pid = os.getpid()
        child.exe.return_value = str(exe)
        child.is_running.side_effect = [True, False]
        def desktop(path, args):
            self.assertEqual(path, exe)
            self.assertNotIn(token, repr(args))
            child.cmdline.return_value = [str(path), *args]
            with patch.object(sys, 'executable', str(exe)), patch.object(host, 'codex_package', return_value=False), \
                    patch.dict(os.environ, BAILONG_DEPLOY_TOKEN='', BAILONG_DEPLOY_RECEIPT=''):
                argv = child.cmdline()[:]
                self.assertFalse(host.redirect_start(argv))
                self.assertEqual(argv, [str(exe)])
                self.assertEqual({k: os.environ[k] for k in env}, env)
                with self.assertRaises(OSError):
                    host.redirect_start(child.cmdline()[:])
        with patch.object(host, 'codex_package', return_value=True), \
                patch.object(host, '_desktop_execute', side_effect=desktop), \
                patch.object(psutil, 'Process', return_value=child), patch('subprocess.Popen') as popen:
            process = launch_own([str(exe)], independent=True, env=env)
            self.assertEqual(process.pid, child.pid)
            self.assertIsNone(process.poll())
            self.assertEqual(process.poll(), 1)
            popen.assert_not_called()

    @unittest.skipUnless(sys.platform == 'win32', 'Windows desktop')
    def test_stale_ticket_wrong_path_and_missing_process_fail_closed(self):
        exe = Path.cwd() / 'BailongEnhanced.exe'
        token = uuid.uuid4().hex
        with patch.object(host, 'codex_package', return_value=False), patch.object(host, '_desktop_execute') as start:
            with self.assertRaises(OSError):
                host.redirect_start([str(exe), host._RELAY, host._TICKET + uuid.uuid4().hex])
            with self.assertRaises(OSError):
                host.launch_deployed(exe, token, exe.with_name('wrong.json'))
            start.assert_not_called()
            with patch('time.monotonic', side_effect=[1, 15]), self.assertRaisesRegex(OSError, '超时'):
                host.launch_deployed(exe, token, exe.with_name('.ready-' + token + '.json'))
            start.assert_called_once()

    @unittest.skipUnless(sys.platform == 'win32', 'Windows desktop')
    def test_unrelated_or_normal_install_keeps_its_original_launch_contract(self):
        token = uuid.uuid4().hex
        env = dict(BAILONG_DEPLOY_TOKEN=token, BAILONG_DEPLOY_RECEIPT='receipt')
        with patch.object(host, 'codex_package', return_value=False), \
                patch.object(host, 'launch_deployed') as redirect, patch('subprocess.Popen') as popen:
            launch_own(['BailongEnhanced.exe'], independent=True, env=env)
            self.assertEqual(popen.call_args.kwargs['env']['BAILONG_DEPLOY_TOKEN'], token)
            redirect.assert_not_called()
