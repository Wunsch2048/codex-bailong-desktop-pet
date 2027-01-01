"""Exercise the actual local orchestrator without launching or stopping any pet."""
import copy,hashlib,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
import build_local as local

class LocalWorkflowTests(unittest.TestCase):
    def test_versioned_material_catalog_preserves_verified_release_urls(self):
        from build_materials import retain_publication_catalog
        from animation_updates import validate_catalog
        from app_updates import UpdateError
        root=Path(__file__).resolve().parent
        catalog=json.loads((root/'app/material_catalog.json').read_text(encoding='utf-8'))
        published=copy.deepcopy(catalog);published['releaseVersion']='1.3.0'
        for name,tier in published['tiers'].items():
            tier.update(url=f'https://github.com/Wunsch2048/codex-bailong-desktop-pet/releases/download/v1.3.0/bailong-desktop-pet-1.3.0-animation-{name}.zip',archiveBytes=1024,archiveSha256='a'*64)
        validate_catalog(published,'1.3.0')
        self.assertEqual(retain_publication_catalog(catalog,published),published)
        self.assertIs(retain_publication_catalog(catalog,dict(catalog,releaseVersion=None)),catalog)
        changed=copy.deepcopy(catalog);changed['tiers']['light']['files'][0]['bytes']+=1
        with self.assertRaises(ValueError):retain_publication_catalog(changed,published)
        unsafe=copy.deepcopy(published);unsafe['tiers']['hd']['url']='https://example.com/assets.zip'
        with self.assertRaises(UpdateError):retain_publication_catalog(catalog,unsafe)

    def test_safe_print_escapes_text_for_legacy_console_encodings(self):
        class AsciiConsole:
            encoding='ascii'
            def __init__(self):self.value=''
            def write(self,text):
                text.encode('ascii')
                self.value+=text
                return len(text)
            def flush(self):pass
        console=AsciiConsole()
        with patch('sys.stdout',console):local.safe_print('构建应用目录')
        self.assertIn(r'\u6784\u5efa',console.value)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        (self.root/'app').mkdir();(self.root/'app/example.py').write_text('answer=42')
        (self.root/'app/tray_host.cs').write_text('// fixed tray source fixture')
        (self.root/'build_tray_host.py').write_text('# tray compiler fixture')
        self.stage=self.root/'release/BailongEnhanced';self.stage.mkdir(parents=True);(self.stage/'BailongEnhanced.exe').write_bytes(b'compiled-placeholder')
        self.proof=dict(version=local.VERSION,executableSha256=local.sha(self.stage/'BailongEnhanced.exe'),tlsRuntime=dict(passed=True,**dict.fromkeys(local.TLS_ACCEPTANCE_FLAGS,True)))
        self.patch=patch.object(local,'ROOT',self.root);self.patch.start()
        receipt=self.root/'本地实装/回归验收/current-regressions.json';receipt.parent.mkdir(parents=True)
        modules=local.expected_tests()
        receipt.write_text(json.dumps(dict(passed=True,scope='full',expectedModules=modules,phase='current',modules=3,tests=3,
            sourceHashes=local.source_hashes(),sourceUnchangedDuringTests=True,installationManifestUnchanged=True,
            records=[dict(module=m,returncode=0,tests=1) for m in modules])),encoding='utf-8')
    def tearDown(self):self.patch.stop();self.tmp.cleanup()
    def test_acceptance_only_allows_a_matching_same_screen_activity_home_move(self):
        home=dict(screen='screen',rx=.2,ry=.3);new=dict(screen='screen',rx=.6,ry=.7)
        before=dict(theme='cyber',wander_home=home,screen_position=home)
        after=dict(before,wander_home=new,screen_position=new)
        self.assertEqual(local.settings_differences(before,after),[])
        self.assertEqual(local.settings_differences(before,dict(after,theme='bailong')),['theme'])
        self.assertIn('wander_home',local.settings_differences(before,dict(before,wander_home=new)))
        self.assertIn('wander_home',local.settings_differences(before,dict(after,wander_home=dict(new,rx=1.5))))

    def test_verified_local_deploy_has_lock_ready_validation_and_no_package_command(self):
        lock=Mock();lock.tryLock.return_value=True
        result=dict(current='new',previous='old',backup='backup',executable='new.exe')
        with patch('PySide6.QtCore.QLockFile',return_value=lock),patch('installer.DATA',self.root/'user-data'),patch('installer.startup_preference',return_value=False),patch('directory_deploy.deploy_directory',return_value=result) as deploy,patch.object(local,'verify_installed',return_value=dict(passed=True)) as verify:
            self.assertEqual(local.install_verified(self.proof,self.stage),0)
        deploy.assert_called_once_with(self.stage,False);verify.assert_called_once_with(result);lock.unlock.assert_called_once()
        report=local.read(self.root/'本地实装/最终验收.json');self.assertEqual(report['regression']['tests'],3)
    def test_existing_same_version_package_does_not_fail_after_deploy(self):
        (self.root/'release'/('old-'+local.VERSION+'.zip')).write_bytes(b'previous')
        lock=Mock();lock.tryLock.return_value=True
        result=dict(current='new',previous='old',backup='backup',executable='new.exe')
        with patch('PySide6.QtCore.QLockFile',return_value=lock),patch('installer.DATA',self.root/'user-data'),patch('installer.startup_preference',return_value=False),patch('directory_deploy.deploy_directory',return_value=result),patch.object(local,'verify_installed',return_value=dict(passed=True)):
            self.assertEqual(local.install_verified(self.proof,self.stage),0)
    def test_targeted_receipt_cannot_authorize_deploy(self):
        path=self.root/'本地实装/回归验收/current-regressions.json';value=local.read(path);value['scope']='targeted';path.write_text(json.dumps(value),encoding='utf8')
        with patch('directory_deploy.deploy_directory') as deploy,self.assertRaises(ValueError):local.install_verified(self.proof,self.stage)
        deploy.assert_not_called()
    def test_unknown_test_module_cannot_write_full_receipt(self):
        import subprocess,sys
        real=Path(__file__).parent
        result=subprocess.run([sys.executable,str(real/'quality_check.py'),'audit-invalid','nonexistent_test_module'],cwd=real,capture_output=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(b'Unknown test modules',result.stdout+result.stderr)
    def test_changed_source_or_lock_collision_prevents_deploy(self):
        (self.root/'app/example.py').write_text('answer=43')
        with patch('directory_deploy.deploy_directory') as deploy,self.assertRaises(ValueError):local.install_verified(self.proof,self.stage)
        deploy.assert_not_called()
    def test_deploy_verified_rejects_changed_executable_before_stop_or_build(self):
        path=self.root/'本地实装/构建验收.json';path.write_text(json.dumps(self.proof))
        (self.stage/'BailongEnhanced.exe').write_bytes(b'changed')
        lock=Mock();lock.tryLock.return_value=True
        with patch('PySide6.QtCore.QLockFile',return_value=lock),patch.object(local,'verify_code'),patch.object(local,'install_verified') as install,patch.object(local.subprocess,'run') as build,self.assertRaises(ValueError):local.main(['--deploy-verified'])
        build.assert_not_called();install.assert_not_called()
    def test_default_build_calls_application_only_and_preserves_verified_handoff(self):
        plan=local.validation_plan(['test_local_workflow'])
        path=self.root/'本地实装/回归验收/current-regressions.json';value=local.read(path)
        local.atomic(path,dict(value,scope='targeted',modules=1,tests=1,records=value['records'][:1]))
        with patch.object(local.subprocess,'run') as run,patch.object(local,'verify_code',return_value=dict(passed=True)),patch.object(local,'verify_tls_runtime',return_value=self.proof['tlsRuntime']) as tls,patch.object(local,'native_matrix',return_value=[]) as native,patch.object(local,'snapshot_source',return_value=self.root/'snapshot'),patch.object(local,'install_verified',return_value=0) as deploy:
            self.assertEqual(local.build_and_deploy(SimpleNamespace(build_only=False,validation=plan)),0)
        tls.assert_not_called();native.assert_not_called()
        command=run.call_args.args[0];self.assertEqual(Path(command[1]).name,'build_release.py');self.assertNotIn('--package',command)
        self.assertEqual(deploy.call_args.args[0]['executableSha256'],local.sha(self.stage/'BailongEnhanced.exe'))
        self.assertFalse(deploy.call_args.args[0]['fullInstallerGenerated'])
        self.assertEqual(deploy.call_args.args[0]['validation']['mode'],'targeted')
    def test_targeted_scope_can_deploy_only_with_the_matching_plan_and_sources(self):
        plan=local.validation_plan(['test_local_workflow'])
        receipt=local.read(self.root/'本地实装/回归验收/current-regressions.json')
        receipt.update(scope='targeted',modules=1,tests=1,records=[dict(module='test_local_workflow',returncode=0,tests=1)])
        self.assertEqual(local.validate_regression(receipt,plan),plan)
        with self.assertRaises(ValueError):local.validate_regression(receipt)
        with self.assertRaises(ValueError):local.validate_regression(receipt,local.validation_plan(['test_release_version']))
        receipt['sourceHashes']={}
        with self.assertRaises(ValueError):local.validate_regression(receipt,plan)
    def test_local_scope_is_explicit_and_full_checks_are_for_release(self):
        with self.assertRaises(ValueError):local.validation_plan([])
        with self.assertRaises(ValueError):local.validation_plan(['unknown'])
        plan=local.validation_plan(['test_local_workflow'])
        self.assertFalse(plan['tls']);self.assertFalse(plan['native'])
        release=local.validation_plan(release=True)
        self.assertEqual(release['modules'],local.expected_tests());self.assertTrue(release['tls']);self.assertTrue(release['native'])
    def test_release_gate_rejects_a_stale_receipt(self):
        with patch.object(local,'validate_regression') as validate:
            local.require_release_regression();validate.assert_called_once()
    def test_full_gate_checks_individual_results_and_guard_flags(self):
        receipt=local.read(self.root/'本地实装/回归验收/current-regressions.json')
        for change in [dict(sourceUnchangedDuringTests=False),dict(installationManifestUnchanged=False),
                       dict(tests=4),dict(records=[]),dict(records=receipt['records'][:1]*3)]:
            with self.assertRaises(ValueError):local.validate_regression(dict(receipt,**change))
        for change in [dict(returncode='timeout'),dict(returncode=False),dict(tests=0),dict(tests=True)]:
            bad=copy.deepcopy(receipt);bad['records'][0].update(change)
            with self.assertRaises(ValueError):local.validate_regression(bad)

    def test_checkpoint_validates_identity_log_and_only_keeps_successes(self):
        import quality_check as qa
        log=self.root/'log';log.write_text('OK')
        row=dict(module='demo',tests=3,returncode=0,logSha256=local.sha(log))
        logs={'demo':log};rows={'demo':row}
        checkpoint=dict(key='candidate',records=rows,checksum=qa.digest(['candidate',rows]))
        self.assertEqual(qa.reusable(checkpoint,'candidate',logs),rows)
        self.assertFalse(qa.reusable(checkpoint,'other',logs))
        row['tests']=9
        self.assertFalse(qa.reusable(checkpoint,'candidate',logs))
        row['tests']=3;log.write_text('changed')
        self.assertFalse(qa.reusable(checkpoint,'candidate',logs))

    def test_uncaught_qt_exception_fails_an_otherwise_green_suite(self):
        import quality_check as qa
        module=self.root/'test_synthetic.py';log=self.root/'log'
        module.write_text("import unittest\nfrom PySide6.QtCore import QObject,Signal\nclass S(QObject): sig=Signal()\n"
                          "class T(unittest.TestCase):\n def test_slot(self):\n  s=S();s.sig.connect(lambda:1/0);s.sig.emit()\n")
        row=qa.run(module,log)
        self.assertEqual(row['tests'],1);self.assertNotEqual(row['returncode'],0)
        self.assertIn('ZeroDivisionError',log.read_text())

    def test_resume_cli_is_explicit(self):
        lock=Mock();lock.tryLock.return_value=True
        with patch('PySide6.QtCore.QLockFile',return_value=lock),patch.object(local.subprocess,'run') as run,patch.object(local,'build_and_deploy',return_value=0):
            local.main(['--build-only','--resume-check','--tests','test_local_workflow'])
        self.assertEqual(run.call_args.args[0][2:],['current','--resume-check','test_local_workflow'])

    def test_resume_retries_failure_preserves_log_and_rejects_changed_guard(self):
        import quality_check as qa
        for name in ('test_one','test_two'):(self.root/'app'/f'{name}.py').write_text('')
        called=[]
        def fake(path,log):
            called.append(path.stem)
            failed=path.stem=='test_two' and called.count('test_two')==1
            log.write_text('failure' if failed else 'success')
            return dict(module=path.stem,returncode=int(failed),tests=1,logSha256=local.sha(log))
        with patch.object(qa,'ROOT',self.root),patch.object(qa,'install_root',return_value=self.root),patch.object(qa,'run',side_effect=fake),patch('builtins.print'):
            args=['current','test_one','test_two']
            self.assertEqual(qa.main(args),1)
            self.assertEqual(qa.main(args+['--resume-check']),0)
            self.assertEqual(len(called),3);self.assertEqual(called[-1],'test_two')
            folder=self.root/'本地实装/回归验收'
            self.assertEqual(next(folder.glob('*failed*.log')).read_text(),'failure')
            (self.root/'installations.json').write_text('{}')
            self.assertEqual(qa.main(args+['--resume-check']),0)
            self.assertEqual(len(called),5)
            self.assertEqual(qa.main(args),0);self.assertEqual(len(called),7)

    def test_module_timeout_is_never_a_success(self):
        import quality_check as qa,subprocess
        process=Mock();process.communicate.side_effect=[subprocess.TimeoutExpired('child',75),(b'BAILONG_TEST_COUNT 2\n',None)]
        process.poll.return_value=None
        with patch('subprocess.Popen',return_value=process),patch('psutil.Process') as owner:
            owner.return_value.children.return_value=[]
            row=qa.run(self.root/'test_fixture.py',self.root/'timeout.log')
        process.kill.assert_called_once()
        self.assertEqual(row['returncode'],'timeout');self.assertFalse(local.valid_result(row))
    def test_local_command_runs_only_declared_modules(self):
        lock=Mock();lock.tryLock.return_value=True
        with patch('PySide6.QtCore.QLockFile',return_value=lock),patch.object(local.subprocess,'run') as run,patch.object(local,'build_and_deploy',return_value=0) as build:
            self.assertEqual(local.main(['--build-only','--tests','test_local_workflow']),0)
        self.assertEqual(run.call_args.args[0][2:],['current','test_local_workflow'])
        self.assertEqual(build.call_args.args[0].validation['mode'],'targeted')
    def test_missing_frozen_tls_proof_cannot_authorize_deploy(self):
        del self.proof['tlsRuntime']
        with patch('directory_deploy.deploy_directory') as deploy,self.assertRaisesRegex(ValueError,'TLS'):local.install_verified(self.proof,self.stage)
        deploy.assert_not_called()
    def test_ssl_runtime_data_is_bundled_and_missing_required_file_stops_build(self):
        from build_release import ssl_runtime_data
        module=self.root/'ssl.py';module.write_text("file='codex-rejected-cas.pem'")
        with self.assertRaises(OSError):ssl_runtime_data(module)
        pem=module.with_name('codex-rejected-cas.pem');pem.write_bytes(b'public certificate data')
        self.assertEqual(ssl_runtime_data(module),['--add-data',str(pem)+';.'])
        pem.unlink();module.write_text('standard ssl implementation');self.assertEqual(ssl_runtime_data(module),[])

class FrozenTlsAcceptanceTests(unittest.TestCase):
    def verify(self, flags):
        from contextlib import nullcontext
        with patch.object(local.tempfile,'TemporaryDirectory',return_value=nullcontext(str(local.ROOT/'isolated-tls'))), \
             patch.object(Path,'mkdir'), patch.object(Path,'unlink'), \
             patch.object(local.shutil,'copy2') as copy, patch.object(local.subprocess,'run') as run, \
             patch.object(local,'read',return_value=flags):
            exe=local.ROOT/'fake-release'/'BailongEnhanced.exe'
            result=local.verify_tls_runtime(exe)
            env=run.call_args.kwargs['env']
            self.assertEqual(env['PATH'].split(local.os.pathsep)[0],env['BAILONG_TLS_TEST_CONFLICT_DIR'])
            self.assertEqual(
                {args.args for args in copy.call_args_list},
                {(exe.parent/name,Path(env['BAILONG_TLS_TEST_CONFLICT_DIR'])/name) for name in local.OPENSSL_DLLS},
            )
            return result

    def test_requires_a_frozen_probe_in_the_conflict_environment(self):
        flags=dict.fromkeys(local.TLS_ACCEPTANCE_FLAGS,True)
        self.assertTrue(self.verify(flags)['passed'])
        for missing in ('externalOpenSslFirstInPath','bundledQtOpenSsl'):
            with self.subTest(missing=missing),self.assertRaisesRegex(ValueError,'TLS'):
                self.verify({key:value for key,value in flags.items() if key!=missing})


class PatchReleaseTests(unittest.TestCase):
    """Exercise the release decision without an installation or a real build."""
    def setUp(self):
        self.target='test_official_credit_rates'
        self.known=sorted(local.PATCH_CORE|{self.target,'test_extra'})
        self.enterContext(patch.object(local,'expected_tests',return_value=self.known))
        self.enterContext(patch.object(local,'source_hashes',return_value={'file':'current'}))
        self.plan=local.validation_plan([self.target],patch=True)
        modules=self.plan['modules']
        self.regression=dict(scope='patch',phase='current',expectedModules=self.known,modules=len(modules),
            tests=len(modules),passed=True,sourceHashes=local.source_hashes(),sourceUnchangedDuringTests=True,
            installationManifestUnchanged=True,records=[dict(module=name,returncode=0,tests=1) for name in modules])
        self.proof=dict(validation=self.plan,version=local.VERSION,regressionSha256='receipt',executableSha256='binary',
            tlsRuntime=dict(passed=True,**dict.fromkeys(local.TLS_ACCEPTANCE_FLAGS,True)),
            nativeMatrix=[dict(passed=True,requestedScale='1.25')])
        self.enterContext(patch.object(local,'read',side_effect=lambda path:
            self.proof if path.name=='构建验收.json' else self.regression))
        self.enterContext(patch.object(local,'sha',side_effect=lambda p:'binary' if p.suffix=='.exe' else 'receipt'))

    def test_patch_adds_core_and_can_request_all_scales(self):
        self.assertEqual(set(self.plan['modules']),local.PATCH_CORE|{self.target})
        self.assertTrue(self.plan['tls'] and self.plan['native'])
        self.assertEqual(self.plan['scales'],['1.25'])
        self.assertEqual(local.validation_plan([self.target],patch=True,native=True)['scales'],list(local.NATIVE_SCALES))
        self.assertEqual(local.validation_plan(release=True)['modules'],self.known)
        self.assertEqual(local.validation_plan([self.target])['modules'],[self.target])
        for tests in [[],['test_absent']]:
            with self.assertRaises(ValueError):local.validation_plan(tests,patch=True)

    def test_patch_requires_an_explicit_matching_candidate(self):
        self.assertEqual(local.require_release_regression(),self.plan)
        with self.assertRaises(ValueError):local.require_release_regression(allow_patch=False)
        with self.assertRaises(ValueError):local.validate_regression(self.regression)
        for key,value in [('regressionSha256','stale'),('executableSha256','old'),('version','old'),
                          ('validation',None),('nativeMatrix',[]),('nativeMatrix',[dict(passed=True,requestedScale='2')]),
                          ('tlsRuntime',{'passed':True})]:
            with self.subTest(key=key),patch.dict(self.proof,{key:value}),self.assertRaises(ValueError):
                local.require_release_regression()

    def test_partial_or_failed_result_cannot_release(self):
        for key,value in [('scope','targeted'),('passed',False),('records',self.regression['records'][:-1]),
                          ('installationManifestUnchanged',False),('sourceHashes',{'file':'changed'})]:
            with self.subTest(key=key),patch.dict(self.regression,{key:value}),self.assertRaises(ValueError):
                local.require_release_regression()
        for change in [dict(tls=False),dict(native=False),dict(scales=[]),dict(modules=[self.target])]:
            with patch.dict(self.plan,change),self.assertRaises(ValueError):local.require_release_regression()
        with patch.dict(self.regression['records'][0],returncode=1),self.assertRaises(ValueError):
            local.require_release_regression()

    def test_preflight_observes_missing_light_files_before_starting_any_suite(self):
        spec=dict(files=[dict(path='素材清单.json')])
        with patch.object(local,'read',return_value=dict(tiers=dict(light=spec,hd=spec))), \
             patch.object(Path,'is_file',return_value=False),self.assertRaisesRegex(ValueError,'build/materials/light'):
            local.check_release_assets()

    def test_patch_cli_only_builds_and_passes_exact_scope(self):
        lock=Mock()
        lock.tryLock.return_value=True
        with patch('PySide6.QtCore.QLockFile',return_value=lock),patch.object(Path,'mkdir'), \
             patch.object(Path,'open',unittest.mock.mock_open()),patch.object(local,'check_release_assets') as preflight, \
             patch.object(local.subprocess,'run') as run,patch.object(local,'build_and_deploy',return_value=0) as build:
            self.assertEqual(local.main(['--build-only','--patch-check',self.target,'--resume-check']),0)
            preflight.assert_called_once()
            self.assertEqual(build.call_args.args[0].validation,self.plan)
            self.assertEqual(run.call_args.args[0][2:],['current','--patch-check','--resume-check',*self.plan['modules']])
            preflight.side_effect=ValueError('missing')
            with self.assertRaisesRegex(ValueError,'missing'):local.main(['--build-only','--release-check'])
            run.assert_called_once()
            build.assert_called_once()


if __name__=='__main__':unittest.main()
