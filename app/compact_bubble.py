"""Compact, accessible quota dials; full information remains in the details view."""
from settings_controls import play_animation
from theme_registry import color as theme_color
from theme_runtime import set_theme_style,theme_style_source
import math
import time
from PySide6.QtCore import Qt,QRectF,QSize,Signal,QTimer,QVariantAnimation,QEasingCurve,QAbstractAnimation
from PySide6.QtGui import QColor,QFont,QFontMetrics,QPainter,QPen,QTextLayout,QTextOption,QIcon,QPixmap,QPolygonF,QPalette
from PySide6.QtCore import QPointF,QEvent
from PySide6.QtWidgets import QWidget,QLabel,QHBoxLayout,QVBoxLayout,QToolButton,QApplication,QStackedWidget,QLayout
from panel_transition import PanelTransition
from surface_morph import PANEL_RADIUS
from codex_wordmark import CodexWordmarkButton
from status_indicator import StatusIndicator
from completion_badge import CompletionBadge,tones
from slot_motion import SlotMotion
from refresh_indicator import RefreshButton
from hover_hints import HeaderHints,context_description
from session_context import EMPTY as EMPTY_CONTEXT
from pet import Bubble
from enhanced_core import clean_text
from typography import FONT_FAMILIES,FONT_CSS,ui_font
from ui_theme import editor_stylesheet,PRIMARY,ACCENT,SELECTED,DISABLED
from reset_watch import epoch,local_time,schedule_text,account_reset_text,SOURCE_URL,pending_reset,schedule_key,locally_reset,reset_has_priority

INK=QColor(theme_color('#393343'));MUTED=QColor(theme_color('#706879'));PURPLE=QColor(theme_color('#8b78a6'))
GREEN=QColor(theme_color('#b3a5cb'));AMBER=QColor(theme_color('#915e74'));TRACK=QColor(theme_color('#e4dfea'))
CARD_HEIGHT=90
EXPANDED_WIDTH=360
EXPANDED_HEIGHT=480

def action_icon(kind,island=False):
    pixmap=QPixmap(32,32);pixmap.fill(Qt.GlobalColor.transparent)
    p=QPainter(pixmap);p.setRenderHint(QPainter.RenderHint.Antialiasing);p.scale(2,2)
    p.setPen(QPen(QColor(theme_color('#75618d')),1.5 if kind in ('details','compact','report') else 1.9,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
    if kind=='refresh':
        p.drawArc(QRectF(3,3,10,10),20*16,290*16)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(theme_color('#75618d')));p.drawPolygon(QPolygonF([QPointF(14,2.5),QPointF(14,7),QPointF(9.5,5)]))
    elif kind=='external':
        p.drawLine(9,3,13,3);p.drawLine(13,3,13,7);p.drawLine(7,9,13,3)
        p.drawPolyline(QPolygonF([QPointF(6,3),QPointF(3,3),QPointF(3,13),QPointF(13,13),QPointF(13,10)]))
    elif kind=='details':
        p.drawLine(3,4,10,4);p.drawLine(3,8,13,8);p.drawLine(3,12,10,12)
        p.drawPolyline(QPolygonF([QPointF(10,4),QPointF(14,8),QPointF(10,12)]))
    elif kind=='collapse':p.drawPolyline(QPolygonF([QPointF(3,10),QPointF(8,5),QPointF(13,10)]))
    elif kind=='compact':
        p.drawRoundedRect(QRectF(2,5,12,6),3,3)
    elif kind=='expand':
        p.drawLine(4,6,8,2);p.drawLine(8,2,12,6);p.drawLine(4,10,8,14);p.drawLine(8,14,12,10)
    elif kind=='close':p.drawLine(4,4,12,12);p.drawLine(12,4,4,12)
    elif kind=='report':
        p.drawRoundedRect(QRectF(3,2,10,12),2,2)
        p.drawLine(6,11,6,8);p.drawLine(9,11,9,5)
    elif kind=='book':
        p.setPen(QPen(QColor(theme_color('#75618d')),1.4,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(2,4),QPointF(5,3),QPointF(8,4),QPointF(11,3),QPointF(14,4),QPointF(14,11),QPointF(11,10),QPointF(8,11),QPointF(5,10),QPointF(2,11),QPointF(2,4)]))
        p.drawLine(8,4,8,11);p.drawLine(QPointF(6,13.5),QPointF(11,13.5));p.drawLine(QPointF(9,12),QPointF(11,13.5));p.drawLine(QPointF(11,13.5),QPointF(9,15))
    elif kind=='settings':
        p.drawEllipse(QRectF(4,4,8,8));p.drawEllipse(QRectF(6.5,6.5,3,3))
        for angle in range(0,360,45):
            a=math.radians(angle);p.drawLine(QPointF(8+4*math.cos(a),8+4*math.sin(a)),QPointF(8+6*math.cos(a),8+6*math.sin(a)))
    elif kind=='chat':
        p.drawRoundedRect(QRectF(2,3,12,9),2,2);p.drawLine(5,12,4,14);p.drawLine(4,14,8,12)
    elif kind=='web':
        p.drawEllipse(QRectF(2,2,12,12));p.drawEllipse(QRectF(5,2,6,12));p.drawLine(2,8,14,8)
    elif kind=='code':
        p.drawPolyline(QPolygonF([QPointF(5,4),QPointF(1,8),QPointF(5,12)]))
        p.drawPolyline(QPolygonF([QPointF(11,4),QPointF(15,8),QPointF(11,12)]));p.drawLine(9,3,7,13)
    elif kind=='pin':
        p.save();p.translate(8,8);p.rotate(40)
        p.drawLine(-3,-5,3,-5);p.drawLine(-2,-5,-2,-1);p.drawLine(2,-5,2,-1)
        p.drawPolyline(QPolygonF([QPointF(-2,-1),QPointF(-4,2),QPointF(4,2),QPointF(2,-1)]))
        p.drawLine(0,2,0,7);p.restore()
    elif kind=='move':
        p.drawLine(2,8,14,8);p.drawLine(8,2,8,14)
        for a,b,c in [(QPointF(4,6),QPointF(2,8),QPointF(4,10)),(QPointF(12,6),QPointF(14,8),QPointF(12,10)),(QPointF(6,4),QPointF(8,2),QPointF(10,4)),(QPointF(6,12),QPointF(8,14),QPointF(10,12))]:p.drawPolyline(QPolygonF([a,b,c]))
    p.end()
    if island:
        from theme_registry import palette
        tint=QPainter(pixmap);tint.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        tint.fillRect(pixmap.rect(),QColor(palette()['pillAccent']));tint.end()
    return QIcon(pixmap)

def action_button(kind,tip,text='',parent=None,hit_size=20,keyboard=False,under=False):
    button=RefreshButton(parent) if kind=='refresh' else QToolButton(parent)
    button.setObjectName('bubble_'+kind)
    if kind!='refresh':button.setProperty('themeIconKind',kind)
    if kind!='refresh':button.setIcon(action_icon(kind))
    button.setIconSize(QSize(16,16))
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus if keyboard else Qt.FocusPolicy.NoFocus);button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setToolTip(tip);button.setAccessibleName(tip)
    set_theme_style(button,'QToolButton{'+FONT_CSS+f'border:0;border-radius:6px;color:{PRIMARY};background:transparent;font-size:11px;padding:0;}}QToolButton:hover{{background:#f0eaf5;}}QToolButton:pressed{{background:#e0d3eb;}}QToolButton:checked{{background:{SELECTED};}}QToolButton:disabled{{color:{DISABLED};}}QToolButton:focus{{border:0;background:{SELECTED};}}')
    if text:
        button.setText(text);button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon if under else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        if under:button.setFixedSize(hit_size,36)
        else:button.setFixedHeight(28)
    else:button.setFixedSize(hit_size,hit_size)
    return button

def font(px,bold=False):
    return ui_font(px,bold)

def caption_brief(value):
    if '上次记录' in value:return '上次记录'
    if '暂不可用' in value:return '暂不可用'
    text=value.removeprefix('额度 · ').replace('会话记录','会话')
    if '待刷新' in text:return '待刷新 · '+text.split(' · ')[0].split(' ')[-1]
    return text

def reset_brief(value,now=None):
    stamp=epoch(value);now=time.time() if now is None else now
    if stamp is None:return '时间未提供'
    if stamp<=now:return '已到期 · 待刷新'
    return local_time(stamp)

def schedule_brief(snapshot):
    item=(snapshot or {}).get('scheduled')
    if snapshot is None:return '重置消息查询中…'
    if not item:return '额外重置 · 暂未公布'
    name='备用' if item.get('reset_type')=='banked' else '额外'
    stamp=epoch(item.get('scheduled'))
    if stamp is None:return name+'重置 · 时间待定'
    if stamp<=time.time():return name+' '+local_time(stamp)+' · 待确认'
    return name+' ≤ '+local_time(stamp)

class Summary(QWidget):
    """At most two lines; elision has a tooltip and an explicit expansion control."""
    expand=Signal()
    def __init__(self,text,width,parent=None):
        super().__init__(parent);self.text=text;self.setFixedWidth(width);self.setFont(font(12))
        self.setToolTip(text);self.setAccessibleName('Codex 状态：'+text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.line_height=max(18,QFontMetrics(self.font()).height()+2)
        self.lines=self.wrap(text,width);self.setFixedHeight(max(self.line_height,len(self.lines)*self.line_height))
    def wrap(self,text,width):
        text=text.replace('\n','  ')
        layout=QTextLayout(text,self.font());option=QTextOption();option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere);layout.setTextOption(option)
        layout.beginLayout();result=[]
        for index in range(2):
            line=layout.createLine()
            if not line.isValid():break
            line.setLineWidth(width);start=line.textStart();length=line.textLength()
            if index==1:result.append(QFontMetrics(self.font()).elidedText(text[start:],Qt.TextElideMode.ElideRight,width))
            else:result.append(text[start:start+length].rstrip())
        layout.endLayout();return result or ['等待 Codex 新消息']
    def paintEvent(self,event):
        p=QPainter(self);p.setFont(self.font());p.setPen(theme_color(INK))
        for i,line in enumerate(self.lines):p.drawText(QRectF(0,i*self.line_height,self.width(),self.line_height),Qt.AlignmentFlag.AlignVCenter,line)
    def mouseReleaseEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:self.expand.emit()

class StatusScroller(QLabel):
    """Persistent clipped viewport: old text moves up, new text enters below.

    A burst retains one latest pending message, not an ever-growing queue.
    Quota/token redraws never recreate this widget or restart its animation.
    """
    expand=Signal()
    conversationRequested=Signal(str)
    heightChanged=Signal()
    def __init__(self,width,parent=None):
        super().__init__('',parent);self.setFixedWidth(width);self.setFont(font(12));self.setTextFormat(Qt.TextFormat.PlainText)
        self.setCursor(Qt.CursorShape.PointingHandCursor);self.line_height=max(18,QFontMetrics(self.font()).height()+2)
        self.full=False;self.current='';self.incoming='';self.pending=None;self.progress=1.;self.initialized=False
        self.conversation_rows=False;self.extra=0;self.single_line=False;self.rows={};self.row_positions={}
        self.slot=SlotMotion(self)
        self.expanded_row=False;self.conversation_state=''
        self.context_hint=None
        self.conversation_title='';self.conversation_id='';self.completed=False;self.short_title='';self.title_width=0;self.title_suffix=''
        self.name_hovered=False;self.name_pressed=False;self._blocked_press=False;self.setMouseTracking(True)
        self.overflow=QToolButton(self);self.overflow.setObjectName('conversation_overflow');self.overflow.setFixedSize(26,20);self.overflow.setFocusPolicy(Qt.FocusPolicy.NoFocus);self.overflow.hide()
        set_theme_style(self.overflow,'QToolButton{'+FONT_CSS+'color:#514360;background:#eee8f3;border:0;border-radius:5px;font-size:11px;}QToolButton:hover{background:#e4dbea;}')
        self.animation=QVariantAnimation(self);self.animation.setDuration(300);self.animation.setStartValue(0.);self.animation.setEndValue(1.)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutCubic);self.animation.valueChanged.connect(self._advance);self.animation.finished.connect(self._finish)
        self._from_height=self._to_height=self.line_height;self._scroll_distance=self.line_height+4
        self.setFixedHeight(self.line_height)
    # QLabel's cached text hint does not describe our animated viewport. The
    # outer layout must follow its current height, not a previous two-line hint.
    def sizeHint(self):return QSize(self.width(),self.height())
    def minimumSizeHint(self):return self.sizeHint()
    def hasHeightForWidth(self):return False
    def lines_for(self,text,extra=None):
        width=self.width()-(30 if (self.extra if extra is None else extra) else 0)-2
        if self.single_line:return [QFontMetrics(self.font()).elidedText(text,Qt.TextElideMode.ElideRight,max(1,width-self.text_left()-4))]
        text=text.replace('\n','  ');layout=QTextLayout(text,self.font());option=QTextOption();option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere);layout.setTextOption(option)
        layout.beginLayout();lines=[]
        while True:
            line=layout.createLine()
            if not line.isValid():break
            line.setLineWidth(width);start=line.textStart();length=line.textLength()
            if not self.full and len(lines)==1:
                lines.append(QFontMetrics(self.font()).elidedText(text[start:],Qt.TextElideMode.ElideRight,self.width()));break
            lines.append(text[start:start+length].rstrip())
        layout.endLayout();return lines or ['等待 Codex 新消息']
    def _set_height(self,value):
        height=round(float(value))
        if height!=self.height():self.setFixedHeight(height);self.heightChanged.emit()
        self.overflow.move(self.width()-26,max(0,(self.height()-20)//2))
    def resizeEvent(self,event):
        self.overflow.move(self.width()-26,max(0,(self.height()-20)//2))
        for row in self.rows.values():row.setFixedWidth(max(1,self.width()-(30 if self.extra else 0)))
        self.layout_title()
        super().resizeEvent(event)
    def text_left(self):return max(self.title_width,getattr(self,'column_width',0))+22 if self.conversation_title else 0
    def set_session_context(self,reading):
        hint=(self.conversation_title,reading) if self.conversation_title else None
        if self.context_hint==hint:return
        self.context_hint=hint
        self.setAccessibleDescription(context_description(reading) if hint else '')
        hints=getattr(self.window(),'inline_explanations',None)
        if hints:hints.refresh_target(self)
        bounds=self.transition_regions()
        region=bounds.get('context' if self.expanded_row else 'divider')
        if region is not None:self.update(region.toAlignedRect())
    def _align_titles(self):
        # Share the divider only for similar lengths. Never reserve a long blank
        # column beside a short name on the compact surface.
        widths=[r.title_width for r in self.rows.values()]
        shared=max(widths) if len(widths)==2 and max(widths)-min(widths)<=24 else 0
        for row in self.rows.values():
            if shared!=getattr(row,'column_width',0):row.column_width=shared;row.update()
    def layout_title(self):
        if not self.conversation_title:self.title_width=0;return
        from conversation_roster import title_keywords
        metrics=QFontMetrics(font(12,not self.expanded_row));budget=max(40,self.width()-76) if self.expanded_row else min(112,round(self.width()*.42))
        self.short_title=metrics.elidedText(self.conversation_title if self.expanded_row else title_keywords(self.conversation_title),Qt.TextElideMode.ElideMiddle,max(1,budget-metrics.horizontalAdvance(self.title_suffix)))+self.title_suffix
        self.title_width=metrics.horizontalAdvance(self.short_title)
        if not self.expanded_row and isinstance(self.parentWidget(),StatusScroller):self.parentWidget()._align_titles()
    def set_conversations(self,items,extra=0,full=False,metadata=None):
        """Each session owns its text clock; the parent animates only row layout."""
        items=items[:2];keys=[sid for sid,text in items]
        old_keys=list(self.rows);changed_mode=self.full!=full or not self.conversation_rows
        outgoing={}
        if not self.conversation_rows and self.initialized and not full and not self.full and len(keys)==1 and self.height()==self.line_height:
            outgoing[keys[0]]=self.slot.snapshot(self._draw_row)
            self.slot.finish()
        if not changed_mode and self.isVisible() and len(old_keys)==len(keys) and old_keys!=keys:
            # Capture each displaced slot before reusing/removing its widgets.
            # A quick second page turn starts from the actual in-flight image.
            for i,old in enumerate(old_keys):
                if old!=keys[i]:
                    row=self.rows[old]
                    outgoing[keys[i]]=row.slot.snapshot(row._draw_row)
        self.conversation_rows=True;self.full=full;self.extra=extra
        metadata=metadata or {}
        joined='\n'.join((metadata.get(sid,{}).get('title','')+' · '+text).strip(' ·') for sid,text in items);super().setText(joined)
        self.setToolTip(joined);self.setAccessibleName('Codex 状态：'+joined)
        for sid in old_keys:
            if sid not in keys:
                row=self.rows.pop(sid);row.animation.stop();row.hide();row.deleteLater()
        start={sid:row.y() for sid,row in self.rows.items()}
        row_stride=43 if full else self.line_height
        for index,(sid,text) in enumerate(items):
            row=self.rows.get(sid)
            if row is None:
                row=StatusScroller(self.width(),self);row.single_line=True
                row.expand.connect(self.expand.emit);row.conversationRequested.connect(self.conversationRequested.emit);self.rows[sid]=row
                start[sid]=index*row_stride
                row.move(0,start[sid])
            row.setFixedWidth(max(1,self.width()-(30 if extra else 0)))
            info=metadata.get(sid,{})
            row.expanded_row=full;row.row_last=index==len(items)-1;row.conversation_state=info.get('state','')
            row.conversation_id=sid;row.conversation_title=info.get('title','');row.completed=info.get('state')=='complete';row.title_suffix='';row.layout_title()
            row.set_session_context(info.get('context',EMPTY_CONTEXT))
            row.set_status(text,full)
            row.setAccessibleName((row.conversation_title+' · '+text).strip(' ·'));row.show();row.update()
        self.rows={sid:self.rows[sid] for sid in keys}
        names=[row.short_title for row in self.rows.values()]
        for sid,row in self.rows.items():
            if row.conversation_title and names.count(row.short_title)>1:
                row.title_suffix=' '+sid[-3:];row.layout_title()
        self._align_titles()
        for sid,frame in outgoing.items():
            row=self.rows[sid]
            row._blocked_press |= row.name_pressed
            row.name_pressed=row.name_hovered=False
            row.slot.start(frame,205 if full else 180)
        self.current=self.incoming=joined;self.pending=None;self.initialized=True
        target=max(1,len(items))*(43 if full else self.line_height)+(9 if full else 0)
        if old_keys!=keys or changed_mode or not self.isVisible():
            # A fixed-height list swaps slots together. An existing
            # row sliding to its new slot would cross the incoming row.
            swap_slots=target==self.height()
            self.animation.stop()
            self.row_positions={
                sid:(index*row_stride if swap_slots else start[sid],index*row_stride)
                for index,sid in enumerate(keys)
            }
            self._from_height=self.height();self._to_height=target
            if self.isVisible() and not changed_mode and not swap_slots:
                self.progress=0.;play_animation(self.animation)
            else:self._advance(1.)
        self.overflow.raise_();self.update()
    def clear_conversations(self):
        if not self.conversation_rows:return
        if not self.full and not self.expanded_row and len(self.rows)==1 and self.height()==self.line_height:
            row=next(iter(self.rows.values()))
            self.slot.start(row.slot.snapshot(row._draw_row),direction=-1)
        self.animation.stop()
        for row in self.rows.values():row.animation.stop();row.hide();row.deleteLater()
        self.rows={};self.row_positions={};self.conversation_rows=False;self.initialized=False
    def _height(self,*texts):
        height=43 if self.expanded_row else max(len(self.lines_for(t)) for t in texts)*self.line_height
        self._from_height=self._to_height=height;self._scroll_distance=height+4;self._set_height(height)
    def set_status(self,text,full=False):
        changed_mode=self.full!=full;self.full=full
        same=text==self.text();super().setText(text);self.setToolTip(text);self.setAccessibleName('Codex 状态：'+text)
        if not self.initialized or changed_mode or not self.isVisible():
            self.animation.stop();self.current=self.incoming=text;self.pending=None;self.progress=1.;self.initialized=True;self._height(text);self.update();return
        if same:return
        if self.animation.state()==QAbstractAnimation.State.Running:
            self.pending=text;return
        self._start(text)
    def _start(self,text):
        if text==self.current:return
        self.incoming=text;self.pending=None
        self._from_height=self.height();self._to_height=43 if self.expanded_row else len(self.lines_for(text))*self.line_height
        # Freeze travel distance for this transition: changing viewport height
        # must not also change the text's speed or create a second resize phase.
        self._scroll_distance=self.line_height+2 if self.expanded_row else max(self._from_height,len(self.lines_for(self.current))*self.line_height)+4
        self.progress=0.;play_animation(self.animation);self.update()
    def _advance(self,value):
        self.progress=float(value)
        self._set_height(self._from_height+(self._to_height-self._from_height)*self.progress)
        for sid,(start,end) in self.row_positions.items():
            if sid in self.rows:self.rows[sid].move(0,round(start+(end-start)*self.progress))
        self.update()
    def _finish(self):
        self.current=self.incoming;self.progress=1.;self._set_height(self._to_height);self.update()
        pending=self.pending;self.pending=None
        if pending is not None and pending!=self.current:QTimer.singleShot(0,self._continue_latest)
    def _continue_latest(self):
        if self.animation.state()!=QAbstractAnimation.State.Running and self.text()!=self.current:self._start(self.text())
    def offsets(self):
        distance=self._scroll_distance
        return -self.progress*distance,(1-self.progress)*distance
    def hideEvent(self,event):
        self.slot.finish()
        self.name_hovered=False;self.name_pressed=False
        for row in self.rows.values():
            row.animation.stop();row.current=row.incoming=row.text();row.pending=None;row.progress=1.
        super().hideEvent(event)
    def paintEvent(self,event):
        if self.conversation_rows:return
        p=QPainter(self)
        self.slot.paint(p,self._draw_row)
        if self.expanded_row and not getattr(self,'row_last',False):
            from theme_registry import palette
            p.setPen(QColor(palette()['track']))
            p.drawLine(1,self.height()-1,self.width()-1,self.height()-1)
        p.end()
    def _draw_row(self,p):
        p.setClipRect(0,0,self.width()-(30 if self.extra else 0),self.height(),Qt.ClipOperation.IntersectClip)
        p.setFont(self.font());p.setPen(theme_color(INK))
        if self.expanded_row:
            self._paint_expanded_row(p);return
        # Session titles are the link. Only the status text carries urgency.
        from theme_registry import palette
        colors=palette()
        if self.completed or self.conversation_state=='waiting':
            role='success' if self.completed else 'warning'
            detail=tones(role)[0]
        else:detail=colors['ink'] if self.conversation_title else colors['muted']
        left=self.text_left()
        if self.conversation_title:
            if self.name_hovered or self.name_pressed:
                p.setRenderHint(QPainter.RenderHint.Antialiasing);p.setPen(QPen(QColor(theme_color('#806095' if self.name_pressed else '#a087b3')),1))
                p.setBrush(QColor(theme_color('#c5add9' if self.name_pressed else '#dfcfeb')));p.drawRoundedRect(QRectF(1,1,left-17,self.height()-2),4,4)
            offset=1 if self.name_pressed else 0
            title_font=font(12,True);title_font.setUnderline(self.name_hovered or self.name_pressed)
            p.setFont(title_font);p.setPen(QColor(colors['ink' if self.name_pressed else 'accentText']))
            p.drawText(QRectF(5+offset,offset,self.title_width,self.height()),Qt.AlignmentFlag.AlignVCenter,self.short_title)
            self._paint_context_ring(p,left,colors)
        p.setFont(self.font());p.setPen(QColor(detail));p.setClipRect(left,0,max(0,self.width()-left-(30 if self.extra else 0)),self.height(),Qt.ClipOperation.IntersectClip)
        def draw(text,y):
            for i,line in enumerate(self.lines_for(text)):p.drawText(QRectF(left,y+i*self.line_height,self.width()-left,self.line_height),Qt.AlignmentFlag.AlignVCenter,line)
        if self.animation.state()==QAbstractAnimation.State.Running:
            old_y,new_y=self.offsets();draw(self.current,old_y);draw(self.incoming,new_y)
        else:draw(self.current,0)
    def _paint_context_ring(self,p,left,colors):
        value=self.context_hint[1] if self.context_hint else EMPTY_CONTEXT
        fraction=value.fraction
        # An eleven-pixel dial replaces the old divider. Keep the same slot
        # while awaiting a sample so the status never shifts on first data.
        center=QPointF(left-8.5,self.height()/2)
        circle=QRectF(center.x()-4.6,center.y()-4.6,9.2,9.2)
        p.save();p.setRenderHint(QPainter.RenderHint.Antialiasing);p.setBrush(Qt.BrushStyle.NoBrush)
        if fraction is None:
            p.setPen(QPen(QColor(colors['muted']),1.25,Qt.PenStyle.DotLine))
            p.drawEllipse(circle)
        else:
            p.setPen(QPen(QColor(colors['track']),1.8))
            p.drawEllipse(circle)
            p.setPen(QPen(QColor(colors['warning' if value.near else 'accentText']),1.8,
                          Qt.PenStyle.SolidLine,Qt.PenCapStyle.FlatCap))
            p.drawArc(circle,90*16,-round(fraction*360*16))
        p.restore()
    def _on_name(self,point):
        if self.expanded_row:return bool(self.conversation_id and self.conversation_title and self.rect().contains(point.toPoint()))
        return bool(self.conversation_id and self.conversation_title and self.rect().contains(point.toPoint()) and 0<=point.x()<self.text_left()-16)
    def transition_regions(self):
        """Semantic text bounds shared by the normal/detail morph, in local space."""
        if self.expanded_row:
            width=QFontMetrics(ui_font(11,True)).horizontalAdvance('上下文 100%')+6 if self.conversation_title else 0
            bounds=dict(title=QRectF(1,5,max(1,self.width()-65),17),
                        detail=QRectF(1,22,max(1,self.width()-2-width),16),
                        badge=QRectF(max(0,self.width()-58),5,58,16))
            if width:bounds['context']=QRectF(self.width()-width,22,width-1,16)
            return bounds
        left=self.text_left()
        return dict(title=QRectF(5,0,max(0,left-21),self.height()),
                    divider=QRectF(left-16,0,15,self.height()) if left else QRectF(),
                    detail=QRectF(left,0,max(1,self.width()-left),self.height()))
    def _paint_expanded_row(self,p):
        from theme_registry import palette
        from conversation_roster import LABELS
        colors=palette();p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.name_hovered or self.name_pressed:
            p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(colors['selected' if self.name_pressed else 'panel']))
            p.drawRoundedRect(QRectF(self.rect()),5,5)
        bounds=self.transition_regions();p.setFont(font(12));p.setPen(QColor(colors['ink']))
        p.drawText(bounds['title'],Qt.AlignmentFlag.AlignVCenter,self.short_title)
        tag='等待协作' if self.incoming=='正在等待其他聊天' else LABELS.get(self.conversation_state,'待命')
        if self.completed:tag='待查看'
        p.setFont(ui_font(11,True));tw=min(58,QFontMetrics(p.font()).horizontalAdvance(tag)+10)
        tagrect=QRectF(self.width()-tw,5,tw,16)
        role='success' if self.completed else 'warning' if self.conversation_state=='waiting' else 'accentText'
        fg,bg=tones(role)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(bg));p.drawRoundedRect(tagrect,6,6)
        p.setPen(QColor(fg));p.drawText(tagrect,Qt.AlignmentFlag.AlignCenter,tag)
        if 'context' in bounds:
            value=self.context_hint[1] if self.context_hint else EMPTY_CONTEXT
            p.setPen(QColor(colors['warningText' if value.near else 'accentText' if value.fraction is not None else 'muted']))
            p.drawText(bounds['context'],Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,'上下文 '+value.percent)
        p.save();p.setClipRect(bounds['detail'],Qt.ClipOperation.IntersectClip);p.setFont(font(11));p.setPen(QColor(colors['muted']))
        def draw(text,offset):
            text=QFontMetrics(p.font()).elidedText(text.replace('\n',' '),Qt.TextElideMode.ElideRight,int(bounds['detail'].width()))
            p.drawText(bounds['detail'].translated(0,offset),Qt.AlignmentFlag.AlignVCenter,text)
        if self.animation.state()==QAbstractAnimation.State.Running:
            old_y,new_y=self.offsets();draw(self.current,old_y);draw(self.incoming,new_y)
        else:draw(self.current,0)
        p.restore()
    def mouseMoveEvent(self,event):
        hovered=self._on_name(event.position())
        if hovered!=self.name_hovered:self.name_hovered=hovered;self.update()
        super().mouseMoveEvent(event)
    def leaveEvent(self,event):
        self.name_hovered=False;self.update();super().leaveEvent(event)
    def mousePressEvent(self,event):
        self._blocked_press=self.slot.previous is not None
        if self._blocked_press:
            self.name_pressed=False;event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and self._on_name(event.position()):
            self.name_pressed=True;self.name_hovered=True;self.update();event.accept();return
        super().mousePressEvent(event)
    def mouseReleaseEvent(self,event):
        was_pressed=self.name_pressed;self.name_pressed=False;self.update()
        if self._blocked_press or self.slot.previous is not None:
            self._blocked_press=False;event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            if self._on_name(event.position()) and was_pressed:
                self.conversationRequested.emit(self.conversation_id)
            elif was_pressed:return
            elif not self.full:self.expand.emit()

class QuotaDial(QWidget):
    """240 degree dial; its lower opening is the quota window legend."""
    def __init__(self,window,caption='',alternate=False,parent=None):
        super().__init__(parent);self.window=dict(window);self.caption=caption;self.alternate=alternate
        self.setFixedHeight(CARD_HEIGHT);self.setMinimumWidth(106)
        value=window.get('remaining');self.remaining=value
        self.name=str(window.get('name','额度'))
        percent=f'{value:g}%' if value is not None else '未提供'
        full=f'{self.name} · 剩余 {percent}\n{account_reset_text(window.get("resetsAt"))}（北京时间）\n{caption}'
        self.setToolTip(full);self.setAccessibleName(self.name+'剩余额度');self.setAccessibleDescription(full)
    def sizeHint(self):return QSize(116,CARD_HEIGHT)
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(theme_color('#f5f2f7')));p.drawRoundedRect(QRectF(self.rect()),11,11)
        cx=self.width()/2;rect=QRectF(cx-26,5,52,52)
        p.setPen(QPen(TRACK,4.5,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap));p.drawArc(rect,210*16,-240*16)
        value=self.remaining
        color=AMBER if value is not None and value<=15 else GREEN if self.alternate else PURPLE
        if value is not None and value>0:
            p.setPen(QPen(color,4.5,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
            p.drawArc(rect,210*16,-round(240*16*max(0,min(100,value))/100))
        p.setFont(font(17,True));p.setPen(theme_color(color if value is not None and value<=15 else INK))
        p.drawText(QRectF(3,17,self.width()-6,24),Qt.AlignmentFlag.AlignCenter,f'{value:g}%' if value is not None else '—')
        p.setFont(font(11,True));p.setPen(theme_color(INK))
        p.drawText(QRectF(3,47,self.width()-6,15),Qt.AlignmentFlag.AlignCenter,self.name+'剩余')
        p.setFont(font(11));p.setPen(theme_color(AMBER if epoch(self.window.get('resetsAt')) and epoch(self.window.get('resetsAt'))<=time.time() else MUTED))
        text=reset_brief(self.window.get('resetsAt'))
        text_width=QFontMetrics(p.font()).horizontalAdvance(text);left=(self.width()-text_width-15)/2
        # A vector clock avoids thin/missing Unicode reset glyphs in font fallback.
        clock_color=p.pen().color();p.setPen(QPen(clock_color,1.6,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap));p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(left,70,10,10));p.drawLine(QPointF(left+5,72.5),QPointF(left+5,75));p.drawLine(QPointF(left+5,75),QPointF(left+7.5,76.5))
        p.drawText(QRectF(left+15,65,text_width+1,20),Qt.AlignmentFlag.AlignVCenter,text)

from reset_card import ResetCard as Announcement

def source_button(parent=None,compact=False):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtCore import QUrl
    button=QToolButton(parent);button.setText('Resets' if compact else 'Codex Resets');button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setIcon(action_icon('external'));button.setIconSize(QSize(13,13));button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    set_theme_style(button,'QToolButton{'+FONT_CSS+'font-size:11px;color:#75618d;border:0;padding:0;background:transparent;} QToolButton:hover{color:#514360;}')
    button.setToolTip('来源：Codex Resets（第三方）\n点击打开原始公告；预计时间不等于账户额度已到账。')
    button.setAccessibleName('打开 Codex Resets 第三方公告来源')
    button.clicked.connect(lambda:QDesktopServices.openUrl(QUrl(SOURCE_URL)));return button

class CompactBubble(Bubble):
    def event(self,event):
        result=super().event(event)
        if event.type()==QEvent.Type.DevicePixelRatioChange and hasattr(self,'_owner'):
            owner=self.owner_pet()
            if owner and hasattr(owner,'request_display_reflow'):owner.request_display_reflow()
        return result

    def nativeEvent(self,event_type,message):
        from native_window_style import preserve_layered_style
        if preserve_layered_style(self,event_type,message):return True,0
        return super().nativeEvent(event_type,message)
    reportRequested=Signal()
    quotaCompareRequested=Signal()
    refreshAllRequested=Signal()
    quotaRefreshRequested=Signal()
    resetRefreshRequested=Signal()
    tokenRefreshRequested=Signal()
    tokenRangeChanged=Signal(str)
    settingsRequested=Signal()
    chatRequested=Signal()
    shortcutRequested=Signal()
    codexRequested=Signal()
    conversationRequested=Signal(str)
    optionRequested=Signal(str,bool)
    modeChanged=Signal(str)
    dataBusyChanged=Signal(str,bool)
    def __init__(self,owner=None):
        super().__init__();self._owner=owner;self.setParent(owner,self.windowFlags())
        self.report=None;self.inline_explanations=HeaderHints(self);QApplication.instance().installEventFilter(self.inline_explanations)
        self._details_cache=None;self._details_cache_until=0.;self._details_navigation=False;self._details_key=None;self._status_headers={};self._deck_cache={};self._navigation_widget=None
        self._edge_compact=False;self._pending_edge_compact=None
        self.content=QWidget(self);self.content.setLayout(self.layout);self.content.setFixedWidth(268);self.content.show()
        self.setFixedWidth(268);self.layout.setContentsMargins(10,6,10,6);self.layout.setSpacing(3)
        self.layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.setFont(font(12));set_theme_style(self,'QLabel{'+FONT_CSS+'font-weight:500;color:#393343;font-size:12px;background:transparent;}')
        self.windows=[];self.status='已启动，正在连接 Codex…';self._speech_text='';self.heading='白龙 · Codex 桌面伙伴'
        self.quota_caption='额度加载中…';self.quota_previous=False;self.reset_snapshot=None;self.reset_feed_error=False;self.reset_error_details=None
        self.show_quota=True;self.enabled=True;self.expanded=False
        self.bubble_mode='auto';self.auto_compact=False;self._minimal_normal_open=False;self._last_compact_surface=None
        self.last_task_update=time.monotonic();self.codex_open=None
        self._manual_grace_until=0.;self._pending_mode=None;self._pending_navigation=None
        self.quota_busy=False;self.reset_busy=False;self.pinned=True;self.wandering=True;self.movement_locked=False
        self.quota_refresh_button=None;self.reset_refresh_buttons=[];self.token_refresh_buttons=[];self.token_busy=False
        self.refresh_busy=False
        self.refresh_button=action_button('refresh','刷新额度、Token 与重置公告',parent=self.content,hit_size=28)
        self.refresh_button.setObjectName('bubble_refresh_all');self.refresh_button.clicked.connect(self.request_refresh_all)
        self.refresh_button.hide()
        self.token_snapshot=None;self.dashboard_page='tokens';self.deck=None;self.quota_summary_card=None;self.today_tokens_card=None;self.live_today_value=None;self.live_rate_card=None;self._active_reset_key=None;self._ring_values={}
        self.token_range='all';self.detail_tab='quota';self.details_tabs=None;self.detail_scroll={}
        self._chart_entry=False;self._plot_resume=None
        from conversation_roster import ConversationRoster
        self.roster=ConversationRoster();self._roster_pending=False;self.session_contexts={}
        self._short_status_timer=QTimer(self)
        self._short_status_timer.setSingleShot(True)
        self._short_status_timer.timeout.connect(self.refresh_status)
        self.panel_page='status';self._editor_origin=None;self._editor_positioned=False;self.editor_stack=QStackedWidget(self);self.editor_stack.hide();self.editor_title=None
        self.editor_stack.setObjectName('integrated_contents')
        set_theme_style(self.editor_stack,editor_stylesheet(FONT_CSS))
        palette=QPalette()
        for role,color in ((QPalette.ColorRole.WindowText,'#393343'),(QPalette.ColorRole.Text,'#393343'),(QPalette.ColorRole.ButtonText,'#514360'),(QPalette.ColorRole.Window,'#f5f2f7'),(QPalette.ColorRole.Base,'#fcfafc'),(QPalette.ColorRole.Button,'#eee7f5'),(QPalette.ColorRole.Highlight,'#dacbe8'),(QPalette.ColorRole.HighlightedText,'#352840'),(QPalette.ColorRole.PlaceholderText,'#786d84')):
            palette.setColor(role,QColor(theme_color(color)))
        self.editor_stack.setPalette(palette)
        self.status_indicator=StatusIndicator(self.content)
        self.status_indicator.roster=self.roster
        self._completion_badge=None
        self.island=None;self.minimal_quota=None;self.shortcut_button=None;self.capsule_action='chatgpt';self._quota_reset_requested=None;self._card_press=None;self._card_dragged=False
        self.status_indicator.changed.connect(self._refresh_island_status)
        self.size_transition=PanelTransition(self)
        self.size_transition.animation.finished.connect(self._apply_pending_mode)
        self.size_transition.animation.finished.connect(self._flush_edge_compact)
        self._redrawing=False;self._fitting_height=False;self.status_view=StatusScroller(248,self);self.status_view.expand.connect(self.toggle_details)
        self.status_view.conversationRequested.connect(self.conversationRequested.emit)
        self.status_view.overflow.clicked.connect(self.cycle_conversations)
        self.status_view.heightChanged.connect(self._status_height_changed)
        self.status_view.animation.finished.connect(self._status_height_finished)
        self.size_transition.animation.finished.connect(self._refresh_today)
        self.setWindowTitle('白龙增强版 · 状态气泡');self.redraw()
    def clear(self,keep_header=None):
        # The compact shared widgets must outlive a small-screen scroll wrapper.
        self._status_body_layout=None;self._status_scroll=None
        self._task_count=None;self._task_dot=None
        self.status_view.setParent(self.content)
        if self._details_cache is not None:
            self._details_cache.setParent(self.content);self._details_cache.hide()
        live=getattr(self,'live_rate_card',None)
        from shiboken6 import isValid
        if not isValid(live):self.live_rate_card=None;live=None
        if live is not None:
            preserve=self.panel_page=='status' and not self.is_minimal() and not self.is_island() and not self.size_transition.preparing
            live.roll.begin_rebuild(preserve);live.begin_rebuild(preserve)
            live.setParent(self.content);live.hide()
        today=getattr(self,'today_tokens_card',None)
        if today is not None and isValid(today):
            today.roll.begin_rebuild(self.panel_page=='status' and not self.is_minimal() and not self.is_island() and not self.size_transition.preparing)
            today.setParent(self.content);today.hide()
        else:self.today_tokens_card=None
        from island_widgets import QuotaSatellite
        old=next((w for w in self.content.findChildren(QuotaSatellite) if w.isVisibleTo(self.content)),None)
        resume=getattr(old,'_reveal_resume_ms',None)
        self._quota_reveal_state=None if old is None else (self._last_compact_surface,old.reveal.pending,old.reveal.progress,old.reveal.animation.currentTime() if resume is None else resume,old.reveal.animation.state()==QAbstractAnimation.State.Running or resume is not None)
        # Headers are rebuilt; the tiny task animation must keep its clock.
        self._plot_resume=None;self.deck=None;self.quota_summary_card=None
        self.shortcut_button=None
        for widget in self.content.findChildren(QWidget):
            if widget.isVisible() and type(widget).__name__=='TokenPlot' and widget.reveal.animation.state()==QAbstractAnimation.State.Running:
                self._plot_resume=widget.reveal.animation.currentTime()
        for deck in self._deck_cache.values():
            deck.setParent(self.content);deck.hide()
        self.island=None;self._island_quota=None;self._island_layout_key=None;self.minimal_quota=None;self._status_title=None;self._header=None;self._completion_badge=None;self.status_indicator.set_island(False)
        if keep_header is None:
            self.status_indicator.hide();self.status_indicator.setParent(self.content)
            self.refresh_button.hide();self.refresh_button.setParent(self.content)
        while self.layout.count():
            widget=self.layout.takeAt(0).widget()
            if widget is self.editor_stack:widget.hide()
            elif widget and widget is not self.status_view and widget is not keep_header:
                widget.hide()
                if widget is not self._details_cache and widget is not live and widget not in self._status_headers.values() and widget is not self._navigation_widget:widget.deleteLater()
    def add(self,widget):
        target=getattr(self,'_status_body_layout',None) or self.layout
        target.addWidget(widget);widget.show();return widget
    def _begin_status_body(self):
        if self.expanded_height()>=440:return
        from PySide6.QtWidgets import QScrollArea,QFrame
        from ui_theme import hide_scrollbars
        area=hide_scrollbars(QScrollArea(self.content));area.setObjectName('expanded_status_scroll')
        area.setFrameShape(QFrame.Shape.NoFrame);area.setWidgetResizable(True)
        area.setStyleSheet('QScrollArea{border:0;background:transparent;}')
        body=QWidget();body.setObjectName('expanded_status_body');body.setStyleSheet('background:transparent;')
        layout=QVBoxLayout(body);layout.setContentsMargins(0,0,0,0);layout.setSpacing(0)
        area.setWidget(body);self.layout.addWidget(area);area.show()
        self._status_scroll=area;self._status_body_layout=layout
    def label(self,text):
        label=QLabel(text);label.setTextFormat(Qt.TextFormat.PlainText);label.setWordWrap(True);return self.add(label)
    def toggle_details(self):
        if self.report and self.report.requested and self.report._animating:
            self._pending_navigation=('toggle',None);return
        if self.size_transition.running:self._pending_navigation=('toggle',None);self._pending_mode=None;return
        if self.panel_page!='status':self.collapse_to_normal();return
        self.size_transition.begin();self.expanded=not self.expanded;self._details_navigation=True
        try:self.redraw()
        finally:self._details_navigation=False
        self.size_transition.commit()
    def show_status(self,expanded=True):
        if self.size_transition.running:self._pending_navigation=('status',expanded);self._pending_mode=None;return
        self.size_transition.begin()
        self.panel_page='status';self.expanded=expanded;self._editor_origin=None;self._editor_positioned=False
        self._editing_flags(False);self.redraw();self.size_transition.commit()
    def return_to_status(self):
        if self.size_transition.running:self._pending_navigation=('return',None);self._pending_mode=None;return
        if self.panel_page=='status':return
        origin=self._editor_origin or dict(expanded=False,bubble_mode=self.bubble_mode,auto_compact=self.auto_compact,
                                           minimal_normal_open=self._minimal_normal_open)
        self.size_transition.begin();self.panel_page='status';self.expanded=origin['expanded']
        self.bubble_mode=origin['bubble_mode'];self.auto_compact=origin['auto_compact']
        self._minimal_normal_open=origin.get('minimal_normal_open',False)
        self._editor_origin=None;self._editor_positioned=False;self._manual_grace_until=time.monotonic()+15
        self._editing_flags(False);self.redraw();self.size_transition.commit()
    def collapse_to_normal(self):
        if self.bubble_mode=='minimal' or self._edge_compact:self.open_normal_from_minimal()
        else:self.set_mode('auto')
    def show_explanations(self):
        from detail_sections import explanation_page
        if getattr(self,'_explanation_page',None) is None:self._explanation_page=explanation_page(self)
        self.show_page('help',self._explanation_page)
        for area in self._explanation_page.findChildren(__import__('PySide6.QtWidgets',fromlist=['QScrollArea']).QScrollArea):area.verticalScrollBar().setValue(0)
    def _task_layout_changed(self):
        view=self.status_view
        if self.panel_page!='status' or self.is_compact() or not view.isVisible():return False
        selected,_=self.roster.selection(self.status_indicator.unread)
        if self.expanded:
            target=43 if self._speech_text else max(1,len(selected))*43+9
            return view.full and view.height()!=target
        text=self._speech_text or ('等待 Codex 新消息' if self.roster.items else self.status)
        lines=len(selected) if selected and not self._speech_text else len(view.lines_for(text,extra=0))
        return view.height()!=lines*view.line_height
    def show_page(self,key,widget):
        if self.size_transition.running:self._pending_navigation=(key,widget);self._pending_mode=None;return
        # Settings uses the same linked report morph as expanded status.
        if self.report and key!='settings':self.report.dismiss()
        self.size_transition.begin()
        entering=self.panel_page=='status'
        if entering:self._editor_origin=dict(expanded=self.expanded,bubble_mode=self.bubble_mode,
                                             auto_compact=self.auto_compact,minimal_normal_open=self._minimal_normal_open)
        if entering and key in ('chat','settings','help') and not self.expanded:
            # Measure the real default status layout behind the transition,
            # including current task rows and screen constraints.
            self.expanded=True;self.redraw()
        if key=='help' and self.panel_page!='help':self._help_height=self.content.height()
        if self.editor_stack.indexOf(widget)<0:self.editor_stack.addWidget(widget)
        self.editor_stack.setCurrentWidget(widget);widget.show();self.panel_page=key;self.expanded=True
        if entering:self._editor_positioned=False
        self._editing_flags(True);self.redraw();self.size_transition.commit()
    def _editing_flags(self,editing):
        owner=self.owner_pet();dialog=getattr(owner,'settings_dialog',None)
        if dialog is not None:
            visit=getattr(dialog,'begin_visit' if editing and self.panel_page=='settings' else 'end_visit',None)
            if visit:visit()
        if self.panel_page!='settings' and dialog is not None and getattr(dialog,'draft',None) is not None:
            from theme_registry import THEME_KEYS
            if getattr(owner,'_theme_preview',None) is not None or any(k in dialog.draft.dirty for k in THEME_KEYS):dialog.end_theme_preview()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating,not editing)
        through=bool(getattr(self.owner_pet(),'settings',{}).get('mouse_through',False)) and not editing
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,through)
        if self.windowHandle():self.windowHandle().setFlag(Qt.WindowType.WindowTransparentForInput,through)
    def navigation(self):
        if self._navigation_widget is not None:
            toolbar=self._navigation_widget;tabs=self._navigation_segments
            blocked=tabs.blockSignals(True);tabs.setCurrentIndex(tabs.findData(self.panel_page),False);tabs.blockSignals(blocked)
            for kind,value in (('pin',self.pinned),('move',self.wandering)):
                button=toolbar.findChild(QToolButton,'bubble_'+kind)
                blocked=button.blockSignals(True);button.setChecked(value);button.blockSignals(blocked)
                button.setFocusPolicy(Qt.FocusPolicy.StrongFocus if self.panel_page!='status' else Qt.FocusPolicy.NoFocus)
                if kind=='move':
                    button.setEnabled(not self.movement_locked)
                    button.setToolTip('移动已锁定，请在设置中解除锁定' if self.movement_locked else '切换桌面自由移动')
            return toolbar
        from settings_controls import SlidingSegments
        toolbar=QWidget();toolbar.setObjectName('detail_shortcuts');toolbar.setFixedHeight(47)
        actions=QHBoxLayout(toolbar);actions.setContentsMargins(0,3,0,10);actions.setSpacing(5)
        tabs=SlidingSegments([('状态','status'),('聊天','chat'),('设置','settings')],compact=True)
        tabs.setFixedHeight(28);tabs.setProperty('largeCardPalette',True);tabs.layout().setSpacing(2)
        tabs.setObjectName('main_navigation');tabs.setCurrentIndex(tabs.findData(self.panel_page),False)
        for key,b in tabs.buttons.items():
            b.setObjectName('bubble_'+('details' if key=='status' else key))
            set_theme_style(b,theme_style_source(b).replace('QToolButton:checked{color:#393343;}',f'QToolButton:checked{{color:{PRIMARY};}}'))
        tabs.currentIndexChanged.connect(lambda index:self.return_to_status() if tabs.currentData()=='status' else
            self.chatRequested.emit() if tabs.currentData()=='chat' else self.settingsRequested.emit())
        actions.addWidget(tabs,1);self._navigation_segments=tabs
        for kind,text,tip,key,value in [('pin','置顶','切换始终置顶','on_top',self.pinned),('move','移动','切换桌面自由移动','wandering',self.wandering)]:
            shortcut=action_button(kind,tip,keyboard=self.panel_page!='status',hit_size=25);shortcut.setCheckable(True);shortcut.setChecked(value)
            shortcut.setAccessibleName(text);shortcut.setProperty('headerActionHint','置顶' if key=='on_top' else '移动')
            shortcut.toggled.connect(lambda checked,k=key:self.optionRequested.emit(k,checked));actions.addWidget(shortcut)
            if key=='wandering' and self.movement_locked:shortcut.setEnabled(False);shortcut.setToolTip('移动已锁定，请在设置中解除锁定')
        self._navigation_widget=toolbar
        return toolbar
    def _redraw_editor(self):
        self._redrawing=True
        self._last_compact_surface=None
        self.layout.setContentsMargins(13,9,13,11);self.layout.setSpacing(0)
        if self.layout.indexOf(self.editor_stack)<0:
            if self.details_tabs:self.detail_scroll={key:area.verticalScrollBar().value() for key,area in self.details_tabs.areas.items()}
            self.quota_refresh_button=None;self.reset_refresh_buttons=[];self.token_refresh_buttons=[]
            self.clear();self.details_tabs=None;self.status_view.hide()
            header=QWidget(self.content);header.setFixedHeight(27);row=QHBoxLayout(header);row.setContentsMargins(0,0,0,0);row.setSpacing(6)
            row.addWidget(self.status_indicator);self.status_indicator.show()
            self.editor_title=QLabel();self.editor_title.setFont(font(13,True))
            set_theme_style(self.editor_title,FONT_CSS+'font-size:13px;font-weight:600;color:#393343;background:transparent;')
            row.addWidget(self.editor_title)
            self._completion_badge=CompletionBadge(self.status_indicator,header)
            row.addWidget(self._completion_badge);row.addStretch(1)
            codex=action_button('external','打开 Codex',keyboard=True,hit_size=25);codex.setObjectName('open_codex');codex.clicked.connect(lambda:self.codexRequested.emit());row.addWidget(codex)
            self.editor_codex_button=codex
            close=action_button('collapse','收起到正常卡片',keyboard=True,hit_size=26);close.clicked.connect(self.collapse_to_normal);row.addWidget(close)
            self.add(header);self.add(self.navigation());self.add(self.editor_stack)
        self.editor_title.setText('白龙 '+({'chat':'聊天','settings':'设置','help':'使用说明'}.get(self.panel_page,'详情')))
        self.editor_codex_button.setVisible(self.panel_page=='chat')
        tabs=getattr(self,'_navigation_segments',None)
        if tabs:
            blocked=tabs.blockSignals(True);tabs.setCurrentIndex(tabs.findData(self.panel_page));tabs.blockSignals(blocked)
        for button in self.findChildren(QToolButton):
            if button.objectName() in ('bubble_chat','bubble_settings'):
                button.setChecked(button.objectName()=='bubble_'+self.panel_page)
            elif button.objectName() in ('bubble_pin','bubble_move'):
                button.blockSignals(True);button.setChecked(self.pinned if button.objectName()=='bubble_pin' else self.wandering);button.blockSignals(False)
                if button.objectName()=='bubble_move':button.setEnabled(not self.movement_locked)
        self.content.setFixedWidth(self.card_width(EXPANDED_WIDTH))
        self.editor_stack.setFixedHeight(max(120,self.editor_height()-94))
        self._redrawing=False;self._fit_height()
        owner=self.owner_pet()
        if self.host_visible():self.show()
        self._position_now()

    def select_dashboard(self,page):
        if page not in ('tokens','reset'):return
        if page==self.dashboard_page:
            if self.deck:self.deck.tabs.buttons[page].setChecked(True)
            self._sync_today_selection()
            return
        self.dashboard_page=page
        if self.deck and self.deck.isVisible():
            deck=self.deck;deck.token_busy=self.token_busy;deck.reset_busy=self.reset_busy;deck.set_page(page)
        else:self._chart_entry=True;self.redraw()
        self._sync_today_selection()
    def _sync_today_selection(self):
        if self.today_tokens_card:self.today_tokens_card.set_selected(self.dashboard_page=='tokens' and self.token_range=='day')
        menu=getattr(self.deck,'range_menu',None)
        if menu:
            blocked=menu.blockSignals(True);menu.setCurrentIndex(menu.findData(self.token_range));menu.blockSignals(blocked)
            menu.animate_caption(menu.currentText())
    def select_token_range(self,period):
        from token_calendar import TOKEN_RANGES
        if period in TOKEN_RANGES:
            if period==self.token_range:
                if self.deck and self.dashboard_page=='tokens':
                    button=self.deck.content.range_buttons.get(period)
                    if button:button.setChecked(True)
                self._sync_today_selection()
                return
            self.token_range=period
            if self.deck and self.deck.isVisible():
                self.deck.token_range=period
                if 'tokens' in self.deck.pages:self.deck.pages['tokens'].set_period(period)
            else:self._chart_entry=True;self.redraw()
            self._sync_today_selection();self.tokenRangeChanged.emit(period)
    def show_today_tokens(self):
        self.select_dashboard('tokens');self.select_token_range('day')
    def show_quota_details(self):
        self.detail_tab='quota';self.show_status(True)
    def show_reset_details(self):
        self.detail_tab='reset';self.show_status(True)
    def request_refresh_all(self):
        if self.refresh_busy:return
        self.set_refresh_busy(True);self.refreshAllRequested.emit()
    def set_refresh_busy(self,busy):
        self.refresh_busy=bool(busy);self.refresh_button.set_busy(self.refresh_busy)
        if self.shortcut_button and self.capsule_action=='refresh':self.shortcut_button.set_busy(self.refresh_busy)
        self.refresh_button.setToolTip('正在刷新额度、Token 与重置公告…' if busy else '刷新额度、Token 与重置公告')
    def finish_refresh(self,success=True):
        self.refresh_busy=False;self.refresh_button.finish(success)
        if self.shortcut_button and self.capsule_action=='refresh':self.shortcut_button.finish(success)
        text='额度、Token 与重置公告已刷新' if success else '数据刷新失败，保留上次记录，点击重试'
        if success=='partial':
            failures=getattr(self,'refresh_failures',('reset',))
            labels={'quota':'额度','token':'Token','reset':'重置公告'}
            text='部分已刷新，'+'、'.join(name for key,name in labels.items() if key in failures)+'未更新'
            if failures==('reset',) and self.reset_error_details:
                text='额度、Token 已刷新，'+self.reset_error_details.get('message','重置公告暂不可用')
        self.refresh_button.setToolTip(text);self.refresh_button.setAccessibleDescription(text)
    def set_quota_busy(self,busy):
        changed=self.quota_busy!=bool(busy)
        self.quota_busy=bool(busy)
        if changed:self.dataBusyChanged.emit('quota',self.quota_busy)
    def set_reset_busy(self,busy):
        changed=self.reset_busy!=bool(busy)
        self.reset_busy=bool(busy)
        if changed:self.dataBusyChanged.emit('reset',self.reset_busy)
    def set_token_busy(self,busy):
        changed=self.token_busy!=bool(busy)
        self.token_busy=bool(busy)
        if changed:self.dataBusyChanged.emit('token',self.token_busy)
    def _status_heading(self):
        indicator=self.status_indicator
        key=indicator.glyph_key()
        if key=='ask':return indicator.request_text()
        return {'done':'待查看','pause':'已中断','offline':'未连接'}.get(key,'Codex')
    def _refresh_badge(self):
        if self._completion_badge is not None:
            self._completion_badge.refresh()
            self.inline_explanations.refresh_target(self._completion_badge)
    def _update_header(self):
        """Use the actual header width for both first layout and live updates."""
        title=getattr(self,'_status_title',None);header=getattr(self,'_header',None)
        if title is None or header is None:return
        heading=self._status_heading()
        active=sum(v['state'] in ('thinking','working','responding','waiting') for v in self.roster.items.values())
        active=max(active,int(self.status_indicator.active))
        count=f'{active} 个会话正在进行' if heading=='Codex' and active>1 else ''
        # Up to four header actions and the layout gaps are reserved before
        # measuring the title. This stays identical across first paint/update.
        margins=self.layout.contentsMargins();inner=self.content.width()-margins.left()-margins.right()
        actions=sum(button.width() for button in self._header_actions)
        gap=header.layout().spacing();available=inner-actions-gap*(len(self._header_actions)+1)
        cluster=title.parentWidget();item_gap=cluster.layout().spacing()
        icon_width=self.status_indicator.width()+item_gap
        self._refresh_badge()
        badge_space=self._completion_badge.width()+item_gap
        text_budget=max(1,available-icon_width-badge_space-2)
        role={'ask':'warning','offline':'danger','done':'success'}.get(self.status_indicator.glyph_key(),'accentText')
        wordmark=heading=='Codex' and text_budget>=CodexWordmarkButton.MARK_WIDTH
        metrics=QFontMetrics(font(12,True));text=metrics.elidedText(heading,Qt.TextElideMode.ElideRight,text_budget)
        # Permanent title and badge slots keep the icon and actions anchored.
        title.setFixedWidth(min(text_budget+2,CodexWordmarkButton.SLOT_WIDTH))
        title.set_heading(text,wordmark,role)
        cluster.setFixedSize(icon_width+title.width()+badge_space,26)
        title.setToolTip('\n'.join(filter(None,(heading,count,'点击打开 Codex'))))
        title.setAccessibleName('；'.join(filter(None,(heading,count,'点击打开 Codex'))))
        header.layout().activate()
    def set_session_contexts(self,readings):
        if readings==self.session_contexts:return
        self.session_contexts=readings
        if self.panel_page!='status' or self.is_compact():return
        if self.size_transition.running or self.size_transition.preparing:
            self.size_transition.status_deferred=True;return
        for sid,row in self.status_view.rows.items():
            row.set_session_context(readings.get(sid,EMPTY_CONTEXT))
    def _refresh_conversation_rows(self):
        self._short_status_timer.stop()
        if self.expanded and getattr(self,'_task_count',None) is not None:
            active=sum(v['state'] in ('thinking','working','responding','waiting') for v in self.roster.items.values())
            self._task_count.setText(f'{active} 个进行中' if active else '暂无进行中任务')
            if self.status_indicator.glyph_key()=='ask':
                self._task_count.setText(f'{max(1,int(self.status_indicator.waiting))} 个待操作')
            if getattr(self,'_task_dot',None) is not None:
                self._task_dot.setVisible(bool(active))
                color='#b18e62' if self.status_indicator.glyph_key()=='ask' else '#506e66'
                if self._task_dot.property('dotColor')!=color:
                    self._task_dot.setProperty('dotColor',color)
                    set_theme_style(self._task_dot,f'background:{color};border-radius:3px;')
        self.status_view.expanded_row=self.expanded
        if self._speech_text:
            self.status_view.clear_conversations();self.status_view.extra=0;self.status_view.overflow.hide()
            self.status_view.set_status(self._speech_text,self.expanded);return
        now=time.monotonic()
        selected,extra=self.roster.selection(self.status_indicator.unread,now)
        expiries=[v['short_status'][1] for v in selected if 'short_status' in v and v['short_status'][1]>now
                  and v['text']!=self.roster.items[v['session']]['text']]
        if expiries:self._short_status_timer.start(max(1,math.ceil((min(expiries)-now)*1000)))
        self.status_view.extra=extra
        self.status_view.overflow.setText('+'+str(extra));self.status_view.overflow.setVisible(bool(extra))
        self.status_view.overflow.setAccessibleName(f'另有 {extra} 个会话，点击切换显示')
        from conversation_roster import LABELS
        if selected:
            if not self.roster.page and len(selected)==2 and selected[0]['state']=='complete' and selected[1]['state']!='complete':
                selected=selected[::-1]
            rows=[(v['session'],'已完成' if v['state']=='complete' else clean_text(v['text'],80)) for v in selected]
            metadata={v['session']:dict(title=clean_text(v['title'],160),state=v['state'],
                        context=self.session_contexts.get(v['session'],EMPTY_CONTEXT)) for v in selected}
            self.status_view.set_conversations(rows,extra,self.expanded,metadata)
        else:
            self.status_view.clear_conversations()
            self.status_view.set_status('等待 Codex 新消息' if self.roster.items else self.status,self.expanded)
            if self.expanded:self.status_view._set_height(52)
    def refresh_status(self):
        """Keep static cards and chart clocks alive for text-only changes."""
        if self.size_transition.running or self.size_transition.preparing:
            self.size_transition.status_deferred=True;return
        if self.panel_page!='status':self._refresh_badge();return
        if self.is_minimal():return
        if self.is_island():
            if self.island is None:self.redraw();return
            self._refresh_island_caption();return
        title=getattr(self,'_status_title',None)
        if title is None or not self.status_view.isVisible():
            self.redraw();return
        if not self.size_transition.preparing and self._task_layout_changed():
            self.size_transition.begin(status_layout=True)
            self._update_header();self._refresh_conversation_rows();self._fit_height()
            self.size_transition.commit(preserve_reveals=True);return
        self._update_header()
        self._refresh_conversation_rows()
        self.setAccessibleName(self.heading+'；'+self.status)
    def _details_revision(self):
        import json
        snapshot=self.token_snapshot
        tokens=None if snapshot is None else {key:snapshot.get(key) for key in ('unavailable','all_total','total','partial')}
        return json.dumps((self.windows,self.quota_caption,tokens,self.reset_snapshot,self.reset_feed_error,self.reset_error_details),sort_keys=True,ensure_ascii=False,default=str)
    def _status_header(self):
        header=self._status_headers.get(self.expanded)
        if header is None:
            header=QWidget(self.content);header.setObjectName('status_header');header.setFixedHeight(27 if self.expanded else 26);row=QHBoxLayout(header);row.setContentsMargins(0,0,0,0);row.setSpacing(6 if self.expanded else 2)
            title=CodexWordmarkButton();title.setObjectName('open_codex');title.setFont(font(12,True))
            title.setFixedHeight(26)
            title.setFocusPolicy(Qt.FocusPolicy.NoFocus);title.setCursor(Qt.CursorShape.PointingHandCursor)
            set_theme_style(title,'QToolButton{'+FONT_CSS+'font-size:12px;color:#75618d;border:0;padding:0;background:transparent;text-align:left;}QToolButton:hover{color:#8b78a6;}')
            title.setAccessibleName('打开 Codex');title.clicked.connect(lambda:self.codexRequested.emit())
            self._status_title=title
            name_group=QWidget(header);name_group.setObjectName('codex_heading');name_group.setFixedHeight(26)
            name_row=QHBoxLayout(name_group);name_row.setContentsMargins(0,0,0,0);name_row.setSpacing(3)
            name_row.addWidget(title,0,Qt.AlignmentFlag.AlignVCenter)
            header.completions=CompletionBadge(self.status_indicator,name_group)
            name_row.addWidget(header.completions,0,Qt.AlignmentFlag.AlignVCenter)
            name_row.addStretch(1)
            row.addWidget(name_group);row.addStretch(1)
            self.refresh_button.setFixedSize(26,26);self.quota_refresh_button=self.refresh_button;row.addWidget(self.refresh_button);self.refresh_button.show()
            report_button=action_button('report','打开 / 收起数据面板',hit_size=26);report_button.setObjectName('bubble_report')
            report_button.clicked.connect(self.reportRequested.emit);row.addWidget(report_button)
            compact_target='minimal' if self.bubble_mode=='minimal' or self._edge_compact else 'mini'
            mini=action_button('compact','收起到极简模式' if compact_target=='minimal' else '收起到胶囊模式',hit_size=26)
            mini.setObjectName('bubble_compact');mini.clicked.connect(self.compact_requested)
            if not self.expanded:row.addWidget(mini)
            else:mini.setParent(header);mini.hide()
            button=action_button('collapse' if self.expanded else 'details','收起详情' if self.expanded else '展开完整状态、来源与重置说明',hit_size=26)
            button.setObjectName('bubble_details')
            button.clicked.connect(self.toggle_details);row.addWidget(button)
            header._status_parts=(title,name_group,report_button,mini,button)
            self._status_headers[self.expanded]=header
        title,name_group,report_button,mini,button=header._status_parts
        self._completion_badge=header.completions
        name_group.layout().insertWidget(0,self.status_indicator,0,Qt.AlignmentFlag.AlignVCenter);self.status_indicator.show()
        header.layout().insertWidget(2,self.refresh_button);self.refresh_button.show()
        self.quota_refresh_button=self.refresh_button
        self._status_title=title
        compact_target='minimal' if self.bubble_mode=='minimal' or self._edge_compact else 'mini'
        mini.setToolTip('收起到极简模式' if compact_target=='minimal' else '收起到胶囊模式')
        mini.setAccessibleName(mini.toolTip());mini.setVisible(not self.expanded)
        self._header=header;self._header_actions=[self.refresh_button,report_button,button] if self.expanded else [self.refresh_button,report_button,mini,button]
        for target,hint in zip(self._header_actions,('刷新','数据','收回') if self.expanded else ('刷新','数据','收起','详情')):
            target.setProperty('headerActionHint',hint)
        self.add(header);self._update_header()
    def status_hover_plot(self):
        if self.panel_page!='status' or self.is_compact() or not self.show_quota or self.dashboard_page!='tokens':return None
        deck=self.deck
        if deck is not None and deck.expanded==self.expanded and deck.page=='tokens' and deck.token_range==self.token_range:
            return deck.content.plot
        return None
    def redraw(self):
        if self.size_transition.running:self.size_transition.deferred=True;return
        if not self.size_transition.preparing and self._task_layout_changed():
            self.size_transition.begin(status_layout=True);self.redraw();self.size_transition.commit(preserve_reveals=True);return
        plot=self.status_hover_plot()
        retained=None
        if plot is not None and (not self.size_transition.preparing or plot in self.size_transition.status_hovers):
            if plot.keep_hover_during_layout():retained=self.deck
        if not self._details_navigation:
            for old in self._deck_cache.values():
                if old is not self.deck:old.deleteLater()
            self._deck_cache.clear()
            if retained is not None:self._deck_cache[self.expanded]=retained
        # Keep at most one prepared details subtree across a pure size toggle.
        # Only fields used by this subtree and time boundaries invalidate it.
        # Task/live-rate refreshes must not rebuild unchanged detail widgets.
        if self._details_cache is not None and (self._details_key!=self._details_revision() or time.time()>=self._details_cache_until):
            old=self._details_cache;self._details_cache=None
            if old is not self.details_tabs:old.deleteLater()
        if self.panel_page!='status':self._redraw_editor();return
        if self.is_minimal():self._redraw_minimal();return
        if self.is_island():self._redraw_island();return
        # Ordinary updates replace several visible child widgets. Keep the
        # last composed frame until the replacement layout is ready to paint.
        atomic_refresh = (
            self.enabled and self.isVisible()
            and self.host_visible() and not self.size_transition.preparing
            and self.updatesEnabled()
        )
        if atomic_refresh:
            self.setUpdatesEnabled(False)
        try:
            self._redraw_status_card()
        finally:
            if atomic_refresh:
                self.setUpdatesEnabled(True)
            if retained is not None and not self.size_transition.preparing:
                plot.settle_hover_layout()
        if atomic_refresh and self.isVisible():
            self.repaint()

    def _redraw_status_card(self):
        self._last_compact_surface=None
        self.inline_explanations.preserve_for_rebuild()
        self._redrawing=True
        old_scroll=getattr(self,'_status_scroll',None)
        outer_scroll=old_scroll.verticalScrollBar().value() if old_scroll is not None and not self._details_navigation else 0
        if self.details_tabs:
            self.detail_scroll={key:area.verticalScrollBar().value() for key,area in self.details_tabs.areas.items()}
        self.details_tabs=None
        side_margin=13 if self.expanded else 10
        self.layout.setContentsMargins(side_margin,9 if self.expanded else 8,side_margin,11 if self.expanded else 10)
        self.layout.setSpacing(0 if self.expanded else 5)
        width=self.card_width(EXPANDED_WIDTH) if self.expanded else self.normal_card_width()
        self.content.setFixedWidth(width)
        self.status_view.setFixedWidth(width-(26 if self.expanded else 20))
        # An ordinary data rebuild reuses this exact header. Taking it out
        # of the layout needn't hide its controls or end a pending press.
        header=self._status_headers.get(self.expanded)
        reuse=header is not None and header is self._header and not self.size_transition.preparing
        self.clear(keep_header=header if reuse else None)
        self.quota_refresh_button=None;self.reset_refresh_buttons=[];self.token_refresh_buttons=[]
        self._status_header()
        if self.expanded:
            self.add(self.navigation())
            self._begin_status_body()
            caption=QWidget();caption.setObjectName('detail_status_title');caption.setFixedHeight(22)
            caption_row=QHBoxLayout(caption);caption_row.setContentsMargins(0,0,0,5);caption_row.setSpacing(3)
            label=QLabel('当前任务');set_theme_style(label,FONT_CSS+'font-size:12px;font-weight:600;color:#393343;background:transparent;');caption_row.addWidget(label,1)
            self._task_dot=QWidget();self._task_dot.setFixedSize(6,6)
            set_theme_style(self._task_dot,'background:#506e66;border-radius:2px;');caption_row.addWidget(self._task_dot,0,Qt.AlignmentFlag.AlignVCenter)
            self._task_count=QLabel();set_theme_style(self._task_count,FONT_CSS+'font-size:11px;color:#706879;background:transparent;');caption_row.addWidget(self._task_count)
            self.add(caption)
        self._refresh_conversation_rows()
        self.add(self.status_view)
        if self.show_quota:
            # Only a new/resolved announcement changes the default front card;
            # routine status, quota and token updates preserve manual switching.
            from dashboard_cards import CardDeck
            from quota_summary import QuotaSummary,TodayTokens
            pending=pending_reset(self.reset_snapshot);key=(schedule_key(pending),locally_reset(self.reset_snapshot)) if pending else None
            if key!=self._active_reset_key:
                self.dashboard_page='reset' if reset_has_priority(self.reset_snapshot) else 'tokens';self._active_reset_key=key
            from quota_history import visible_quota_change
            settings=getattr(self.owner_pet(),'settings',{})
            warning=None if self.quota_previous else visible_quota_change(self.token_snapshot,self.windows,decline_threshold=settings.get('quota_decline_threshold',10),
                                   increase_threshold=settings.get('quota_increase_threshold',15))
            container=QWidget(self.content)
            gap=self.card_pixels(8)
            columns=max(0,width-2*side_margin-gap)
            left_width=round(columns*29/60)
            right_width=columns-left_width
            bottom_padding=10 if self.expanded else 0
            stack=QVBoxLayout(container);stack.setContentsMargins(0,0,0,bottom_padding);stack.setSpacing(gap)
            cards=QWidget(container);row=QHBoxLayout(cards);row.setContentsMargins(0,0,0,0);row.setSpacing(gap);stack.addWidget(cards)
            quota=QuotaSummary(self.windows,self.quota_caption,parent=cards,progress_cache=self._ring_values,anomaly=warning,expanded=self.expanded);self.quota_summary_card=quota;quota.expand.connect(self.show_quota_details)
            quota.anomalyRequested.connect(self.quotaCompareRequested.emit)
            quota.setFixedHeight(self.card_pixels(quota.height()))
            footer_height=self.card_pixels(24 if self.expanded else 22)
            cards.setFixedHeight(quota.height());container.setFixedHeight(quota.height()+footer_height+gap+bottom_padding)
            quota.setFixedWidth(left_width);quota.resetDue.connect(self._quota_reset_due);row.addWidget(quota,1)
            self.ring_kinds=['quota']*len(quota.items)+['time','tokens']
            deck=self._deck_cache.get(self.expanded)
            if deck is not None and (deck.page!=self.dashboard_page or deck.token_range!=self.token_range):
                deck.deleteLater();deck=None
            if deck is None:
                deck=CardDeck(self.dashboard_page,self.token_snapshot,self.reset_snapshot,self.reset_error_details or self.reset_feed_error,self.reset_busy,parent=cards,token_busy=self.token_busy,token_range=self.token_range,expanded=self.expanded)
                deck.reset_details_requested.connect(self.show_reset_details)
                deck.selected.connect(self.select_dashboard)
                deck.token_range_changed.connect(self.select_token_range)
                self._deck_cache[self.expanded]=deck
            if deck is not None and getattr(getattr(deck.content,'plot',None),'_hold_hover_layout',False):
                deck.refresh_held_plot(self.token_snapshot,self.reset_snapshot,self.reset_error_details or self.reset_feed_error)
            self.deck=deck;deck.set_surface_scale(self.card_pixels);deck.setFixedWidth(right_width)
            row.addWidget(deck,1,Qt.AlignmentFlag.AlignTop);deck.show()
            daily=self.today_tokens_card
            if daily is None:
                daily=TodayTokens(self.token_snapshot,parent=container);self.today_tokens_card=daily;daily.activated.connect(self.show_today_tokens)
            else:daily.setParent(container)
            daily.set_selected(self.dashboard_page=='tokens' and self.token_range=='day')
            from live_rate_ui import LiveRateCard
            footer=QWidget(container);footer.setObjectName('status_footer');footer_row=QHBoxLayout(footer);footer_row.setContentsMargins(0,0,0,0);footer_row.setSpacing(gap)
            if getattr(self,'live_rate_card',None) is None:self.live_rate_card=LiveRateCard(getattr(self,'live_output_rate',None),footer)
            else:
                self.live_rate_card.setParent(footer)
                self.live_rate_card.set_data(getattr(self,'live_output_rate',self.live_rate_card.value))
            self.live_rate_card.expanded=self.expanded;self.live_rate_card.setFixedSize(left_width,footer_height)
            footer_row.addWidget(self.live_rate_card,1);self.live_rate_card.show()
            daily.setFixedSize(right_width,footer_height)
            daily.compact=True;daily.expanded=self.expanded;footer_row.addWidget(daily,1);daily.show();stack.addWidget(footer);self.add(container)
            if self.expanded:
                from detail_sections import DetailsTabs
                if self._details_cache is None:
                    # QTabWidget must settle its tab/scrollbar sizing before
                    # adopting the hidden preparation root. Early parenting
                    # leaves a narrow tab bar until the first live show.
                    self._details_cache=DetailsTabs(self);self._details_key=self._details_revision()
                    now=time.time();due=[(int(now//60)+1)*60]
                    pending=pending_reset(self.reset_snapshot)
                    stamps=[w.get('resetsAt') for w in self.windows]+([pending.get('scheduled')] if pending else [])
                    due.extend(stamp for value in stamps if (stamp:=epoch(value)) is not None and stamp>now)
                    self._details_cache_until=min(due)
                self.details_tabs=self._details_cache
                index=self.details_tabs.keys.index(self.detail_tab) if self.detail_tab in self.details_tabs.keys else 0
                self.details_tabs._restore_index(index);self.details_tabs._last_index=index
                self.add(self.details_tabs)
        self._redrawing=False;self._fit_height()
        if self.quota_summary_card is not None and not self.size_transition.preparing:
            self.quota_summary_card._sync_hover()
        self.set_quota_busy(self.quota_busy);self.set_reset_busy(self.reset_busy);self.set_token_busy(self.token_busy)
        owner=self.owner_pet()
        if self.enabled and self.host_visible():self.show()
        elif self.host_visible():self.size_transition.dismiss()
        else:self.hide()
        self._refresh_today()
        if self.details_tabs:
            tabs=self.details_tabs;positions=dict(self.detail_scroll)
            QTimer.singleShot(0,tabs,lambda:tabs.restore_scroll(positions))
        if getattr(self,'_status_scroll',None) is not None:
            area=self._status_scroll;QTimer.singleShot(0,area,lambda:area.verticalScrollBar().setValue(outer_scroll))
        self._position_now()
        if self._chart_entry:
            self._chart_entry=False
            for widget in self.content.findChildren(QWidget):
                if widget.isVisible() and hasattr(widget,'begin_reveal'):widget.begin_reveal();widget.start_reveal()
        elif self._plot_resume is not None and not self.size_transition.preparing:
            for widget in self.content.findChildren(QWidget):
                if widget.isVisible() and type(widget).__name__=='TokenPlot':
                    widget.reveal.prepare();widget.reveal.start();widget.reveal.animation.setCurrentTime(self._plot_resume)
    def set_live_today(self,value,refresh=True):
        if not isinstance(value,dict):return
        previous=self.live_today_value
        key=lambda v:(v.get('generation',0),v.get('revision',0))
        if previous is not None and key(value)<key(previous):return
        self.live_today_value=dict(value)
        if refresh:self._refresh_today()
    def refresh_token_snapshot(self):
        transition=self.size_transition
        if transition.running or transition.preparing or self.panel_page!='status' or self.is_compact():
            return False
        deck=self.deck;quota=self.quota_summary_card
        if deck is None or quota is None:return False
        if self.expanded and (self._details_cache is None or self._details_key!=self._details_revision()
                              or time.time()>=self._details_cache_until):
            return False
        inactive_deck=self._deck_cache.pop(not self.expanded,None)
        if inactive_deck is not None:inactive_deck.deleteLater()
        from quota_history import visible_quota_change
        settings=getattr(self.owner_pet(),'settings',{})
        quota.set_anomaly(None if self.quota_previous else visible_quota_change(self.token_snapshot,self.windows,
            decline_threshold=settings.get('quota_decline_threshold',10),increase_threshold=settings.get('quota_increase_threshold',15)))
        deck.snapshot=self.token_snapshot
        chart=deck.pages.get('tokens')
        if chart is not None:
            chart.plot.set_data(self.token_snapshot,chart.period)
            chart.setAccessibleDescription(chart.plot.accessibleDescription())
        self._refresh_today()
        return True
    def _refresh_today(self):
        if self.size_transition.running or self.size_transition.preparing:return
        today=getattr(self,'today_tokens_card',None)
        if today is not None:today.set_data(self.token_snapshot,live=self.live_today_value)
    def owner_pet(self):return self._owner or self.parentWidget()
    @staticmethod
    def _independent_card(owner):
        # Match DesktopPet.position_bubble even while the character is enabled
        # but its animation tier has not been downloaded yet.
        settings=getattr(owner,'settings',{})
        return (settings.get('panel_detached') or getattr(owner,'_materials_missing',False)
                or not settings.get('character_visible',True))
    def card_pixels(self,pixels):
        owner=self.owner_pet()
        scale=owner.display_card_scale() if getattr(owner,'_visibility_ready',False) else 1.
        return round(pixels*scale)
    def refresh_surface_scale(self):
        if self.size_transition.running or self.size_transition.preparing:return
        if self.panel_page=='settings':
            self.content.setFixedWidth(self.card_width(EXPANDED_WIDTH))
            self._fit_height()
            if self.isVisible():self.move(self.content_geometry().topLeft())
        else:self.redraw()
    def card_width(self,base):
        owner=self.owner_pet();screen=self.screen() or QApplication.primaryScreen()
        if owner:screen=QApplication.screenAt(owner.frameGeometry().center()) or screen
        return min(self.card_pixels(base),max(1,screen.availableGeometry().width()-24))
    def normal_card_width(self):return self.card_width(268)
    def expanded_height(self):
        return min(self.card_pixels(EXPANDED_HEIGHT),self.expanded_height_limit())
    def expanded_height_limit(self):
        owner=self.owner_pet();screen=self.screen() or QApplication.primaryScreen()
        if owner:screen=QApplication.screenAt(owner.frameGeometry().center()) or screen
        area=screen.availableGeometry();height=area.height()-24
        if owner and not self._independent_card(owner):
            room=max(owner.y()-area.top()-8,area.bottom()-owner.y()-owner.height()-7)
            height=min(height,max(320,room))
        return height
    def host_visible(self):
        owner=self.owner_pet()
        return owner is None or (owner.card_surface_visible() if hasattr(owner,'card_surface_visible') else owner.isVisible())
    def compact_kind(self,edge=None):
        if getattr(self,'_drag_compact_kind',None):return self._drag_compact_kind
        if self.panel_page!='status' or self.expanded:return None
        edge=self._edge_compact if edge is None else edge
        if edge:return None if self._minimal_normal_open else 'minimal'
        if self.bubble_mode=='minimal':return None if self._minimal_normal_open else 'minimal'
        if self.bubble_mode=='mini':return None if self._minimal_normal_open else 'minimal' if edge else 'mini'
        if self.bubble_mode=='auto' and self.auto_compact:return 'minimal' if edge else 'mini'
        return None
    def is_minimal(self):return self.compact_kind()=='minimal'
    def is_compact(self):return self.compact_kind() is not None
    def is_island(self):return self.compact_kind()=='mini'
    def set_edge_compact(self,value):
        value=bool(value)
        if self.size_transition.running or self.size_transition.preparing:
            self._pending_edge_compact=value;return
        self._pending_edge_compact=None
        if self._edge_compact==value:return
        changed=self.compact_kind()!=self.compact_kind(value)
        if changed:self.size_transition.begin()
        self._edge_compact=value
        if changed:self.redraw();self.size_transition.commit()
    def _flush_edge_compact(self):
        if self._pending_edge_compact is not None:self.set_edge_compact(self._pending_edge_compact)
    def compact_requested(self):
        if not self._edge_compact:self.set_mode('minimal' if self.bubble_mode=='minimal' else 'mini');return
        if self.size_transition.running:self._pending_navigation=('dock_compact',None);self._pending_mode=None;return
        self.size_transition.begin();self.auto_compact=True;self._minimal_normal_open=False
        self.expanded=False;self.panel_page='status';self._editor_origin=None
        if self.report:self.report.dismiss()
        self._editing_flags(False);self.redraw();self.size_transition.commit()
    def set_mode(self,mode):
        if mode not in ('auto','mini','minimal'):raise ValueError('未知的卡片显示模式')
        if self.size_transition.running:self._pending_mode=mode;self._pending_navigation=None;return
        self.size_transition.begin();self.bubble_mode=mode;self.auto_compact=False;self._minimal_normal_open=False
        self.expanded=False;self.panel_page='status';self._editor_origin=None
        self.last_task_update=time.monotonic();self._manual_grace_until=self.last_task_update+15
        if self.report:self.report.dismiss()
        self._editing_flags(False);self.redraw();self.size_transition.commit();self.modeChanged.emit(mode)
    def open_normal_from_minimal(self):
        """Temporarily open the card while keeping minimal as its compact shape."""
        if self.size_transition.running:self._pending_navigation=('minimal_normal',None);self._pending_mode=None;return
        self.size_transition.begin();self._minimal_normal_open=True;self.auto_compact=False
        self.expanded=False;self.panel_page='status';self._editor_origin=None
        self.last_task_update=time.monotonic();self._manual_grace_until=self.last_task_update+15
        if self.report:self.report.dismiss()
        self._editing_flags(False);self.redraw();self.size_transition.commit()
    def _apply_pending_mode(self):
        mode=self._pending_mode;nav=self._pending_navigation;self._pending_mode=None;self._pending_navigation=None
        if mode:self.set_mode(mode);return
        if nav:
            key,value=nav
            callback=(lambda:self.toggle_details()) if key=='toggle' else self.return_to_status if key=='return' else self.open_normal_from_minimal if key=='minimal_normal' else self.compact_requested if key=='dock_compact' else (lambda:self.show_status(value)) if key=='status' else (lambda:self.show_page(key,value))
            callback()
    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape:
            if self.report and self.report.requested:self.report.dismiss()
            elif self.panel_page!='status':self.return_to_status()
            elif self.expanded:self.collapse_to_normal()
            else:super().keyPressEvent(event);return
            event.accept();return
        super().keyPressEvent(event)
    def task_updated(self,event):
        # Only monitor task events reset inactivity; quota/token/feed polls do not.
        self.last_task_update=time.monotonic()
        if self.codex_open is False:self.codex_open=None
        self.evaluate_mode()
    def evaluate_mode(self,now=None):
        if getattr(self,'_drag_compact_kind',None):return
        roaming=getattr(self.owner_pet(),'roaming',None)
        if roaming and getattr(roaming,'compact_owned',False):return
        now=time.monotonic() if now is None else now
        if self.panel_page!='status' or self.expanded or (self.report and self.report.requested) or self.size_transition.running:return
        if self.bubble_mode=='minimal' or self._edge_compact:
            if self._minimal_normal_open and now>=self._manual_grace_until and (now-self.last_task_update>=90 or self.codex_open is False):
                self.size_transition.begin();self._minimal_normal_open=False;self.redraw();self.size_transition.commit()
            return
        if self.bubble_mode!='auto':return
        compact=now>=self._manual_grace_until and (now-self.last_task_update>=90 or self.codex_open is False)
        if compact==self.auto_compact:return
        self.size_transition.begin();self.auto_compact=compact;self.redraw();self.size_transition.commit()
    def _refresh_island_caption(self):
        from conversation_roster import LABELS
        selected,extra=self.roster.selection(self.status_indicator.unread)
        self.status_indicator.session_summary='/'.join('压缩' if v.get('compacting') and v['state']!='waiting' else LABELS.get(v['state'],'待命').removesuffix('中') for v in selected)+(' +'+str(extra) if extra else '')
        self.island.refresh()
    def _refresh_island_status(self):
        if self.size_transition.running or self.size_transition.preparing:
            self.size_transition.status_deferred=True;return
        if self.island and self.is_island() and self.panel_page=='status':
            self._refresh_island_caption();return
        if not self._roster_pending:
            self._roster_pending=True;QTimer.singleShot(0,self,self._apply_roster)
    def _apply_roster(self):self._roster_pending=False;self.refresh_status()
    def cycle_conversations(self):self.roster.cycle();self.refresh_status()
    def _quota_reset_due(self,stamp):
        if self._quota_reset_requested is not None and stamp<=self._quota_reset_requested:return
        self._quota_reset_requested=stamp
        self.quotaRefreshRequested.emit();self.redraw()
    def _redraw_island(self):
        from island_widgets import StatusIsland,QuotaSatellite
        circle=self.card_pixels(38);gap=self.card_pixels(5);island_width=self.card_pixels(124)
        layout_key=(circle,gap,island_width,self.show_quota,self.capsule_action)
        if self.island is not None and self._island_layout_key==layout_key and not self.size_transition.preparing:
            self.refresh_status()
            if self._island_quota is not None:self._island_quota.set_data(self.windows,self.quota_caption)
            self._show_compact_surface()
            self._position_now()
            return
        self._redrawing=True
        entering=self._last_compact_surface!='mini'
        if self.details_tabs:self.detail_scroll={key:area.verticalScrollBar().value() for key,area in self.details_tabs.areas.items()}
        self.clear();self._last_compact_surface='mini';self.details_tabs=None;self.status_view.animation.stop();self.status_view.hide()
        self.quota_refresh_button=None;self.reset_refresh_buttons=[];self.token_refresh_buttons=[]
        self.layout.setContentsMargins(0,0,0,0);self.layout.setSpacing(0)
        self._island_layout_key=layout_key
        self.content.setFixedWidth(circle+gap+island_width+(circle+gap if self.show_quota else 0))
        # A native status icon must stay under the bubble while being moved.
        cluster=QWidget(self.content);cluster.setFixedHeight(circle);row=QHBoxLayout(cluster);row.setContentsMargins(0,0,0,0);row.setSpacing(gap)
        circle_style='QToolButton{border:0;border-radius:'+str(circle//2)+'px;background:#302a3c;}QToolButton:hover{background:#494052;}QToolButton:pressed{background:#302a3c;}'
        from quick_actions import action_info
        key,title,icon=action_info(self.capsule_action)
        shortcut=action_button(icon,title,keyboard=True);shortcut.setObjectName('island_shortcut');shortcut.setFixedSize(circle,circle);shortcut.setIconSize(QSize(self.card_pixels(18),self.card_pixels(18)))
        shortcut.setProperty('themeIconIsland',True)
        if icon!='refresh':shortcut.setIcon(action_icon(icon,island=True))
        set_theme_style(shortcut,circle_style+'QToolButton:focus{border:0;background:#eee8f3;}')
        shortcut.clicked.connect(self.shortcutRequested.emit);row.addWidget(shortcut);self.shortcut_button=shortcut
        if key=='refresh':shortcut.set_busy(self.refresh_busy)
        self.status_indicator.set_island(True);self.island=StatusIsland(self.status_indicator,cluster)
        self.island.setFixedSize(island_width,circle)
        self._refresh_island_caption()
        self.island.expand.connect(lambda:self.set_mode('auto'));row.addWidget(self.island)
        if self.show_quota:
            quota=QuotaSatellite(self.windows,self.quota_caption,cluster);quota.clicked.connect(self.toggle_details)
            self._island_quota=quota
            quota.setFixedSize(circle,circle)
            if entering:quota.begin_reveal()
            else:self._restore_quota_reveal(quota,'mini')
            quota.resetDue.connect(self._quota_reset_due);row.addWidget(quota)
        self.add(cluster);self._redrawing=False;self._fit_height()
        self._show_compact_surface()
        if self.show_quota and entering and not self.size_transition.preparing and not self.size_transition.running:
            QTimer.singleShot(0,quota,quota.start_reveal)
        self._position_now()
    def _show_compact_surface(self):
        if self.enabled and self.host_visible():self.show()
        elif self.host_visible():self.size_transition.dismiss()
        else:self.hide()
    def _restore_quota_reveal(self,widget,kind):
        from settings_controls import motion_enabled
        if not motion_enabled():widget.reveal.prepare();return
        state=getattr(self,'_quota_reveal_state',None)
        if not state or state[0]!=kind:return
        _,pending,progress,elapsed,running=state
        if pending:widget.begin_reveal()
        elif running:
            widget.reveal.progress=progress;widget._reveal_resume_ms=elapsed
        else:widget.reveal.progress=progress
    def _redraw_minimal(self):
        from island_widgets import MinimalQuota
        self._redrawing=True
        entering=self._last_compact_surface!='minimal'
        self.clear();self._last_compact_surface='minimal';self.details_tabs=None;self.status_view.animation.stop();self.status_view.hide()
        self.quota_refresh_button=None;self.reset_refresh_buttons=[];self.token_refresh_buttons=[]
        size=self.card_pixels(54);self.layout.setContentsMargins(0,0,0,0);self.layout.setSpacing(0);self.content.setFixedWidth(size)
        self.minimal_quota=MinimalQuota(self.windows,self.quota_caption,self)
        self.minimal_quota.setFixedSize(size,size)
        self.minimal_quota.clicked.connect(self.open_normal_from_minimal);self.minimal_quota.resetDue.connect(self._quota_reset_due)
        if entering:self.minimal_quota.begin_reveal()
        else:self._restore_quota_reveal(self.minimal_quota,'minimal')
        self.add(self.minimal_quota);self._redrawing=False;self._fit_height()
        if self.enabled and self.host_visible():self.show()
        elif self.host_visible():self.size_transition.dismiss()
        else:self.hide()
        if entering and not self.size_transition.preparing and not self.size_transition.running:
            QTimer.singleShot(0,self.minimal_quota,self.minimal_quota.start_reveal)
        self._position_now()
    def _status_height_changed(self):
        if not self._redrawing and self.panel_page=='status':
            r=self.report;scroller=self.status_view
            if r and r.requested and not r._animating and not self.size_transition.running and not self.size_transition.preparing:
                if not r.follow.active and scroller.animation.state()==QAbstractAnimation.State.Running and scroller._to_height!=scroller._from_height:
                    target=self.content_geometry(QSize(self.content.width(),self.height()+scroller._to_height-scroller._from_height))
                    r.follow.begin_status(target)
            self._fit_height()
            if r:r.follow.track_status(self.geometry(),scroller.progress)
    def _status_height_finished(self):
        if self.report:self.report.follow.finish_status()
    def editor_height(self):
        if self.panel_page=='help':return min(getattr(self,'_help_height',self.expanded_height()),self.expanded_height_limit())
        if self.panel_page in ('chat','settings'):
            limit=self.expanded_height() if self.expanded_height()<440 else self.expanded_height_limit()
            baseline=getattr(self,'_status_default_height',None)
            if baseline is None:return self.expanded_height()
            old=getattr(self,'_status_default_scale_width',268)
            return min(round(baseline*self.card_pixels(268)/old),limit)
        return self.expanded_height()
    def _fit_height(self):
        if self.size_transition.running:return
        if self._fitting_height:return
        self._fitting_height=True
        margins=self.layout.contentsMargins();inner=self.content.width()-margins.left()-margins.right()
        wanted=margins.top()+margins.bottom()+self.layout.spacing()*max(0,self.layout.count()-1)
        for i in range(self.layout.count()):
            widget=self.layout.itemAt(i).widget();widget.ensurePolished()
            if widget is self.details_tabs:
                # Detail size hints include inactive pages. Never feed a long
                # notice or the previously expanded height back into prefix.
                wanted+=widget.height();continue
            h=widget.heightForWidth(inner) if widget.hasHeightForWidth() else widget.sizeHint().height()
            wanted+=min(widget.maximumHeight(),max(widget.minimumSizeHint().height(),h,widget.minimumHeight()))
        owner=self.owner_pet()
        if self.panel_page!='status':
            # Share the regular status reader height, never a long notice.
            wanted=self.editor_height()
            self.editor_stack.setFixedHeight(max(120,wanted-94))
        elif getattr(self,'_status_scroll',None) is not None:
            # Header/navigation stay fixed. The body scrolls within the space
            # actually available instead of enlarging the native window.
            height=max(80,self.expanded_height()-94)
            self._status_scroll.setFixedHeight(height);wanted=self.expanded_height()
            self._status_default_height=wanted
            self._status_default_scale_width=self.card_pixels(268)
            if self.details_tabs:self.details_tabs.setFixedHeight(self.card_pixels(170))
        elif self.details_tabs:
            old=self.details_tabs.height();prefix=wanted-old
            baseline=self.details_tabs.content_height(1,inner)
            requested=self.details_tabs.content_height(self.details_tabs.currentIndex(),inner)
            limit=self.expanded_height_limit()
            height=max(60,min(max(baseline,requested),limit-prefix))
            index=self.details_tabs.currentIndex()
            if index in (0,1):self._status_height_source=index
            regular=max(baseline,self.details_tabs.content_height(getattr(self,'_status_height_source',0),inner))
            self._status_default_height=prefix+max(60,min(regular,limit-prefix))
            self._status_default_scale_width=self.card_pixels(268)
            self.details_tabs.setFixedHeight(height);wanted=prefix+height
        minimum=38 if self.is_island() else 40
        if self.content.height()!=max(minimum,wanted):self.content.setFixedHeight(max(minimum,wanted))
        if not self.expanded and not self.is_compact():
            self._normal_placement_height=self.placement_height(self.content.height())
        self.setAccessibleName(self.heading+'；'+self.status)
        if not self.size_transition.preparing and self.size()!=self.content.size():self.setFixedSize(self.content.size())
        self.layout.activate();self._fitting_height=False;self._position_now()
    def _position_now(self):
        if self.size_transition.running or self.size_transition.preparing or self.size_transition.landing.image is not None:return
        owner=self.owner_pet()
        if owner and getattr(owner,'enhanced_ready',False):owner.position_bubble()
    def content_geometry(self,size=None,docked=True):
        owner=self.owner_pet();size=self.content.size() if size is None else size
        if owner is None:return QRectF(self.x(),self.y(),size.width(),size.height()).toRect()
        if hasattr(owner,'card_geometry') and getattr(owner,'_visibility_ready',True) and self._independent_card(owner):
            return owner.card_geometry(size)
        edge=getattr(owner,'edge_dock',None)
        if docked and edge and self.is_minimal() and (edge.active or edge.amount>0):
            return edge.card_geometry(size,edge.target_amount if self.size_transition.preparing else None)
        return self.attached_geometry(owner,size)
    def attached_geometry(self,owner,size):
        screen=QApplication.screenAt(owner.frameGeometry().center()) or QApplication.primaryScreen();area=screen.availableGeometry()
        report_open=self.report is not None and self.report.requested
        if self.panel_page!='status' and self._editor_positioned:x,y=self.x(),self.y()
        else:
            x=owner.x()+(owner.width()-size.width())//2;y=owner.y()-size.height()-8
            placement=self.placement_height(size.height())
            # Keep the normal card's side while resizing the report stack.
            # The report reservation below already accounts for the target height.
            if report_open and self.expanded:placement=getattr(self,'_normal_placement_height',placement)
            if owner.y()-placement-8<area.top():y=owner.y()+owner.height()+8
        reserve=self.report.reserved_height(size)+self.report.GAP if report_open else 0
        reserve=min(reserve,max(0,area.height()-size.height()))
        x=max(area.left(),min(x,area.right()-size.width()+1));y=max(area.top()+reserve,min(y,area.bottom()-size.height()+1))
        return QRectF(x,y,size.width(),size.height()).toRect()
    def placement_height(self,height=None):
        # One-/two-line changes must not flip the bubble to the opposite side
        # of the character near the top edge. Probe with the larger compact size.
        reserve=max(0,2*self.status_view.line_height-self.status_view.height()) if not self.expanded and not self.is_island() else 0
        return (self.height() if height is None else height)+reserve
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source);p.fillRect(self.rect(),Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if not self.isVisible() or self.is_compact() or self.size_transition.canvas_morph or self.size_transition.preparing:return
        p.setBrush(QColor(theme_color('#fcfafc')));p.setPen(QPen(QColor(theme_color('#e0d9e6')),1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5,.5,-.5,-.5),PANEL_RADIUS,PANEL_RADIUS)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if not self._redrawing and not self._fitting_height:self._position_now()
    def hideEvent(self,event):
        if hasattr(self,'size_transition'):self.size_transition.cancel()
        super().hideEvent(event)
    def showEvent(self,event):
        super().showEvent(event)
        if not self.size_transition.running and not self.size_transition.preparing:self.content.show()
        if not self.size_transition.running and not self.size_transition.preparing:
            from island_widgets import QuotaSatellite
            for widget in self.content.findChildren(QuotaSatellite):
                if widget.isVisibleTo(self.content):widget.begin_reveal();QTimer.singleShot(0,widget,widget.start_reveal)
        self._editing_flags(self.panel_page!='status')
    def message(self,text,*,speech=False):
        self.is_quota_result=False;self.status=clean_text(text,180)
        self._speech_text=self.status if speech else '';self.refresh_status()
    def set_activity_text(self,text):
        self._speech_text='';self.status=clean_text(text,180);self.refresh_status()
    def quota(self,windows):self.windows=windows;self.redraw()
    def contextMenuEvent(self,event):
        owner=self.owner_pet()
        if owner and hasattr(owner,'context_menu'):owner.context_menu(event.globalPos());event.accept()
        else:super().contextMenuEvent(event)
    def card_pointer_press(self,event):
        owner=self.owner_pet()
        if event.button()==Qt.MouseButton.LeftButton and owner and self._independent_card(owner) and not self.size_transition.running:
            self._card_press=(event.globalPosition().toPoint(),self.pos());self._card_dragged=False;return True
        return False
    def card_pointer_move(self,event):
        if self._card_press and event.buttons()&Qt.MouseButton.LeftButton:
            point,start=self._card_press;delta=event.globalPosition().toPoint()-point
            if delta.manhattanLength()>5 or self._card_dragged:
                self._card_dragged=True;owner=self.owner_pet();owner.move_card(start+delta);return True
        return False
    def card_pointer_release(self):
        dragged=self._card_dragged;self._card_press=None;self._card_dragged=False
        if dragged:self.owner_pet().save_settings()
        return dragged
    def mousePressEvent(self,event):
        if not self.card_pointer_press(event):super().mousePressEvent(event)
    def mouseMoveEvent(self,event):
        if not self.card_pointer_move(event):super().mouseMoveEvent(event)
    def mouseReleaseEvent(self,event):
        if not self.card_pointer_release():super().mouseReleaseEvent(event)
