"""Offscreen chat and settings checks. All records and requests stay in memory."""
import copy
import json
import os
from pathlib import Path
import threading
import time
import types
import unittest
from unittest.mock import Mock,patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication,QWidget
from PySide6.QtTest import QTest
from chat_window import ChatWindow,SessionStore
from chat_config import CHAT_DEFAULT
from chatgpt_oauth import ChatGPTAccount
from desktop_core import normalized,settings_from_backup

APP=QApplication.instance() or QApplication([])


class ChatAudit(unittest.TestCase):
    def setUp(self):
        self.root=Path('unused-chat-audit')
        self.pet=QWidget();self.pet.settings={};self.pet.manifest={}
        self.config=copy.deepcopy(CHAT_DEFAULT)
        self.config.update(active='a',providers=[dict(id='a',name='test',model='test',
            base_url='https://example.invalid/v1',timeout=90)])
        self.record=None
        def commit(path,data):self.record=json.dumps(data,ensure_ascii=False,indent=2)
        self.enterContext(patch.object(SessionStore,'_read',lambda store:self.record))
        self.enterContext(patch('chat_window.atomic_json',commit))
        self.enterContext(patch('chat_window.load_chat_config',lambda root:copy.deepcopy(self.config)))
        self.enterContext(patch('chat_window.load_provider_key',return_value=''))
        self.custom=self.enterContext(patch('chat_window.ChatStream'))
        self.gpt=self.enterContext(patch('chat_window.ChatGPTStream'))
        self.enterContext(patch.object(ChatGPTAccount,'record',return_value={'subject':'mock'}))
        self.chat=ChatWindow(self.pet,self.root,embedded=True)

    def tearDown(self):
        self.chat.shutdown();self.pet.deleteLater();APP.processEvents()

    def wait_for_job(self):
        deadline=time.monotonic()+3
        while self.chat.account_job and time.monotonic()<deadline:QTest.qWait(10)
        self.assertIsNone(self.chat.account_job)

    def test_failed_service_write_restores_selection_and_feedback(self):
        chat=self.chat;chat.open_chat_settings()
        with patch('chat_window.select_chat_service',side_effect=OSError('blocked')):
            chat.settings_page.service.buttons['chatgpt'].click()
        self.assertEqual(chat.settings_page.service.currentData(),'custom')
        self.assertIn('test',chat.settings_page.connection.text())
        self.assertIn('blocked',chat.settings_page.feedback.text())

    def test_changed_endpoint_does_not_receive_message(self):
        self.config['providers'][0]['base_url']='https://other.invalid/v1'
        self.chat.input.setPlainText('draft');self.chat.send()
        self.custom.assert_not_called();self.gpt.assert_not_called()
        self.assertEqual(self.chat.input.toPlainText(),'draft')

    def test_retry_replaces_only_after_commit_and_preserves_draft(self):
        chat=self.chat
        chat.input.setPlainText('question');chat.send();chat.on_done(chat.stream,'old')
        chat.input.setPlainText('draft')
        for outcome in ('stop','error','empty','disk failure','success'):
            chat.retry_button.click()
            self.assertEqual(chat.stream.start.call_args.args[2][-1]['content'],'question')
            self.assertEqual(json.loads(self.record)[0]['messages'][-1]['content'],'old')
            if outcome=='stop':chat.stop()
            elif outcome=='error':chat.on_error(chat.stream,'failed')
            elif outcome=='empty':chat.on_done(chat.stream,'')
            elif outcome=='disk failure':
                with patch.object(chat.store,'save',side_effect=OSError('full')):chat.on_done(chat.stream,'lost')
            else:chat.on_done(chat.stream,'new')
            expected='new' if outcome=='success' else 'old'
            reopened=SessionStore(self.root,chat.character)
            self.assertEqual([m['content'] for m in reopened.sessions[0]['messages']],['question',expected])
            self.assertEqual(chat.session['messages'],reopened.sessions[0]['messages'])
            self.assertEqual(chat.input.toPlainText(),'draft')
            self.assertFalse(chat.busy)

    def test_long_input_not_cut_at_history_budget(self):
        chat=self.chat
        text='prefix'+'a'*29994
        chat.input.setPlainText(text);chat.send()
        self.assertEqual(chat.stream.start.call_args.args[2][-1]['content'],text)
        chat.on_done(chat.stream,'answer')
        self.config.update(service='chatgpt',history_chars=1000)
        chat.refresh_service_summary()
        with patch.object(chat,'launch_account_job') as launch:
            chat.input.setPlainText(text);chat.send()
            launch.call_args.args[1](('mock',{'test':'Test'}),'')
        self.assertEqual(chat.stream.start.call_args.args[2][1:],[dict(role='user',content=text)])
        self.assertEqual(chat.input.toPlainText(),'')

    def test_preparation_does_not_clear_later_edits_or_send_to_changed_target(self):
        chat=self.chat;self.config['service']='chatgpt';chat.refresh_service_summary()
        with patch.object(chat,'launch_account_job') as launch:
            chat.input.setPlainText('request');chat.send();chat.input.setPlainText('draft')
            launch.call_args.args[1](('mock',{'test':'Test'}),'')
            self.assertEqual(chat.stream.start.call_args.args[2][-1]['content'],'request')
            self.assertEqual(chat.input.toPlainText(),'draft')
            chat.stop();chat.send();self.config['service']='custom'
            launch.call_args.args[1](('mock',{'test':'Test'}),'')
            self.gpt.assert_called_once();self.custom.assert_not_called()
            self.assertEqual(chat.input.toPlainText(),'draft')

    def test_reconnect_failure_and_catalog_failure_are_distinct(self):
        chat=self.chat;self.config['service']='chatgpt';chat.open_chat_settings()
        with patch.object(ChatGPTAccount,'login',side_effect=OSError('failed')):
            chat.connect_account();self.wait_for_job()
        self.assertIn('仍保留原授权',chat.status.text());self.assertNotIn('模型列表',chat.status.text())
        with patch.object(ChatGPTAccount,'login'),patch.object(ChatGPTAccount,'access_token',return_value='mock'),\
             patch.object(ChatGPTAccount,'models',side_effect=OSError('failed')):
            chat.connect_account();self.wait_for_job()
        self.assertIn('模型列表暂不可用',chat.status.text())

    def test_changed_chat_authorization_drops_models_and_keeps_unsent_text(self):
        chat=self.chat;self.config['service']='chatgpt'
        chat.refresh_service_summary()
        chat.chatgpt_models={'old':'Previous account only'}
        chat.input.setPlainText('draft')
        with patch.object(ChatGPTAccount,'record',return_value={'subject':'other'}):
            chat.send()
            self.assertFalse(chat.chatgpt_models)
            self.assertIn('账号已变更',chat.status.text())
        self.gpt.assert_not_called()
        self.assertEqual(chat.input.toPlainText(),'draft')

    def test_restart_temporary_catalog_uses_verified_explicit_model_only(self):
        from chatgpt_oauth import CatalogUnavailable
        chat=self.chat
        grant=dict(subject='fixture',client_id='one',access_token='synthetic',verified_models=['allowed'])
        self.config.update(service='chatgpt',chatgpt_model='allowed')
        with patch.object(ChatGPTAccount,'record',return_value=grant),patch.object(ChatGPTAccount,'access_token',return_value='synthetic'),\
             patch.object(ChatGPTAccount,'models',side_effect=CatalogUnavailable('offline')),patch.object(chat,'start_stream') as start:
            chat.refresh_service_summary()
            chat.input.setPlainText('draft')
            chat.send();self.wait_for_job()
            self.assertEqual(start.call_args.args[1],{'model':'allowed'})
            self.assertFalse(chat.chatgpt_models)
            for name in ('','unknown'):
                self.config['chatgpt_model']=name;chat.refresh_service_summary();chat.send();self.wait_for_job()
            self.config['chatgpt_model']='allowed';grant['verified_models']=[];chat.refresh_service_summary()
            chat.send();self.wait_for_job()
            self.assertEqual(start.call_count,1)
            self.assertEqual(chat.input.toPlainText(),'draft')

    def test_account_replaced_while_preparing_never_sends_or_reuses_models(self):
        chat=self.chat;self.config['service']='chatgpt';chat.refresh_service_summary()
        with patch.object(chat,'launch_account_job') as launch:
            chat.input.setPlainText('draft');chat.send()
            with patch.object(ChatGPTAccount,'record',return_value={'subject':'other'}):
                launch.call_args.args[1](('mock',{'old':'Previous account only'}),'')
        self.gpt.assert_not_called()
        self.assertFalse(chat.busy)
        self.assertFalse(chat.chatgpt_models)
        self.assertEqual(chat.input.toPlainText(),'draft')

    def test_account_round_trip_with_different_grant_does_not_send(self):
        chat=self.chat;self.config['service']='chatgpt';chat.refresh_service_summary()
        with patch.object(chat,'launch_account_job') as launch:
            chat.input.setPlainText('draft');chat.send()
            with patch.object(ChatGPTAccount,'record',return_value={'subject':'mock','access_token':'replacement'}):
                launch.call_args.args[1](('mock',{'old':'Previous account only'}),'')
        self.gpt.assert_not_called()
        self.assertEqual(chat.input.toPlainText(),'draft')

    def test_disconnect_does_not_wait_on_ui_or_allow_duplicate_jobs(self):
        chat=self.chat;self.config['service']='chatgpt';chat.open_chat_settings()
        entered=threading.Event();release=threading.Event()
        def blocked():
            entered.set();release.wait(2)
        with patch.object(ChatGPTAccount,'disconnect',side_effect=blocked) as disconnect:
            try:
                chat.disconnect_account()
                self.assertTrue(entered.wait(1))
                self.assertIsNotNone(chat.account_job)
                self.assertFalse(chat.settings_page.service.isEnabled())
                self.assertTrue(chat.settings_page.cancel_button.isHidden())
                chat.disconnect_account();chat.cancel_account_job()
                disconnect.assert_called_once();self.assertIsNotNone(chat.account_job)
            finally:release.set();self.wait_for_job()
        self.assertTrue(chat.settings_page.service.isEnabled())
        self.assertIn('已断开',chat.status.text())


class RestoreAudit(unittest.TestCase):
    def test_rejects_foreign_json_and_malformed_anchors(self):
        settings=normalized({'move_speed':128})
        for raw in ({},CHAT_DEFAULT,dict(theme='nightcity'),dict(settings,card_anchor={'screen':'s'}),
                    dict(settings,screen_position={'screen':'s','rx':.5,'ry':'bad'}),
                    dict(settings,scale='bad'),dict(settings,character_preferences={'pet':[]}),
                    dict(settings,providers=[])):
            with self.assertRaises(ValueError):settings_from_backup(raw,settings)
        partial=settings_from_backup({'bubble_mode':'minimal','foreign':'value'},settings)
        self.assertNotIn('foreign',partial);self.assertEqual(partial['move_speed'],128)

    def test_saved_position_is_restored_before_persistence(self):
        from desktop import DesktopPet
        from enhanced import EnhancedPet
        from desktop_core import restore_position
        pet=Mock()
        box=QWidget();box.setGeometry(30,50,100,100)
        for name in ('geometry','x','y','width','height','move','windowFlags'):
            setattr(pet,name,getattr(box,name))
        for name in ('apply_settings','save_settings','restore_saved_position'):
            setattr(pet,name,types.MethodType(getattr(DesktopPet,name),pet))
        pet.collect_settings=types.MethodType(EnhancedPet.collect_settings,pet)
        pet.settings=normalized({});pet.settings_read_failed=False;pet.enhanced_ready=True
        pet.settings_revision=0;pet.walk_direction=1;pet._visibility_ready=False
        pet._preview_character_rect=pet._surface_preview=pet._theme_preview=pet.bubble._editor_origin=None
        screen=APP.primaryScreen();area=screen.availableGeometry()
        position=dict(screen=screen.name(),rx=.9,ry=.9)
        raw=dict(pet.settings,screen_position=position)
        with patch('desktop.QFileDialog.getOpenFileName',return_value=('unused.json','')),\
             patch.object(Path,'read_text',return_value=json.dumps(raw)),patch('desktop.atomic_json') as write,\
             patch('desktop.QMessageBox.warning') as warning:
            DesktopPet.restore_settings(pet)
        warning.assert_not_called();write.assert_called_once()
        expected=restore_position(position,100,100,area.getRect())
        self.assertEqual(tuple(write.call_args.args[1]['position']),expected)
        self.assertEqual((box.x(),box.y()),expected)
        for old,expected in (([51,62],(51,62)),([-2000,-1000],(area.left(),area.top()))):
            raw={'position':old,'character_visible':True}
            with patch('desktop.QFileDialog.getOpenFileName',return_value=('old.json','')),\
                 patch.object(Path,'read_text',return_value=json.dumps(raw)),patch('desktop.atomic_json') as write,\
                 patch('desktop.QMessageBox.warning') as warning:
                DesktopPet.restore_settings(pet)
            warning.assert_not_called();write.assert_called_once()
            self.assertEqual(tuple(write.call_args.args[1]['position']),expected)
            self.assertEqual((box.x(),box.y()),expected)
        box.deleteLater()


if __name__=='__main__':unittest.main()
