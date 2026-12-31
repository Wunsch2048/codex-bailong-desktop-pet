"""Current quota account and its local display name."""
from datetime import datetime

from PySide6.QtCore import Qt, QEvent, QPointF
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (QHBoxLayout, QPushButton, QScrollArea, QToolButton,
                               QVBoxLayout, QWidget, QLineEdit, QSizePolicy)
from data_page_motion import ReportSubpage
from quota_compare_ui import text_label
from theme_runtime import set_theme_style
from typography import FONT_CSS
from ui_theme import PANEL, PRIMARY, SELECTED, hide_scrollbars
from quota_names import names, display_names, MAX_NAME


class RenameButton(QToolButton):
    def __init__(self,parent):
        super().__init__(parent)
        self.setFixedSize(26,28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip('修改本机昵称')
        set_theme_style(self, f'QToolButton{{background:transparent;color:{PRIMARY};border:0;border-radius:6px;}}'
                             f'QToolButton:hover,QToolButton:focus{{background:{SELECTED};}}')

    def paintEvent(self,event):
        super().paintEvent(event)
        p=QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen=QPen(self.palette().buttonText().color(),1.35)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolygon([QPointF(x,y) for x,y in ((7,20),(8,16),(16,8),(19,11),(11,19))])
        p.drawLine(QPointF(14,10),QPointF(17,13))
        p.end()


def plan_label(plan):
    return {'plus':'Plus','pro':'Pro','prolite':'Pro Lite','team':'Team','free':'Free',
            'business':'Business','enterprise':'Enterprise','edu':'Edu'}.get(plan, '')


class QuotaAccountsPage(ReportSubpage):
    def __init__(self,parent,view):
        super().__init__(parent)
        self.setObjectName('quotaAccounts')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        set_theme_style(self,'QWidget#quotaAccounts{background:#fcfafc;}')
        self.view=view
        layout=QVBoxLayout(self)
        layout.setContentsMargins(3,3,3,3)
        layout.setSpacing(6)
        top=QHBoxLayout()
        self.back=QToolButton()
        self.back.setText('‹ 额度')
        self.back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back.setFixedHeight(27)
        set_theme_style(self.back,'QToolButton{'+FONT_CSS+
            f'font-size:11px;color:{PRIMARY};background:{PANEL};border:0;border-radius:6px;padding:3px 7px;}}'
            f'QToolButton:hover{{background:{SELECTED};}}')
        self.back.clicked.connect(self.go_back)
        top.addWidget(self.back)
        top.addStretch()
        layout.addLayout(top)
        self.area=QScrollArea()
        self.area.setWidgetResizable(True)
        hide_scrollbars(self.area)
        self.area.setMinimumSize(0,0)
        set_theme_style(self.area,'QScrollArea{border:0;background:transparent;}')
        layout.addWidget(self.area,1)
        self.cards={}
        self.editing=None
        self.editor=None
        self.renames={}
        self.sync()
        self.show_page()

    def sync(self):
        if self._returning:return
        history=self.view.ledger
        active=history.get('active')
        accounts=history.get('accounts',[])
        recovered=len(history.get('recovered',()))
        unassigned=bool(history.get('unassigned'))
        identity={a['id']:getattr(a,'identity','') for a in accounts}
        if self.editing is not None:
            owner,key=self.editing
            # Do not destroy an active input or its IME composition on a tick.
            if identity.get(owner)==key:return
            self.editing=None
        titles=display_names(accounts)
        key=(active,recovered,unassigned,
             [(a['id'],a['remaining'],a['plan'],a['reset_at']) for a in accounts],titles,identity)
        if key==getattr(self,'_content_key',None):return
        self._content_key=key
        bar=self.area.verticalScrollBar()
        offset=bar.value()
        body=QWidget()
        content=QVBoxLayout(body)
        content.setContentsMargins(0,0,0,0)
        content.setSpacing(6)
        content.addWidget(text_label('当前额度账号',14,True))
        self.cards={}
        self.renames={}
        self.editor=None
        if not active:
            waiting=text_label('暂未确认当前账号，已保留历史记录。')
            waiting.setWordWrap(True)
            content.addWidget(waiting)
        for row in accounts:
            owner=row['id']
            panel=QWidget()
            panel.setObjectName('quotaAccount')
            panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
            panel.setFixedHeight(59)
            card=QHBoxLayout(panel)
            card.setContentsMargins(9,5,5,5)
            card.setSpacing(2)
            labels=QVBoxLayout()
            card.addLayout(labels,1)
            labels.setSpacing(2)
            line=QHBoxLayout()
            line.setSpacing(4)
            name=titles[owner]
            state=plan_label(row['plan'])
            title=text_label('',12,True)
            title.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
            title.setMinimumWidth(0)
            title.setProperty('fullName',name)
            title.installEventFilter(self)
            mark=text_label(state,11,True)
            line.addWidget(title,1)
            line.addWidget(mark)
            labels.addLayout(line)
            end=datetime.fromtimestamp(row['reset_at']).strftime('%m/%d %H:%M')
            detail=f"余 {row['remaining']:g}%   {end} 重置"
            secondary=text_label(detail)
            labels.addWidget(secondary)
            for label in (title,mark,secondary):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True)
            panel.setAccessibleName('，'.join((name,state,detail)))
            if identity[owner]:
                rename=RenameButton(panel)
                rename.setAccessibleName('修改昵称，'+name)
                rename.setEnabled(getattr(self,'_open_editor',None) is None)
                rename.clicked.connect(lambda _,i=owner:self.edit(i))
                card.addWidget(rename)
                self.renames[owner]=rename
            set_theme_style(panel,f'QWidget#quotaAccount{{border-radius:8px;background:{PANEL};}}')
            content.addWidget(panel)
            self.cards[owner]=panel
            if getattr(self,'_open_editor',None)==owner and identity[owner]:
                self._build_editor(content,owner,identity[owner])
        if active:
            notes=['仅显示当前登录账号的额度历史。切回原账号后可继续查看。']
            if recovered:
                notes.append(f'已补回 {recovered} 个旧周期，仅供查看。')
            if unassigned:
                notes.append('无法确认账号的用量仍保留在总统计中。')
            for message in notes:
                note=text_label(message)
                note.setWordWrap(True)
                content.addWidget(note)
        content.addStretch()
        previous=self.area.takeWidget()
        if previous is not None:previous.deleteLater()
        self.area.setWidget(body)
        body.setAutoFillBackground(False)
        self.area.viewport().setAutoFillBackground(False)
        bar.setValue(offset)

    def eventFilter(self,obj,event):
        if event.type()==QEvent.Type.Resize and obj.property('fullName'):
            obj.setText(obj.fontMetrics().elidedText(obj.property('fullName'),Qt.TextElideMode.ElideMiddle,obj.width()))
        if (event.type()==QEvent.Type.KeyPress and obj is getattr(self,'editor',None)
                and event.key()==Qt.Key.Key_Escape):
            self.cancel_edit()
            return True
        # ReportSubpage follows the viewport, never an editor or child label.
        return super().eventFilter(obj,event) if obj is self.parentWidget() else False

    def _build_editor(self,content,owner,identity):
        self.editing=(owner,identity)
        alias,_=names().get(identity)
        line=QHBoxLayout()
        line.setSpacing(4)
        field=self.editor=QLineEdit()
        field.setMaxLength(MAX_NAME)
        field.setPlaceholderText('留空恢复默认名称')
        field.setAccessibleName('本机昵称')
        field.setMinimumWidth(0)
        field.setText(alias)
        field.setFixedHeight(29)
        field.installEventFilter(self)
        set_theme_style(field,'QLineEdit{'+FONT_CSS+'font-size:12px;color:#393343;background:#f5f0f8;border:1px solid #ded2e7;border-radius:6px;padding:2px 6px;}QLineEdit:focus{border-color:#8b78a6;}')
        field.returnPressed.connect(self.save_edit)
        line.addWidget(field,1)
        for label,slot in [('取消',self.cancel_edit),('保存',self.save_edit)]:
            action=QPushButton(label)
            action.setFixedSize(40,29)
            action.setCursor(Qt.CursorShape.PointingHandCursor)
            action.clicked.connect(slot)
            set_theme_style(action,'QPushButton{'+FONT_CSS+f'font-size:12px;color:{PRIMARY};background:{PANEL};border:0;border-radius:6px;}}'
                                   f'QPushButton:hover,QPushButton:focus{{background:{SELECTED};}}')
            line.addWidget(action)
        content.addLayout(line)
        self.error=text_label('昵称未保存，请检查本机数据目录。')
        self.error.hide()
        content.addWidget(self.error)

    def edit(self,owner):
        if owner!=self.view.ledger.get('active'):return
        if self.editing is not None:
            self.editor.setFocus()
            return
        self._open_editor=owner
        self._content_key=None
        self.sync()
        self._open_editor=None
        if self.editor is not None:
            self.area.ensureWidgetVisible(self.editor,0,8)
            self.editor.setFocus(Qt.FocusReason.OtherFocusReason)
            self.editor.selectAll()

    def cancel_edit(self):
        self.editing=None
        self._content_key=None
        self.sync()

    def save_edit(self):
        if not self.editing:return
        owner,identity=self.editing
        if not any(a['id']==owner and getattr(a,'identity','')==identity for a in self.view.ledger.get('accounts',[])):
            self.cancel_edit()
            return
        try:names().rename(identity,self.editor.text())
        except (OSError,ValueError):
            self.error.show()
            return
        self.view.update_selected()
        self.cancel_edit()
