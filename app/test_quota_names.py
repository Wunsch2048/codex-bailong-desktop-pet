"""Alias storage and in-card editing, with entirely synthetic login identities."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import quota_names as aliases
from quota_identity import bind_response
import test_quota_account_ui as ui


class AliasTests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('quota_names.data_dir',return_value=self.home))
        self.book=aliases.names()

    def test_mask_is_created_before_any_write_and_reused_on_personal_accounts(self):
        supplied='cheng_box@Example.com'
        callback=Mock(return_value={'account':dict(type='chatgpt',planType='plus',email=supplied)})
        sample=dict(accountId='raw',rateLimits=dict(planType='plus'))
        result=bind_response(sample,self.home,self.home,callback)
        self.assertNotIn(supplied,str(result))
        self.assertEqual(result['_quota_mask'],'che***@example.com')
        k=result['_quota_key']
        self.book.remember_mask(k,result['_quota_mask'])
        self.assertNotIn(supplied.lower(),self.book.path.read_text().lower())
        self.assertNotIn('raw',self.book.path.read_text())
        self.assertEqual(bind_response(sample,self.home,self.home,callback)['_quota_key'],k)
        callback.assert_called_once()
        bad=bind_response(dict(sample,accountId='second',_quota_mask='fake'),self.home,self.home,lambda:None)
        self.assertNotIn('_quota_mask',bad)
        self.assertTrue(bad['_quota_key'])

    def test_mask_and_alias_validation(self):
        for v in ('abc','x@y@z.com',None,'','ab\nc@test.com','xx@bad','<span>@unsafe.com'):
            self.assertEqual(aliases.masked_email(v),'')
        self.assertEqual(aliases.masked_email('x@a.co'),'***@a.co')
        self.assertEqual(aliases.masked_email('ab@a.co'),'a***@a.co')
        self.assertEqual(aliases.nickname('  昵称\u202E   一 '),'昵称 一')
        self.assertEqual(len(aliases.nickname('长'*50)),aliases.MAX_NAME)
        with self.assertRaises(ValueError):self.book.rename('','bad')

    def test_unreadable_file_and_failed_write_never_replace_original(self):
        self.book.path.parent.mkdir(parents=True,exist_ok=True)
        self.book.path.write_text('{broken','utf-8')
        self.book.remember_mask(ui.A,'an***@example.com')
        with self.assertRaises(OSError):self.book.rename(ui.A,'测试')
        self.assertEqual(self.book.path.read_text('utf-8'),'{broken')
        self.book.path.write_text('{}','utf-8')
        self.book.rename(ui.A,'原名')
        with patch('desktop_core.atomic_json',side_effect=PermissionError()):
            with self.assertRaises(OSError):self.book.rename(ui.A,'新名')
        self.assertEqual(self.book.get(ui.A)[0],'原名')

    def test_same_alias_distinct_accounts_reload_mask_and_clear(self):
        accounts=[aliases.AccountRow(k,id=i) for i,k in enumerate((ui.A,ui.B),1)]
        for k in (ui.A,ui.B):
            self.book.rename(k,'同名')
            self.book.remember_mask(k,'che***@example.com')
        self.assertEqual(aliases.display_names(accounts),{1:'1  同名',2:'2  同名'})
        self.assertNotIn(ui.A,json.dumps(accounts))
        self.assertEqual(aliases.LocalNames(self.home).get(ui.A),('同名','che***@example.com'))
        self.book.rename(ui.A,'')
        self.assertEqual(aliases.display_names(accounts),{1:'che***@example.com',2:'同名'})

    def cli(self,third,stamps=(1,1),owner='account-1',plan='plus'):
        import io,quota
        process=Mock()
        process.stdin=io.StringIO()
        process.poll.return_value=0
        first=dict(id=1,result={})
        second=dict(id=2,result={'accountId':owner,'rateLimits':{'planType':plan}})
        process.stdout=io.StringIO(''.join(json.dumps(r)+'\n' for r in (first,second,third)))
        with (patch('quota.find_codex',return_value='dummy'),
              patch('quota.data_dir',return_value=self.home),
              patch('codex_connection.data_home',return_value=self.home),
              patch('quota.subprocess.Popen',return_value=process),
              patch('quota.close_cli'),
              patch('quota_identity.login_stamp',side_effect=stamps),
              patch('codex_connection.cli_command',return_value=['dummy'])):
            response=quota._read_quota_once(timeout=2)
        requests=[json.loads(line) for line in process.stdin.getvalue().splitlines()]
        return response,requests

    def test_mask_is_not_forwarded_or_saved_on_account_switch(self):
        import quota
        third=dict(id=3,result=dict(account=dict(type='chatgpt',planType='plus',email='reader@sample.net')))
        with self.assertRaises(quota.QuotaFailure) as caught:
            self.cli(third,stamps=(1,2))
        self.assertEqual(caught.exception.code,'account_changed')
        self.assertFalse(self.book.path.exists())
        response,requests=self.cli(third)
        self.assertEqual(requests[-1]['method'],'account/read')
        self.assertIs(requests[-1]['params']['refreshToken'],False)
        self.assertEqual(self.book.get(response['_quota_key']),('','rea***@sample.net'))
        self.assertNotIn('@',json.dumps(response))
        self.assertNotIn('reader',self.book.path.read_text())
        again,requests=self.cli(third)
        self.assertEqual(again,response)
        self.assertNotIn('account/read',[r['method'] for r in requests])

    def test_change_address_reloads_mask_without_changing_personal_key_or_nickname(self):
        def result(address,owner='account-1'):
            return dict(id=3,result=dict(account=dict(type='chatgpt',planType='plus',email=address),
                                         workspaceRouting=dict(chatgptAccountId=owner)))
        first,_=self.cli(result('before@example.com'))
        key=first['_quota_key']
        self.book.rename(key,'工作')
        new,requests=self.cli(result('after@example.net'),stamps=(2,2))
        self.assertEqual(new['_quota_key'],key)
        self.assertEqual(requests[-1]['method'],'account/read')
        self.assertEqual(self.book.get(key),('工作','aft***@example.net'))
        unverified,_=self.cli(result('alien@example.net','another'),stamps=(3,3))
        self.assertEqual(unverified['_quota_key'],key)
        self.assertEqual(self.book.get(key),('工作','aft***@example.net'))
        self.assertNotIn('after@',self.book.path.read_text('utf-8'))
        self.assertNotIn('before@',self.book.path.read_text('utf-8'))
        self.assertNotIn('account-1',self.book.path.read_text('utf-8'))
        self.book.rename(key,'')
        self.assertEqual(self.book.get(key),('','aft***@example.net'))

    def test_unchanged_login_stamp_still_rechecks_presentation_after_timeout(self):
        def result(email):
            return dict(id=3,result=dict(account=dict(type='chatgpt',planType='plus',email=email)))
        with patch('quota_names.monotonic',return_value=10):
            a,_=self.cli(result('first@example.net'))
        with patch('quota_names.monotonic',return_value=911):
            b,req=self.cli(result('second@example.net'))
        self.assertEqual(a,b)
        self.assertEqual(req[-1]['method'],'account/read')
        self.assertEqual(self.book.get(a['_quota_key'])[1],'sec***@example.net')

    def test_optional_identity_errors_and_mismatch_preserve_personal_balance(self):
        for third in ([],dict(id=3,error='unavailable'),dict(id=3),
                      dict(id=3,result=dict(account=dict(type='chatgpt',planType='pro',email='other@sample.net')))):
            response,_=self.cli(third)
            self.assertTrue(response['_quota_key'])
            self.assertEqual(response['rateLimits']['planType'],'plus')
            self.assertFalse(self.book.path.exists())

    def test_same_workspace_members_with_identical_masks_recheck_membership(self):
        def read(user):
            payload=dict(type='chatgpt',planType='team',email=user+'@example.com')
            result,requests=self.cli(dict(id=3,result=dict(account=payload)),plan='team')
            self.assertEqual(requests[-1]['method'],'account/read')
            return result['_quota_key']
        one,two=read('dev.one'),read('dev.two')
        self.assertNotEqual(one,two)
        self.assertEqual(self.book.get(one),self.book.get(two))
        self.book.rename(one,'第一位')
        self.assertEqual(self.book.get(read('dev.one'))[0],'第一位')
        self.assertEqual(self.book.get(read('dev.two'))[0],'')
        self.assertNotIn('dev.one',self.book.path.read_text(encoding='utf-8'))

    def snapshot(self):
        sample=ui.page_data(2)
        history=sample['quota_history']
        history['accounts']=[aliases.AccountRow(k,**r) for k,r in zip((ui.A,ui.B,'c'*64),history['accounts'])]
        return sample

    def open(self):
        case=ui.AccountPageTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        self.book.remember_mask(ui.B,'alt***@example.com')
        case.r.set_snapshot(self.snapshot())
        ui.APP.processEvents()
        return case,case.open_list()

    def test_user_edits_during_refresh_and_uses_enter_escape_clear(self):
        case,page=self.open()
        self.assertEqual(set(page.cards),{2})
        self.assertIn('alt***@example.com',page.cards[2].accessibleName())
        QTest.mouseClick(page.renames[2],Qt.MouseButton.LeftButton)
        ui.APP.processEvents()
        field=page.editor
        field.setText('我的副号')
        page.edit(1)
        self.assertNotIn(1,page.renames)
        self.assertEqual(case.view.selected_account,2)
        self.assertEqual(field.text(),'我的副号')
        data=self.snapshot()
        data['quota_history']['accounts'][1]['remaining']=23
        case.r.set_snapshot(data)
        ui.APP.processEvents()
        self.assertIs(page.editor,field)
        self.assertEqual(field.text(),'我的副号')
        self.assertEqual(page.area.horizontalScrollBar().maximum(),0)
        QTest.keyClick(field,Qt.Key.Key_Return)
        ui.APP.processEvents()
        self.assertIn('我的副号',page.cards[2].accessibleName())
        self.assertNotIn('@',page.cards[2].accessibleName())
        self.assertIn('23%',page.cards[2].accessibleName())
        self.assertEqual(page.geometry(),case.r.scroll.viewport().rect())
        self.assertEqual(case.view.selected_account,2)
        page.edit(2)
        page.editor.setText('放弃')
        QTest.keyClick(page.editor,Qt.Key.Key_Escape)
        self.assertEqual(self.book.get(ui.B)[0],'我的副号')
        page.edit(2)
        page.editor.clear()
        page.save_edit()
        self.assertIn('alt***@example.com',page.cards[2].accessibleName())

    def test_renaming_current_keeps_selection_private_and_fits_narrow_view(self):
        case,page=self.open()
        label='很长的账户昵称'*3
        page.edit(2)
        page.editor.setText(label)
        page.save_edit()
        ui.APP.processEvents()
        self.assertEqual(page.area.horizontalScrollBar().maximum(),0)
        self.assertIn('很长',page.cards[2].accessibleName())
        page.back.click()
        ui.finish(page.page_motion.animation)
        self.assertEqual(case.view.selected_account,2)
        self.assertNotIn('很长',case.view.period_line.text())
        self.assertNotIn('@',case.view.period_line.text())
        self.assertEqual(case.view.ledger['active'],2)
        self.assertEqual(case.r.scroll.horizontalScrollBar().maximum(),0)

    def test_changed_ledger_and_failed_write_do_not_rename_another_user(self):
        case,page=self.open()
        page.edit(2)
        page.editor.setText('草稿')
        with patch.object(self.book,'rename',side_effect=PermissionError()):
            page.save_edit()
        self.assertTrue(page.error.isVisible())
        self.assertEqual(page.editor.text(),'草稿')
        data=self.snapshot()
        data['quota_history']['accounts'][1].identity='d'*64
        data['quota_history']['accounts'][1]['remaining']=36
        case.r.set_snapshot(data)
        ui.APP.processEvents()
        self.assertIsNone(page.editing)
        self.assertFalse(self.book.get(ui.B)[0])
        self.assertFalse(self.book.get('d'*64)[0])

    def test_numeric_snapshot_cannot_keep_a_stale_rename_handle(self):
        from copy import deepcopy
        case,page=self.open()
        page.edit(2)
        page.editor.setText('不能写给另一个账号')
        # A rebuilt index can assign the same row number to a different
        # identity. Keep every displayed quota field and timestamp identical.
        data=deepcopy(case.r.snapshot)
        data['quota_history']['accounts'][1].identity='d'*64
        self.assertEqual(json.dumps(data),json.dumps(case.r.snapshot))
        case.r.set_snapshot(data)
        ui.APP.processEvents()
        self.assertIsNone(page.editing)
        self.assertNotIn('alt***',page.cards[2].accessibleName())
        self.assertFalse(self.book.get(ui.B)[0])
        self.assertFalse(self.book.get('d'*64)[0])
