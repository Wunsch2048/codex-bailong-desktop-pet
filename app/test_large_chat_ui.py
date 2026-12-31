"""Chat page layout/streaming checks with in-memory sessions and no services."""
import copy
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QWidget,QVBoxLayout
from chat_config import CHAT_DEFAULT
from chat_window import ChatNotice,ChatWindow,SessionStore
from theme_registry import activate,color
from typography import install_ui_font

APP=QApplication.instance() or QApplication([])
install_ui_font(APP)


class MemorySessions:
    def __init__(self,*args):
        self.sessions=[dict(id='demo',title='演示会话',messages=[])];self.load_error=''
    def save(self):pass
    def new(self):
        value=dict(id=str(len(self.sessions)),title='新对话',messages=[])
        self.sessions.insert(0,value);return value


class ChatHistorySafetyTests(unittest.TestCase):
    def test_unreadable_or_invalid_history_cannot_be_replaced(self):
        for source in (PermissionError('temporarily locked'),'{broken', '[{}]'):
            with self.subTest(source=source),patch('chat_window.SessionStore._read',side_effect=[source]),patch('chat_window.atomic_json') as write:
                store=SessionStore('unused','builtin')
                self.assertTrue(store.load_error)
                with self.assertRaises(OSError):store.new()
                write.assert_not_called()
                self.assertEqual(store.sessions,[])

    def test_recovered_and_externally_changed_history(self):
        original='[{"id":"old","title":"原会话","messages":[]}]'
        with patch('chat_window.SessionStore._read',side_effect=[PermissionError(),original,original,original]),patch('chat_window.atomic_json') as write:
            store=SessionStore('unused','builtin')
            self.assertTrue(store.load())
            store.new()
            self.assertEqual([item['id'] for item in store.sessions][1:],['old'])
            with self.assertRaises(OSError):store.new()
            self.assertEqual(len(store.sessions),2)
            write.assert_called_once()


class LargeChatUiTests(unittest.TestCase):
    def setUp(self):
        activate('bailong',{})
        config=copy.deepcopy(CHAT_DEFAULT)
        config.update(active='demo',providers=[dict(id='demo',name='演示服务',model='example-chat',base_url='http://localhost/v1',timeout=90)])
        self.patches=[patch('chat_window.SessionStore',MemorySessions),patch('chat_window.load_chat_config',return_value=config),patch('chat_window.provider_key_present',return_value=False)]
        for item in self.patches:item.start()
        self.pet=QWidget();self.pet.settings={};self.pet.manifest={};self.pet.save_settings=lambda:None
        self.host=QWidget();layout=QVBoxLayout(self.host);layout.setContentsMargins(0,0,0,0)
        self.chat=ChatWindow(self.pet,'unused-in-memory-chat-root',embedded=True);layout.addWidget(self.chat)
        self.host.resize(334,386);self.host.show();APP.processEvents()
    def tearDown(self):
        self.chat.shutdown();self.host.hide();self.host.deleteLater();self.pet.deleteLater();APP.processEvents()
        for item in reversed(self.patches):item.stop()
        activate('bailong',{})
    def test_long_messages_scroll_inside_fixed_composer(self):
        self.chat.session['messages']=[dict(role='assistant',content='说明内容\n'*120)];self.chat.render();APP.processEvents()
        composer=self.chat.compose.geometry()
        self.assertEqual(composer.bottom(),self.chat.chat_body.height()-1)
        self.assertLess(self.chat.transcript.geometry().bottom(),composer.top())
        self.assertGreater(self.chat.transcript.verticalScrollBar().maximum(),0)
        self.assertEqual(self.chat.transcript.verticalScrollBarPolicy(),Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.assertEqual(self.chat.width(),334)
    def test_real_bubble_round_trip_keeps_chat_and_provider_drafts(self):
        from compact_bubble import CompactBubble
        bubble=CompactBubble();self.pet.bubble=bubble;bubble.show();APP.processEvents()
        try:
            self.chat.input.setPlainText('尚未发出的草稿')
            bubble.show_page('chat',self.chat);bubble.size_transition.complete();APP.processEvents()
            baseline=bubble._status_default_height
            self.assertEqual(bubble.size().toTuple(),(360,baseline));self.assertEqual(self.chat.size().toTuple(),(334,baseline-94))
            bubble.show_status(False);bubble.size_transition.complete();APP.processEvents()
            bubble.show_page('chat',self.chat);bubble.size_transition.complete();APP.processEvents()
            self.assertEqual(self.chat.input.toPlainText(),'尚未发出的草稿')
            self.chat.provider();editor=self.chat.provider_dialog;editor.fields['model'].setText('unsaved-model')
            bubble.show_status(False);bubble.size_transition.complete();APP.processEvents()
            bubble.show_page('chat',self.chat);bubble.size_transition.complete();APP.processEvents()
            self.assertEqual(editor.fields['model'].text(),'unsaved-model');self.assertEqual(self.chat.input.toPlainText(),'尚未发出的草稿')
            self.assertEqual(editor.size().toTuple(),(334,baseline-94))
            self.host.layout().addWidget(self.chat)
        finally:
            bubble.size_transition.complete();bubble.close();bubble.deleteLater();APP.processEvents()
    def test_provider_visit_resets_scroll_but_preserves_unsaved_draft(self):
        self.chat.input.setPlainText('尚未发送的输入');self.chat.provider();editor=self.chat.provider_dialog
        editor.advanced_toggle.setChecked(True);editor.connection_disclosure.complete()
        editor.fields['model'].setText('unsaved-model');APP.processEvents()
        bar=editor.body_scroll.verticalScrollBar();bar.setValue(bar.maximum());self.assertGreater(bar.value(),0)
        editor.reject();self.chat.provider();APP.processEvents()
        self.assertEqual(bar.value(),0);self.assertEqual(editor.fields['model'].text(),'unsaved-model')
        self.assertEqual(self.chat.input.toPlainText(),'尚未发送的输入')
        footer=editor.findChild(QWidget,'provider_footer')
        self.assertEqual(footer.geometry().bottom(),editor.height()-1)
        self.assertLess(editor.body_scroll.geometry().bottom(),footer.y())
    def test_chat_settings_and_disclosure_stay_in_the_same_host(self):
        size=self.host.size()
        self.chat.service_button.click()
        settings=self.chat.settings_page
        self.assertIs(self.chat.pages.currentWidget(),settings)
        with patch('chat_settings_ui.load_chat_config',return_value=CHAT_DEFAULT):
            settings.preferences.click()
        preferences=self.chat.preferences_page
        self.assertIs(self.chat.pages.currentWidget(),preferences)
        preferences.prompt.setPlainText('尚未保存的提示词')
        self.chat.open_chat_settings();settings.preferences.click()
        self.assertEqual(preferences.prompt.toPlainText(),'尚未保存的提示词')
        self.chat.open_chat_settings();settings.custom.click()
        editor=self.chat.provider_page
        self.assertIs(self.chat.pages.currentWidget(),editor)
        for expanded in (True,False,True):
            editor.advanced_toggle.setChecked(expanded)
            editor.connection_disclosure.complete()
            APP.processEvents()
            self.assertEqual(editor.advanced.isVisible(),expanded)
            self.assertIs(editor.window(),self.host)
            self.assertEqual(self.host.size(),size)
        editor.reject();self.assertIs(self.chat.pages.currentWidget(),settings)
        self.chat.return_to_chat();self.chat.session_actions_button.click()
        self.assertIs(self.chat.session_actions.window(),self.host)
        self.assertTrue(self.chat.session_actions.isVisible())
        self.chat.session_actions_button.click()
        self.assertFalse(self.chat.session_actions.isVisible())
    def test_service_echo_preserves_motion_and_reverses_without_duplicating_forms(self):
        config=copy.deepcopy(CHAT_DEFAULT);chat=self.chat;chat.chatgpt_models={'demo':'演示模型'}
        chat._chat_authorization=('demo',None)
        def switch(root,source,model=None):config.update(service=source)
        with patch('chat_window.load_chat_config',return_value=config),patch('chat_window.select_chat_service',side_effect=switch),patch('chatgpt_oauth.ChatGPTAccount.record',return_value={'subject':'demo'}),patch('settings_controls.motion_enabled',return_value=True):
            chat.open_chat_settings();chat.page_motion.clear();APP.processEvents()
            s=chat.settings_page;slide=s.service_slide;clock=s.service.animation
            old_x=s.service.pill.x();old_h=s.service_group.height()
            s.service.buttons['chatgpt'].click();clock.setCurrentTime(42)
            self.assertEqual(clock.state(),clock.State.Running)
            self.assertTrue(slide.isVisible())
            self.assertTrue(s.service.buttons['chatgpt'].x()<s.service.pill.x()<old_x)
            self.assertGreater(s.service_group.height(),old_h)
            pose=(s.service.pill.x(),s.service_group.height())
            outgoing=slide.after
            s.service.buttons['custom'].click()
            self.assertEqual((s.service.pill.x(),s.service_group.height()),pose)
            self.assertIs(slide.before,outgoing)
            clock.setCurrentTime(clock.duration());APP.processEvents()
            self.assertTrue(slide.isHidden());self.assertIsNone(slide.after)
            self.assertEqual(s.service_group.height(),old_h)
            with patch('settings_controls.motion_enabled',return_value=False):
                s.service.buttons['chatgpt'].click()
                self.assertEqual(clock.state(),clock.State.Stopped)
                self.assertTrue(slide.isHidden())
            s.service.buttons['custom'].click();clock.setCurrentTime(50)
            chat.return_to_chat();APP.processEvents()
            self.assertIsNone(slide.before);self.assertIsNone(slide.after)
            self.assertEqual(self.host.size().toTuple(),(334,386))

    def test_switch_out_of_pending_authorization_never_replays_old_selection(self):
        from types import SimpleNamespace
        from threading import Event
        config=copy.deepcopy(CHAT_DEFAULT);config['service']='chatgpt';chat=self.chat
        def switch(root,source,model=None):config.update(service=source)
        with patch('chat_window.load_chat_config',return_value=config),patch('chat_window.select_chat_service',side_effect=switch),patch('chatgpt_oauth.ChatGPTAccount.record',return_value=None),patch('settings_controls.motion_enabled',return_value=True):
            chat.open_chat_settings();chat.page_motion.clear();APP.processEvents()
            s=chat.settings_page
            job=chat.account_job=SimpleNamespace(cancelled=Event())
            chat.refresh_service_summary();APP.processEvents()
            s.service.buttons['custom'].click()
            self.assertTrue(job.cancelled.is_set())
            self.assertIsNone(chat.account_job)
            self.assertEqual(s.service.currentData(),'custom')
            self.assertTrue(s.service_slide.isVisible())
            s.service.animation.setCurrentTime(170);APP.processEvents()
            self.assertTrue(s.custom.isVisible());self.assertTrue(s.account.isHidden())

    def test_long_endpoint_and_model_stay_within_card_and_show_both_names(self):
        config=copy.deepcopy(CHAT_DEFAULT)
        config.update(active='a',providers=[dict(id='a',name='a'*112,model='b'*75,base_url='https://'+'d'*100+'.invalid/v1',timeout=90)])
        with patch('chat_window.load_chat_config',return_value=config):
            self.chat.refresh_service_summary();APP.processEvents()
            label=self.chat.service_model
            self.assertTrue(label.text().startswith('a') and label.text().endswith('b'))
            self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()),label.width())
            self.assertEqual(self.chat.service_button.accessibleDescription(),'a'*112+' / '+'b'*75)
            self.chat.open_chat_settings();APP.processEvents()
            settings=self.chat.settings_page
            self.assertEqual(settings.scroll.horizontalScrollBar().maximum(),0)
            self.assertLessEqual(settings.connection.width(),settings.scroll.viewport().width())
            self.chat.provider(from_settings=True)
            editor=self.chat.provider_page
            editor.advanced_toggle.setChecked(True);editor.connection_disclosure.complete();APP.processEvents()
            self.assertEqual(editor.body_scroll.horizontalScrollBar().maximum(),0)
            self.assertEqual(self.host.width(),334)
    def test_chat_notice_never_maps_a_window_while_waiting_to_be_parented(self):
        notice=ChatNotice('连接状态')
        self.assertFalse(notice.isVisible())
        self.host.layout().addWidget(notice);APP.processEvents()
        self.assertTrue(notice.isVisible())
        self.assertIs(notice.window(),self.host)
    def test_stream_append_keeps_selection_and_scroll(self):
        self.chat.session['messages']=[dict(role='user',content='长会话\n'*80)];self.chat.busy=True;self.chat.partial='回复';self.chat.render();APP.processEvents()
        cursor=self.chat.transcript.textCursor();cursor.setPosition(6);cursor.setPosition(12,QTextCursor.MoveMode.KeepAnchor);self.chat.transcript.setTextCursor(cursor)
        selected=cursor.selectedText();bar=self.chat.transcript.verticalScrollBar();bar.setValue(0)
        with patch.object(self.chat.transcript,'setPlainText',wraps=self.chat.transcript.setPlainText) as replace:
            self.chat._stream_pending=['追加内容'];self.chat.flush_stream();replace.assert_not_called()
        self.assertEqual(self.chat.transcript.textCursor().selectedText(),selected);self.assertEqual(bar.value(),0)
        self.assertTrue(self.chat.transcript.toPlainText().endswith('回复追加内容'))
    def test_role_like_text_and_emoji_do_not_create_false_message_bubbles(self):
        self.chat.session['messages']=[dict(role='user',content='🙂\n白龙：\n这也是我的文字'),dict(role='assistant',content='我：\n这是回复引用')]
        self.chat.render()
        self.assertEqual(len(self.chat.transcript._user_ranges),1)
        block=self.chat.transcript.document().findBlockByNumber(1)
        self.assertEqual(block.text(),'白龙：');self.assertGreater(block.blockFormat().leftMargin(),11)
        last=self.chat.transcript.document().lastBlock();self.assertEqual(last.blockFormat().leftMargin(),3)
    def test_theme_recolors_document_without_losing_selection(self):
        self.chat.session['messages']=[dict(role='user',content='主题预览'),dict(role='assistant',content='保留选择与输入')];self.chat.render()
        cursor=self.chat.transcript.textCursor();cursor.setPosition(4);cursor.setPosition(6,QTextCursor.MoveMode.KeepAnchor);self.chat.transcript.setTextCursor(cursor)
        selected=cursor.selectedText();self.chat.input.setPlainText('保留草稿')
        activate('cyber',{});self.chat.transcript.refresh_theme_colors()
        block=self.chat.transcript.document().lastBlock();fragment=block.begin().fragment()
        self.assertEqual(fragment.charFormat().foreground().color().name(),color('#393343'))
        self.assertEqual(self.chat.transcript.textCursor().selectedText(),selected);self.assertEqual(self.chat.input.toPlainText(),'保留草稿')
    def test_reply_actions_fit_on_first_reply_and_copy_only_its_content(self):
        self.chat.session['messages']=[dict(role='user',content='问题'),dict(role='assistant',content='这是回复内容')];self.chat.render();APP.processEvents()
        transcript=self.chat.transcript
        for button in (transcript.copy_button,transcript.retry_button):
            self.assertTrue(transcript.actions.rect().contains(button.geometry()))
            self.assertGreaterEqual(button.width(),button.fontMetrics().horizontalAdvance(button.text()))
        with patch('PySide6.QtWidgets.QApplication.clipboard') as clipboard:
            transcript.copy_button.click();clipboard.return_value.setText.assert_called_once_with('这是回复内容')
    def test_enter_sends_shift_enter_keeps_newline(self):
        events=[];self.chat.input.send.connect(lambda:events.append('send'))
        # Replace only the connected action; no provider request is involved.
        self.chat.input.send.disconnect(self.chat.send)
        self.chat.input.setFocus();QTest.keyClick(self.chat.input,Qt.Key.Key_Return,Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.chat.input.toPlainText(),'\n');self.assertEqual(events,[])
        QTest.keyClick(self.chat.input,Qt.Key.Key_Return);self.assertEqual(events,['send'])


if __name__=='__main__':unittest.main()
