"""In-card chat settings, grouped by connection and conversation behavior."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QPainter,QColor
from PySide6.QtWidgets import QHBoxLayout,QLabel,QPlainTextEdit,QPushButton,QScrollArea,QVBoxLayout,QWidget

from chat_config import CHAT_DEFAULT,load_chat_config,save_chat_preferences
from chat_window import ChatNotice,chat_symbol
from choice_controls import ChoiceCombo
from data_page_motion import PageFade
from number_controls import IntegerField
from settings_controls import SlidingSegments
from theme_runtime import set_theme_style
from theme_registry import palette
from typography import FONT_CSS
from ui_theme import hide_scrollbars


class ServiceSlide(QWidget):
    """Keep the connection form and selector on one clock, including reversals."""
    def __init__(self,group,selector):
        super().__init__(group);self.group=group;self.selector=selector
        self.before=self.after=None;self.hide()
        selector.animation.valueChanged.connect(self.advance)
        selector.animation.finished.connect(self.settle)
    def present(self,before):
        # Snapshot only the service rows. Keep the selector and navigation live.
        self.hide()
        self.group.setMinimumHeight(0);self.group.setMaximumHeight(16777215)
        layout=self.group.layout();layout.invalidate();layout.activate()
        height=layout.heightForWidth(self.group.width()) if layout.hasHeightForWidth() else self.group.sizeHint().height()
        self.group.setFixedHeight(height);layout.activate()
        # A second click reverses the same two pages. Sliding a flattened
        # intermediate frame would produce two copies of the returning text.
        self.start=1.-self.progress if self.after is not None else 0.
        self.before=before;self.after=PageFade.snapshot(self.group)
        self.source=self.selector.currentData();self.direction=1 if self.source=='custom' else -1
        self.progress=0.;self.show();self.raise_();self.advance()
    def advance(self,*args):
        if self.before is None or self.source!=self.selector.currentData():return
        clock=self.selector.animation
        eased=clock.easingCurve().valueForProgress(clock.currentTime()/max(1,clock.duration()))
        self.progress=self.start+(1.-self.start)*eased
        old=self.before.deviceIndependentSize().height();new=self.after.deviceIndependentSize().height()
        self.group.setFixedHeight(round(old+(new-old)*self.progress))
        self.setGeometry(self.group.rect());self.update()
    def paintEvent(self,event):
        if self.before is None:return
        p=QPainter(self);p.fillRect(self.rect(),QColor(palette()['surface']))
        offset=round(self.width()*self.progress)*self.direction
        p.drawPixmap(-offset,0,self.before);p.drawPixmap(self.direction*self.width()-offset,0,self.after)
    def settle(self):
        if self.before is None:return
        self.before=self.after=None;self.hide()
        self.group.setMinimumHeight(0);self.group.setMaximumHeight(16777215)


def heading(text,*,page=False):
    label=QLabel(text)
    size,color=(14,'#393343') if page else (12,'#75618d')
    set_theme_style(label,FONT_CSS+f'font-size:{size}px;font-weight:600;color:{color};background:transparent;')
    return label


def page_link(text,slot):
    button=QPushButton(text)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    set_theme_style(button,'QPushButton{'+FONT_CSS+'font-size:12px;color:#393343;background:#f5f2f7;border:0;'
        'border-radius:7px;text-align:left;padding:7px 9px;}QPushButton:hover,QPushButton:focus{background:#e8dff0;}')
    row=QHBoxLayout(button);row.setContentsMargins(0,0,10,0);row.addStretch()
    arrow=QLabel('›');arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    set_theme_style(arrow,FONT_CSS+'font-size:14px;color:#75618d;background:transparent;');row.addWidget(arrow)
    button.clicked.connect(slot)
    return button


class ChatSettingsPane(QWidget):
    def __init__(self,chat,title,back):
        super().__init__(chat)
        self.chat=chat
        self.setObjectName('chat_settings_pane')
        set_theme_style(self,'QWidget#chat_settings_pane{background:#fcfafc;}')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout=self.layout_box=QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0);layout.setSpacing(8)
        top=QHBoxLayout();top.setContentsMargins(0,0,0,0);top.setSpacing(6)
        top.addWidget(chat_symbol('‹','返回',back));top.addWidget(heading(title,page=True),1);layout.addLayout(top)
        self.scroll=hide_scrollbars(QScrollArea())
        self.scroll.setWidgetResizable(True);self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        set_theme_style(self.scroll,'QScrollArea{background:transparent;border:0;}')
        body=QWidget()
        self.scroll.setWidget(body)
        body.setAutoFillBackground(False);self.scroll.viewport().setAutoFillBackground(False)
        self.body=QVBoxLayout(body);self.body.setContentsMargins(3,0,3,0);self.body.setSpacing(7)
        layout.addWidget(self.scroll,1)


class ChatSettingsPage(ChatSettingsPane):
    def __init__(self,chat):
        super().__init__(chat,'聊天设置',chat.return_to_chat)
        self.body.addWidget(heading('聊天服务'))
        self.service=SlidingSegments([('ChatGPT 套餐','chatgpt'),('自定义 API','custom')],compact=True)
        self.service.setProperty('largeCardPalette',True)
        self.body.addWidget(self.service)
        self.service.currentIndexChanged.connect(lambda _:chat.choose_service(self.service.currentData()))
        self.service_group=QWidget();self.body.addWidget(self.service_group)
        service_rows=QVBoxLayout(self.service_group);service_rows.setContentsMargins(0,0,0,0);service_rows.setSpacing(7)
        self.connection=ChatNotice();service_rows.addWidget(self.connection)
        self.custom=page_link('服务连接',lambda:chat.provider(from_settings=True))
        service_rows.addWidget(self.custom)
        self.account=QWidget();box=QVBoxLayout(self.account);box.setContentsMargins(0,0,0,0);box.setSpacing(6)
        model_row=QHBoxLayout();model_row.setSpacing(12);box.addLayout(model_row)
        self.model_label=QLabel('使用模型');model_row.addWidget(self.model_label)
        self.models=ChoiceCombo();self.models.setAccessibleName('选择 ChatGPT 模型');model_row.addWidget(self.models,1)
        self.model_label.setBuddy(self.models)
        self.models.currentIndexChanged.connect(self.choose_model)
        actions=QHBoxLayout();actions.setSpacing(8);box.addLayout(actions)
        self.connect_button=QPushButton('连接 ChatGPT');self.connect_button.setProperty('role','primary');self.connect_button.clicked.connect(chat.connect_account);actions.addWidget(self.connect_button,1)
        self.cancel_button=QPushButton('取消授权');self.cancel_button.clicked.connect(chat.cancel_account_job);actions.addWidget(self.cancel_button,1)
        self.disconnect=QPushButton('断开本机授权');self.disconnect.setProperty('role','danger');self.disconnect.clicked.connect(chat.disconnect_account);actions.addWidget(self.disconnect,1)
        service_rows.addWidget(self.account)
        self.service_slide=ServiceSlide(self.service_group,self.service);self._shown_source=None
        self.feedback=ChatNotice();self.body.addWidget(self.feedback)
        self.body.addSpacing(5)
        self.body.addWidget(heading('对话'))
        self.preferences=page_link('回复风格与历史',chat.open_chat_preferences);self.body.addWidget(self.preferences)
        self.body.addStretch()

    def choose_model(self,_):
        model=self.models.currentData()
        if model is not None:self.chat.choose_service('chatgpt',model)

    def hideEvent(self,event):
        self.service_slide.settle()
        super().hideEvent(event)

    def resizeEvent(self,event):
        self.service_slide.settle()
        super().resizeEvent(event)

    def sync(self,config,summary,connected):
        source=config.get('service','custom')
        locked=bool(self.chat.account_job)
        disconnecting=getattr(self.chat.account_job,'disconnecting',False)
        # A successful save echoes the selection synchronously. Reapplying the
        # same index with animate=False stopped the slider on its first frame.
        if self.service.currentData()!=source:
            with QSignalBlocker(self.service):
                self.service.setCurrentIndex(self.service.findData(source),False)
        sliding=(self._shown_source is not None and self._shown_source!=source and self.isVisible()
                 and self.service.animation.state()==self.service.animation.State.Running)
        before=(self.service_slide.after or PageFade.snapshot(self.service_group)) if sliding else None
        if not sliding:self.service_slide.settle()
        self._shown_source=source
        self.service.setEnabled(bool(config) and not self.chat.busy and not disconnecting)
        self.connection.setText(summary)
        self.custom.setVisible(source=='custom')
        self.account.setVisible(source=='chatgpt')
        self.connect_button.setText('重新连接 ChatGPT' if connected else '连接 ChatGPT')
        self.connect_button.setVisible(not locked)
        self.cancel_button.setVisible(locked and not disconnecting)
        self.disconnect.setVisible(connected and not locked)
        models=[('自动选择',''),*((label,key) for key,label in self.chat.chatgpt_models.items())]
        if config.get('chatgpt_model') and not any(key==config['chatgpt_model'] for _,key in models):
            label='原模型不可用' if self.chat.chatgpt_models else config['chatgpt_model']
            models.append((label,config['chatgpt_model']))
        blocked=self.models.blockSignals(True)
        if models!=[(self.models.itemText(i),self.models.itemData(i)) for i in range(self.models.count())]:
            self.models.clear()
            for title,key in models:self.models.addItem(title,key)
        self.models.setCurrentIndex(self.models.findData(config.get('chatgpt_model','')))
        self.models.blockSignals(blocked)
        self.model_label.setVisible(connected and len(models)>1 and not locked)
        self.models.setVisible(connected and len(models)>1 and not locked)
        if before is not None:self.service_slide.present(before)


class ChatPreferencesPage(ChatSettingsPane):
    def __init__(self,chat):
        super().__init__(chat,'回复风格与历史',chat.open_chat_settings)
        self.body.addWidget(heading('回复风格'))
        self.prompt=hide_scrollbars(QPlainTextEdit());self.prompt.setFixedHeight(82)
        set_theme_style(self.prompt,'QPlainTextEdit{'+FONT_CSS+'font-size:12px;color:#393343;background:#f5f2f7;'
            'border:1px solid #f5f2f7;border-radius:7px;padding:5px;}QPlainTextEdit:focus{border-color:#8b78a6;}')
        self.prompt.setAccessibleName('角色系统提示词');self.body.addWidget(self.prompt)
        self.body.addSpacing(5);self.body.addWidget(heading('发给模型的历史'))
        self.body.addWidget(ChatNotice('仅限制发送给模型的历史，已保存的记录会保留。'))
        self.count=IntegerField();self.count.setRange(2,200);self.count.setSuffix(' 条')
        self.chars=IntegerField();self.chars.setRange(1000,200000);self.chars.setSingleStep(1000);self.chars.setSuffix(' 字符')
        for title,field in (('消息上限',self.count),('字符上限',self.chars)):
            line=QHBoxLayout();line.setSpacing(12);label=QLabel(title);label.setBuddy(field)
            line.addWidget(label,1);field.setAccessibleName(title);field.setFixedWidth(182)
            line.addWidget(field);self.body.addLayout(line)
        self.status=ChatNotice();self.body.addWidget(self.status);self.body.addStretch()
        self.save_button=QPushButton('保存');self.save_button.setProperty('role','primary');self.save_button.setFixedSize(50,30)
        self.save_button.clicked.connect(self.save);self.layout_box.addWidget(self.save_button,0,Qt.AlignmentFlag.AlignRight)
        try:config=load_chat_config(chat.root)
        except OSError as error:
            config=CHAT_DEFAULT;self.status.setText(str(error));self.save_button.setEnabled(False)
        self.prompt.setPlainText(config['system_prompt'])
        self.count.setValue(config['history_messages']);self.chars.setValue(config['history_chars'])

    def save(self):
        try:save_chat_preferences(self.chat.root,self.prompt.toPlainText(),self.count.value(),self.chars.value())
        except OSError as error:self.status.setText('对话设置未保存。'+str(error));return
        self.chat.open_chat_settings()
        self.chat.settings_page.feedback.setText('对话设置已保存。')
