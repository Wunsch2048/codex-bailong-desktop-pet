"""Quota history, styled like the existing data panel."""
from theme_registry import color as theme_color
from theme_runtime import set_theme_style,theme_style_source
from datetime import datetime
from PySide6.QtCore import Qt,QRectF,QPointF,Signal,QTimer,QAbstractAnimation
from PySide6.QtGui import QPainter,QColor,QPen,QFontMetrics,QPolygonF
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QSizePolicy,QToolButton,QProgressBar,QScrollArea
from typography import ui_font as font,FONT_CSS
from ui_theme import INK,MUTED,PRIMARY,ACCENT,PANEL,SELECTED,BORDER
from token_calendar import compact_tokens
from chart_reveal import RasterChart,ChartReveal,bar_shape
from rate_chart import ComboChart
from choice_controls import ChoiceCombo
from settings_controls import motion_enabled
from project_cost_ui import ExplanationOverlay
from quota_history import (capacity_reference,current_reference,cycle_label,segment_hover,REFERENCE_BADGE_MIN,
                           REFERENCE_BADGE_DROP,REFERENCE_BASELINE_DROP,STRICT_BADGE_REMAINING)
from report_metrics import ReportMetricPair
from report_dates import axis_dates,quota_local_time,quota_text
from quota_names import period_label


def date_text(stamp,*,clock=False):
    moment=quota_local_time(stamp).toPython()
    fmt='%Y/%m/%d' if moment.year!=datetime.now().year else '%m/%d'
    return moment.strftime(fmt+(' %H:%M' if clock else ''))


def last_estimate(c):
    return date_text(c['estimate_as_of'],clock=True)


class ReferenceLabel(QLabel):
    """Reserve the theme's yellow for a usable, descriptive difference."""
    numeric = False

    def __init__(self):
        super().__init__()
        self.setObjectName('quota_reference_change')
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.refresh_theme_colors()

    def refresh_theme_colors(self):
        from theme_registry import palette
        p=palette()
        style=(f"font-size:13px;font-weight:600;background:{p['referenceBg']};"
               f"color:{p['referenceBadge']};padding:3px 5px;border-radius:6px;"
               if self.numeric else f"font-size:12px;background:transparent;color:{p['muted']};")
        if self.styleSheet()!=FONT_CSS+style:self.setStyleSheet(FONT_CSS+style)


def rise_text(c):
    """Bounds of an observed change; neither endpoint is a claimed reset."""
    a,b=(quota_local_time(t) for t in c['rise_span'])
    pattern='yyyy/MM/dd HH:mm' if a.date().year()!=b.date().year() or a.date().year()!=datetime.now().year else 'MM/dd HH:mm'
    if a.offsetFromUtc()!=b.offsetFromUtc():
        return a.toString(pattern+' ttt')+' – '+b.toString(pattern+' ttt')
    return a.toString(pattern)+' – '+b.toString('HH:mm' if a.date()==b.date() else pattern)


def text_label(text='',size=11,primary=False):
    label=QLabel(text);label.setTextFormat(Qt.TextFormat.PlainText);label.setFont(font(size))
    set_theme_style(label,FONT_CSS+f'font-size:{size}px;font-weight:{600 if primary else 400};color:{INK if primary else MUTED};background:transparent;')
    return label


class CyclePlot(QWidget,RasterChart,ComboChart):
    selected=Signal(str);hoverText=Signal(str)
    def __init__(self):
        super().__init__();self.setFixedHeight(94);self.setMouseTracking(True)
        self.cycles=[];self.selected_id=None;self.hits=[];self.points=[];self._resume_time=None
        self.reveal=ChartReveal(self);self._left=38;self._max=1;self.init_combo()
    def set_data(self,cycles,selected):
        ordered=list(reversed(cycles));index=next((i for i,c in enumerate(ordered) if c['id']==selected),len(ordered)-1)
        start=max(0,min(index-4,len(ordered)-8));shown=ordered[start:start+8]
        if self.cycles==shown and self.selected_id==selected:return
        inspecting=self.cycles[self._inspection]['id'] if 0<=self._inspection<len(self.cycles) else None
        same_order=[c['id'] for c in self.cycles]==[c['id'] for c in shown]
        keep=inspecting is not None and same_order
        if not keep:self.dismiss_inspection()
        self.cycles=shown;self.selected_id=selected
        self._max=max([max(c['used'],c.get('estimated_total') or 0) for c in shown]+[1])
        fm=QFontMetrics(font(11));self._left=max(37,max(fm.horizontalAdvance(compact_tokens(round(self._max*f))) for f in (0,.5,1))+6)
        self.invalidate_layers();self.update()
        if keep:
            self.ensure_layers()
            if self._popup.isVisible():self.show_inspection()
    def chart_mode(self):return 'bars'
    def chart_rect(self):return QRectF(self._left,10,max(1,self.width()-self._left-4),65)
    def paintEvent(self,event):self.paint_layers()
    def render_layers(self,p,dynamic):
        chart=self.chart_rect();p.setFont(font(11));fm=QFontMetrics(p.font());self.hits=[];self._combo_records=[]
        for f in (0,.5,1):
            y=chart.bottom()-chart.height()*f;p.setPen(QPen(QColor(theme_color(BORDER)),.7));p.drawLine(QPointF(chart.left(),y),QPointF(chart.right(),y))
            p.setPen(QColor(theme_color(MUTED)));value=compact_tokens(round(self._max*f))
            p.drawText(QPointF(chart.left()-5-fm.horizontalAdvance(value),y+(fm.ascent()-fm.descent())/2),value)
        slot=chart.width()/max(1,len(self.cycles))
        for i,c in enumerate(self.cycles):
            x=chart.left()+i*slot+2;width=max(2,slot-4)
            estimate=c.get('estimated_total') or 0
            if estimate:
                height=chart.height()*estimate/self._max
                dynamic.fillPath(bar_shape(QRectF(x,chart.bottom()-height,width,height)),QColor(theme_color(SELECTED)))
            height=chart.height()*c['used']/self._max
            used_width=max(2,width*.55)
            left=x+(width-used_width)/2 if c.get('recovered') else x
            # A few million beside a multi-billion cycle can be less than
            # one device pixel. Keep a baseline tick only for actual use.
            tick=1.5/self.devicePixelRatioF()
            if 0<height<tick:
                dynamic.fillRect(QRectF(left,chart.bottom()-tick,used_width,tick),QColor(theme_color(ACCENT)))
            else:
                dynamic.fillPath(bar_shape(QRectF(left,chart.bottom()-height,used_width,height)),QColor(theme_color(ACCENT)))
            if c['id']==self.selected_id:
                cx=x+width/2
                p.save();p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(theme_color(PRIMARY)))
                p.drawPolygon(QPolygonF([QPointF(cx-4,2),QPointF(cx+4,2),QPointF(cx,7)]))
                p.restore()
            # The visible gutters belong to the neighbouring column's hit cell.
            # Crossing a 4px paint gap must not destroy and recreate the popup.
            rect=QRectF(chart.left()+i*slot,chart.top(),slot,chart.height())
            self.hits.append((rect,c))
            # Keep the actual reset, not the last scan or the preceding civil day.
            end=c.get('end') if c.get('closed') else c.get('reset_at') or c.get('end')
            first=quota_local_time(c['start']).date().toString('yyyy-MM-dd')
            last=quota_local_time(end).date().toString('yyyy-MM-dd') if end else first
            left,right=axis_dates(first,last)
            label=left+' 至 '+right if end else left
            rows=[('已用 Token',compact_tokens(c['used']),theme_color(ACCENT)),
                  ('估算容量',compact_tokens(estimate) if estimate else '暂无估算',theme_color(SELECTED))]
            low,high=c.get('estimate_low'),c.get('estimate_high')
            has_range=bool(estimate and low and high and low<high)
            if has_range:rows.append(('估算范围',f'{compact_tokens(low)} 至 {compact_tokens(high)}',None))
            if count:=partial_segment_count(c):rows.append(('完整片段',f'{count} 个',None))
            if c.get('estimate_as_of'):rows.append(('上次估算',last_estimate(c),None))
            if c.get('recovered'):rows=rows[:1]
            if c.get('remaining') is not None:
                rows.append(('末次剩余' if c.get('recovered') else '剩余额度',f"{c['remaining']:g}%",None))
            if c.get('rise_span'):rows.append(('回升区间',rise_text(c),None))
            subtitle='按片段推算，随用法变化' if has_range and 'segments' in c else '历史额度周期'
            detail=period_label(c) if c.get('recovered') or c.get('plan') else ''
            self._combo_records.append(dict(rect=rect,label=label,subtitle=detail or subtitle,
                                            header_note=detail,rows=rows))
        p.setPen(QColor(theme_color(MUTED)))
        if self.cycles:
            first,last=(quota_local_time(c['start']).date().toString('yyyy-MM-dd') for c in (self.cycles[0],self.cycles[-1]))
            left,right=axis_dates(first,last)
            p.drawText(QRectF(chart.left(),77,chart.width()/2,16),Qt.AlignmentFlag.AlignLeft,left)
            p.drawText(QRectF(chart.center().x(),77,chart.width()/2,16),Qt.AlignmentFlag.AlignRight,right)
        else:p.drawText(chart,Qt.AlignmentFlag.AlignCenter,'暂无历史额度记录')
    def mouseMoveEvent(self,event):
        self.inspect_at(event.position())
        for rect,c in self.hits:
            if rect.contains(event.position()):
                self.hoverText.emit(date_text(c['start'])+' 已用 '+compact_tokens(c['used'])+' / 容量估算 '+(compact_tokens(c['estimated_total']) if c.get('estimated_total') else '—'));return
        self.hoverText.emit('')
    def keyPressEvent(self,event):
        if not self.combo_key(event):super().keyPressEvent(event)
    def focusOutEvent(self,event):
        if event.reason()!=Qt.FocusReason.ActiveWindowFocusReason:self.leave_inspection()
        super().focusOutEvent(event)
    def leaveEvent(self,event):self.leave_inspection();self.hoverText.emit('');super().leaveEvent(event)
    def mouseReleaseEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            for rect,c in self.hits:
                if rect.contains(event.position()):self.selected.emit(c['id']);break
        super().mouseReleaseEvent(event)
    def begin_reveal(self):
        self.ensure_layers();self._resume_time=None
        self.reveal.prepare()
    def freeze_reveal(self):
        if self.reveal.animation.state()==QAbstractAnimation.State.Running:self._resume_time=self.reveal.animation.currentTime()
        self.reveal.stop()
    def start_reveal(self):
        if getattr(self.window(),'chart_covered',False):return
        if not motion_enabled():self._resume_time=None;self.reveal.prepare();return
        if self._resume_time is not None and self.isVisible():
            value=self._resume_time;self._resume_time=None;self.reveal.animation.start();self.reveal.animation.setCurrentTime(value)
        else:self.reveal.start()
    def showEvent(self,event):
        super().showEvent(event)
        if self.reveal.pending or self._resume_time is not None:QTimer.singleShot(0,self,self.start_reveal)
    def hideEvent(self,event):self.dismiss_inspection();self.reveal.stop();super().hideEvent(event)


class CycleChoice(ChoiceCombo):
    calendarRequested=Signal()
    calendar_enabled=False
    title='选择额度周期'
    def display_text(self):return self.title
    def fitted_title(self,metrics):
        if self.isEnabled() and metrics.horizontalAdvance(self.title)>self.width()-26:
            return getattr(self,'short_title',self.title)
        return self.title
    def showPopup(self):
        if self.count() and self.isEnabled():
            if self.calendar_enabled:self.calendarRequested.emit()
            else:super().showPopup()
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(theme_color(PANEL)));p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0,1,0,-1),7,7)
        p.setFont(font(12));p.setPen(QColor(theme_color(INK if self.isEnabled() else MUTED)))
        self.draw_caption(p,self.rect().adjusted(13,0,-13,0),Qt.AlignmentFlag.AlignCenter,self.fitted_title(p.fontMetrics()))
        x=self.width()-8;y=self.height()/2
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(theme_color(MUTED)))
        p.drawPolygon(QPolygonF([QPointF(x-3,y-2),QPointF(x+3,y-2),QPointF(x,y+2)]))


def partial_segment_count(c):
    if c and c.get('unassigned') and c.get('estimated_total'):
        return len(c.get('segments',()))
    return 0


def cycle_messages(c,history,previous=None):
    """Presentation only: keep estimate readiness separate from comparison readiness."""
    if c is None:
        if history.get('pending'):
            return dict(estimate='正在读取账号记录',title='等待额度记录',reason='',coverage=0,show_coverage=False)
        if 'accounts' in history and not history.get('active'):
            return dict(estimate='暂未确认当前额度账号',title='账号尚未确认',
                          reason='确认登录后会显示该账号的历史记录。',coverage=0,show_coverage=False)
        return dict(estimate='等待周额度记录',title='暂无可对比周期',reason='记录额度与 Token 后，才能估算可用总量。',coverage=0,show_coverage=False)
    if c.get('recovered'):
        if c.get('precedes'):
            return dict(estimate='仅计入可核对的用量',title='套餐变更前的记录',
                        reason='同一会话在升级前后的重置时间一致，且与实时读数相符。仅供查看，不参与估算。',coverage=0,show_coverage=False)
        if c.get('reviewed'):
            note=('回升区间 '+rise_text(c)+'，具体来源未确认。' if c.get('rise_span') else
                  '日期按实际观测时段显示，仅供查看，不参与额度估算和涨跌对比。')
            return dict(estimate='已核对本机历史记录',title='原定重置前额度已回升' if c.get('early_rise') else '分账前的记录',
                        reason=note,coverage=0,show_coverage=False)
        if c.get('early_rise'):
            return dict(estimate='仅计入可核对的用量',title='原定重置前额度已回升',
                        reason='日期按实际观测时段显示，具体补充时间和来源未确认。',coverage=0,show_coverage=False)
        return dict(estimate='仅计入可核对的用量',title='分账前的记录',
                    reason='日期按实际观测时段显示，不参与容量估算和涨跌对比。',coverage=0,show_coverage=False)
    if c.get('unassigned'):
        if count:=partial_segment_count(c):
            return dict(estimate=f'仅按 {count} 个完整片段估算',title='部分用量无法归属',
                        reason='已排除归属不明的时段，暂不比较涨跌。',coverage=0,show_coverage=False)
        return dict(estimate='仅计入已确认用量',title='部分用量无法归属',
                    reason='有重叠窗口或缺少记录，本轮暂不估算。',coverage=0,show_coverage=False)
    if c.get('estimate_as_of'):
        return dict(estimate='上次估算 '+last_estimate(c),title='暂停涨跌对比',
                    reason='正在补齐记录，暂时保留上次估算。',coverage=0,show_coverage=False)
    if history.get('conflict'):
        return dict(estimate='部分记录待确认',title='暂停涨跌对比',
                    reason='不同账号的额度周期重叠，暂时无法可靠对比。',coverage=0,show_coverage=False)
    drop=c.get('drop',0);estimate=c.get('estimated_total')
    if history.get('pending'):estimate_note='正在补齐历史记录'
    elif not c.get('complete'):estimate_note='记录受限，暂不估算'
    elif not c.get('fresh'):estimate_note='刷新额度后再估算'
    elif c.get('rise_pending'):estimate_note='额度回升待确认'
    elif c.get('corrected'):estimate_note='额度读数曾回升，暂停估算'
    elif estimate:estimate_note='每 1% ≈ '+compact_tokens(round(c['per_percent']))+' Token' if c.get('per_percent') else '基于本机额度与 Token 记录估算'
    elif c.get('reference_total'):estimate_note='已有初步参考，额度再下降一些后可估算总量'
    elif drop<5:
        estimate_note=(f'再观察 {5-drop:g} 个百分点可估算总量' if not c['closed'] else f'仅观察 {drop:g} 个百分点，未达估算门槛')
    else:estimate_note='缺少有效 Token 记录，暂不估算'
    if 'segments' in c and c.get('complete') and c.get('fresh') and not history.get('pending'):
        match=c.get('segment_comparison',{})
        change=c.get('change')
        title=(f'相近用法容量 {change:+.1f}%' if change is not None else '同条件涨跌暂不能判断')
        if match.get('blocked')=='baseline':title='同条件对比受限'
        if match.get('blocked')=='records':title='对比记录不全'
        return dict(estimate=estimate_note,title=title,reason=segment_hover(c,match,match.get('reason','')),
                    coverage=c.get('segment_drop',0),show_coverage=False)
    # This is a second, stricter gate. Passing it alone does not prove a match.
    show_coverage=False
    if history.get('pending'):title='历史记录整理中';reason='整理完成后再比较总量。'
    elif not c.get('complete'):title='记录受限，暂不能比较';reason='补齐本机记录后再判断总量变化。'
    elif not c.get('fresh'):title='等待最新额度';reason='刷新后再比较总量。'
    elif c.get('rise_pending'):title='额度回升待确认';reason='等待后续读数确认，再继续估算与比较。'
    elif c.get('corrected'):title='额度读数回升，暂停比较';reason='多次读数确认回升，这轮暂不用于总量比较。'
    elif not c.get('plan'):title='缺少套餐记录';reason='需要确认同一套餐，避免把套餐差异当作缩水。'
    elif drop<20:
        title='尚不能判断总量变化';show_coverage=True
        reason=(f'再观察 {20-drop:g} 个百分点，才达对比门槛。' if not c['closed'] else '此周期未达到 20 个百分点，不能用于历史对比。')
    elif c.get('distinct_readings',3)<3:title='额度读数不足';reason='需要至少 3 个不同的剩余额度读数。'
    elif not c.get('model') or c.get('model')=='未识别模型' or c.get('output_share') is None:title='模型记录不完整';reason='需要主模型及输入输出记录，才能筛选相近周期。'
    elif c.get('model_share',0)<.7:title='模型使用较分散';reason='主模型用量占比达到 70% 后，再比较总量。'
    elif c.get('comparison_block'):
        title='同条件涨跌暂不能判断'
        missing=set((c.get('workload') or {}).get('missing',[]))
        missing.update(((previous or {}).get('workload') or {}).get('missing',[]))
        if missing and ('记录不完整' in c['comparison_block'] or c['comparison_block'].startswith('缺少')):
            fields='、'.join(name for name in ('速度档位','推理档位','缓存用量') if name in missing or name=='缓存用量' and '计数条件' in missing)
            reason=('缺少'+fields+'记录，无法核对两轮条件。') if fields else c['comparison_block'].split('，暂不判断涨跌')[0]+'。'
        else:reason=c['comparison_block'].split('，暂不判断涨跌')[0]+'。'
    elif c.get('change') is not None:
        change=c['change'];title=('推测容量减少 ' if change<0 else '推测容量增加 ' if change>0 else '推测容量基本持平')+(f'{abs(change):.1f}%' if change else '')
        reason=(c.get('comparison_reason') or '相近使用条件下对照上一周期')+'。'
    elif not estimate:title='有效用量不足';reason='缺少与额度读数对应的 Token，暂不能比较。'
    elif '套餐已变更' in c.get('comparison_reason',''):title='套餐变化，不直接比较';reason='改用当前套餐重新积累可比周期。'
    else:title='暂未找到可比周期';reason=c.get('comparison_reason') or '等待可比的历史记录。'
    if c.get('capacity_factor',1)>1:
        reason='本周期疑似扩容，已换算此前的额度读数。'+reason
    return dict(estimate=estimate_note,title=title,reason=reason,coverage=drop,show_coverage=show_coverage)


class QuotaCompareView(QWidget):
    def __init__(self):
        super().__init__();self.cycles=[];self.selected_id=None;self.history={}
        self.ledger={};self.selected_account=None
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0);layout.setSpacing(5)
        navigation=QWidget();nav=QHBoxLayout(navigation);nav.setContentsMargins(0,0,0,0);nav.setSpacing(4)
        self.previous=QToolButton();self.next=QToolButton()
        for button,text,title in [(self.previous,'‹','查看更早一轮额度'),(self.next,'›','查看更新一轮额度')]:
            button.setText(text);button.setAccessibleName(title);button.setFixedSize(28,28);button.setCursor(Qt.CursorShape.PointingHandCursor)
            set_theme_style(button,'QToolButton{'+FONT_CSS+f'font-size:16px;color:{PRIMARY};border:0;background:{PANEL};border-radius:7px;}}'
                f'QToolButton:hover{{background:{SELECTED};}}QToolButton:pressed{{background:{BORDER};}}QToolButton:disabled{{color:{BORDER};}}')
        self.choice=CycleChoice();self.choice.setObjectName('quota_cycle_choice');self.choice.setAccessibleName('选择哪一轮额度')
        nav.addWidget(self.previous);nav.addWidget(self.choice,1);nav.addWidget(self.next);layout.addWidget(navigation)
        self.period_line=text_label();self.period_line.setWordWrap(True);layout.addWidget(self.period_line)
        self.previous.clicked.connect(lambda:self.choice.setCurrentIndex(self.choice.currentIndex()+1))
        self.next.clicked.connect(lambda:self.choice.setCurrentIndex(self.choice.currentIndex()-1))
        self.choice.currentIndexChanged.connect(self.select_current)
        self.metrics=ReportMetricPair(('已用 Token','估算容量'),'quota_current_section')
        self.used,self.estimate=self.metrics.value_labels
        self.used.setObjectName('quota_cycle_used');self.estimate.setObjectName('quota_cycle_estimate')
        layout.addWidget(self.metrics)
        self.estimate_hint=text_label();self.estimate_hint.setWordWrap(True);layout.addWidget(self.estimate_hint)
        comparison,box=self.section('quota_comparison_section')
        self.comparison_heading=text_label('周期容量对照',12,True);box.addWidget(self.comparison_heading)
        self.capacity_pair=QWidget();pair=QHBoxLayout(self.capacity_pair)
        pair.setContentsMargins(0,0,0,0);pair.setSpacing(12)
        for title,name in [('本轮用法','current_capacity'),('上一轮用法','previous_capacity')]:
            column=QVBoxLayout();column.setSpacing(1);label=text_label(title);column.addWidget(label)
            if name=='previous_capacity':self.baseline_title=label
            value=text_label('—',16,True);setattr(self,name,value);column.addWidget(value);pair.addLayout(column,1)
        box.addWidget(self.capacity_pair)
        self.reference=ReferenceLabel();box.addWidget(self.reference)
        self.comparison=text_label('',12,True);self.comparison.setWordWrap(True);box.addWidget(self.comparison)
        self.comparison_reason=text_label();self.comparison_reason.setWordWrap(True);box.addWidget(self.comparison_reason)
        self.coverage_text=text_label();box.addWidget(self.coverage_text)
        self.coverage=QProgressBar();self.coverage.setRange(0,200);self.coverage.setFixedHeight(4);self.coverage.setTextVisible(False)
        set_theme_style(self.coverage,f'QProgressBar{{border:0;border-radius:2px;background:{BORDER};}}QProgressBar::chunk{{border-radius:2px;background:{ACCENT};}}');box.addWidget(self.coverage)
        layout.addWidget(comparison)
        chart,box=self.section('quota_history_section',False)
        line=QHBoxLayout();line.setSpacing(5)
        self.readout=text_label('历史周期',12,True);self.readout.setFixedHeight(18);self.readout.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed);line.addWidget(self.readout,1)
        self.legend=QWidget();legend=QHBoxLayout(self.legend);legend.setContentsMargins(0,0,0,0);legend.setSpacing(4)
        for title,color in [('已用',ACCENT),('容量估算',SELECTED)]:
            swatch=QWidget();swatch.setFixedSize(7,7);set_theme_style(swatch,f'background:{color};border-radius:2px;');legend.addWidget(swatch);legend.addWidget(text_label(title))
        line.addWidget(self.legend);box.addLayout(line)
        self.plot=CyclePlot();self.plot.selected.connect(self.select_id);box.addWidget(self.plot);layout.insertWidget(layout.indexOf(comparison),chart)
        self.plot.hoverText.connect(self.show_plot_readout)
        self.quality=''
        self.actions=None
    def more(self,anchor):
        from project_cost_ui import CostActions
        scoped='accounts' in self.ledger
        if self.actions is not None and self._scoped_menu!=scoped:
            self.actions.close();self.actions.deleteLater();self.actions=None
        if self.actions is None:
            items=[('估算与对比条件',self.show_rules),('官方 Credits 价表',self.show_rates)]
            self._scoped_menu=scoped
            if scoped:items.append(('查看额度账号',self.show_accounts))
            self.actions=CostActions(anchor,items)
            self.destroyed.connect(self.actions.deleteLater)
        self.actions.toggle()
    def show_accounts(self):
        from quota_accounts_ui import QuotaAccountsPage
        from data_page_motion import ReportSubpage
        host=self.subpage_host()
        for page in host.findChildren(ReportSubpage):
            if isinstance(page,QuotaAccountsPage) and page.isVisible():return
            page.close()
        self.account_page=QuotaAccountsPage(host,self)
    def close_accounts(self):
        if hasattr(self,'account_page'):
            from shiboken6 import isValid
            if isValid(self.account_page):self.account_page.close()
    def subpage_host(self):
        ancestor=self.parentWidget()
        while ancestor is not None:
            if isinstance(ancestor,QScrollArea):return ancestor.viewport()
            ancestor=ancestor.parentWidget()
        return self
    def show_rates(self):
        from official_rates_ui import OfficialRatesPage
        self.close_accounts()
        host=self.subpage_host()
        page=next((p for p in host.findChildren(OfficialRatesPage) if not p.isHidden()),None)
        if page:page.raise_();return
        for explanation in host.findChildren(ExplanationOverlay):explanation.close()
        self.rates_page=OfficialRatesPage(host)
    def show_plot_readout(self,value):
        self.plot.setAccessibleDescription(value)
    def section(self,name,filled=True):
        card=QWidget();card.setObjectName(name);set_theme_style(card,f'QWidget#{name}{{background:{PANEL if filled else "transparent"};border-radius:8px;}}')
        box=QVBoxLayout(card);box.setContentsMargins(8 if filled else 0,6 if filled else 0,8 if filled else 0,6 if filled else 0);box.setSpacing(3)
        return card,box
    def show_rules(self):
        self.close_accounts()
        host=self.subpage_host()
        if any(page.isVisible() for page in host.findChildren(ExplanationOverlay)):return
        from official_rates_ui import OfficialRatesPage
        for page in host.findChildren(OfficialRatesPage):page.close()
        self.explanation=ExplanationOverlay(host,'估算与对比条件',[
            ('估算总量','已记录的额度下降达到 5 个百分点，且对应 Token 记录完整、额度新鲜、读数连续。'),
            ('同条件对比',f'仅对照同一账号、同套餐和同类重置周期。周剩余降到 {STRICT_BADGE_REMAINING}% 后，至少要有三对模型、档位和用量结构相近的片段，方向一致、估算范围不重叠且达到提醒阈值。'),
            ('参考差异',f'按两轮各自的用法估算。本轮和对照周期分别观察至少 {REFERENCE_BADGE_DROP}、{REFERENCE_BASELINE_DROP} 个有效百分点，最近三次估算趋稳后显示黄色参考。差异小于 {REFERENCE_BADGE_MIN}% 时，悬停可看具体数值。'),
            ('本轮记录',self.quality)])
    def set_snapshot(self,snapshot):
        latest=snapshot.get('quota_history') or {}
        # Keep other accounts in the ledger for switch-back and conflict
        # detection. Expose only the active identity to this view and calendar.
        if 'accounts' in latest:
            active=latest.get('active')
            rows=[a for a in latest['accounts'] if active is not None and a['id']==active]
            row=rows[0] if len(rows)==1 else None
            live=list(row['cycles']) if row else []
            prefix=f"{active}/archive/"
            archived=[]
            for c in latest.get('recovered',()):
                if (not live or not c.get('recovered') or not c.get('closed') or
                        not str(c.get('id','')).startswith(prefix)):continue
                first=live[-1]
                if c.get('precedes'):
                    # Trim only the inferred start in the display copy. The
                    # gap between plans is not a measured quota interval.
                    observed=first.get('first_observed')
                    if (archived or first['id']!=c['precedes'] or first['kind']!='inferred'
                            or not observed or c['end']>observed or first['start']>=observed):continue
                    live[-1]=dict(first,start=observed,previous_plan=c['plan'],observed_change=True)
                if c.get('end',float('inf'))<=(archived[-1] if archived else live[-1])['start']:
                    archived.append(c)
            latest=dict(latest,active=active if row else None,accounts=[row] if row else [],
                        cycles=live+archived,recovered=archived)
        def identity(ledger):
            return (ledger.get('active'),tuple(getattr(r,'identity','') for r in ledger.get('accounts',())))
        changed=identity(latest)!=identity(self.ledger)
        if changed and hasattr(self,'explanation'):
            # The explanation snapshots account-specific quality and totals.
            from shiboken6 import isValid
            if isValid(self.explanation):self.explanation.close()
        self.ledger=latest
        self.follow_account(refresh=not changed)
        if hasattr(self,'account_page'):
            from shiboken6 import isValid
            if isValid(self.account_page) and self.account_page.isVisible():self.account_page.sync()
    def follow_account(self,*,refresh=False):
        owner=self.ledger.get('active')
        follow=not refresh or self.selected_account!=owner or not self.cycles or self.selected_id==self.cycles[0]['id']
        self.selected_account=owner
        self.history=self.ledger
        self.cycles=self.history.get('cycles') or []
        if follow:self.selected_id=None
        if self.selected_id not in {c['id'] for c in self.cycles}:self.selected_id=self.cycles[0]['id'] if self.cycles else None
        labels=[(self.caption(c),c['id']) for c in self.cycles]
        if labels!=[(self.choice.itemText(i),self.choice.itemData(i)) for i in range(self.choice.count())]:
            blocked=self.choice.blockSignals(True);self.choice.clear()
            for title,key in labels:self.choice.addItem(title,key)
            self.choice.setCurrentIndex(self.choice.findData(self.selected_id));self.choice.blockSignals(blocked)
        elif self.choice.currentData()!=self.selected_id:
            blocked=self.choice.blockSignals(True)
            self.choice.setCurrentIndex(self.choice.findData(self.selected_id));self.choice.blockSignals(blocked)
        self.update_selected()
    def caption(self,c):
        return self.cycle_title(c)+'  '+date_text(c['start'],clock=True)
    def cycle_title(self,c):
        if c.get('recovered'):return '历史补录'
        if not c['closed']:return '本轮额度'
        index=next((i for i,x in enumerate(self.cycles) if x['id']==c['id']),0)
        rank=index+(1 if self.cycles and self.cycles[0]['closed'] else 0)
        return '上一轮额度' if rank<=1 else f'前{rank}轮额度'
    def select_current(self,*args):
        # The window and chart stay visible while the selected cycle settles.
        # A caption crossfade makes both dates faint during consecutive clicks.
        self.selected_id=self.choice.currentData()
        enabled=self.updatesEnabled()
        if enabled:self.setUpdatesEnabled(False)
        try:self.update_selected()
        finally:
            if enabled:self.setUpdatesEnabled(True)
    def select_id(self,key):
        index=self.choice.findData(key)
        if index>=0:self.choice.setCurrentIndex(index)
    def update_selected(self):
        c=next((c for c in self.cycles if c['id']==self.selected_id),None)
        self.choice.setEnabled(bool(self.cycles));self.plot.set_data(self.cycles,self.selected_id)
        index=self.choice.currentIndex();self.previous.setEnabled(index>=0 and index<len(self.cycles)-1);self.next.setEnabled(index>0)
        older=self.cycles[index+1] if 0<=index<len(self.cycles)-1 else None
        baseline=next((row for row in self.cycles if c and row['id']==c.get('baseline_cycle_id')),None)
        older=baseline or older
        if (c and c.get('recovered')) or (older and older.get('recovered')):older=None
        current_total=c.get('estimated_total') if c else None
        previous_total=older.get('estimated_total') if older else None
        matched=(c or {}).get('segment_comparison',{})
        if matched.get('sign'):
            current_total=round(matched['current']['total'])
            previous_total=round(matched['previous']['total'])
        held=any(item and item.get('estimate_as_of') for item in (c,older))
        blocked=any(self.history.get(k) for k in ('partial','pending','conflict'))
        partial_pair=partial_segment_count(c) or partial_segment_count(older)
        self.capacity_pair.setVisible(bool(older and not held and not blocked and not partial_pair and (current_total or previous_total)))
        self.current_capacity.setText(compact_tokens(current_total) if current_total else '—')
        self.previous_capacity.setText(compact_tokens(previous_total) if previous_total else '—')
        self.baseline_title.setText('对照 '+date_text(older['start']) if older and older.get('start') else '对照周期')
        reference_for=capacity_reference if c and c['closed'] else current_reference
        reference=reference_for(c,older,blocked or held)
        change=reference['change']
        observing=reference.get('observing')
        self.reference.numeric=change is not None
        self.reference.refresh_theme_colors()
        self.reference.setVisible(bool(observing or change is not None) and (not c or c.get('change') is None or bool(c.get('comparison_block'))))
        self.reference.setText(('初步参考差异 ' if reference['preliminary'] else '参考差异 ')+
                               (f'{change:+.1f}%' if change else '0.0%')+
                               '  按各自用法')
        if observing:
            self.reference.setText('参考差异观察中')
            if c and 'segments' in c:
                self.reference.setText('对照周期观测不足' if older and older.get('segment_drop',0)<REFERENCE_BASELINE_DROP
                                       else '参考差异尚未稳定' if c.get('segment_drop',0)>=REFERENCE_BADGE_DROP
                                       else f"参考差异观察 {c.get('segment_drop',0):g}/{REFERENCE_BADGE_DROP} 个百分点")
        baseline_note=('对照'+cycle_label(older)+'。') if older else ''
        reference_note=baseline_note+(observing or reference['reason'])
        if c and 'segments' in c:reference_note=segment_hover(c,matched,matched.get('reason',''))+'\n'+reference_note
        self.reference.setToolTip(reference_note)
        self.reference.setAccessibleDescription(reference_note)
        presentation=cycle_messages(c,self.history,older)
        self.comparison_heading.setVisible(not (c and c.get('recovered')))
        self.estimate_hint.setText(presentation['estimate'])
        self.estimate_hint.setVisible(not c or not c.get('estimated_total') or bool(c.get('estimate_as_of') or partial_segment_count(c)))
        self.comparison.setText(presentation['title']);self.comparison_reason.setText(presentation['reason'])
        self.coverage.setVisible(presentation['show_coverage']);self.coverage_text.setVisible(presentation['show_coverage'])
        self.coverage.setValue(round(min(20,presentation['coverage'])*10));self.coverage_text.setText(f"已观察 {presentation['coverage']:g} / 20 个百分点")
        if not c:
            self.choice.title='暂无额度周期';self.choice.short_title=self.choice.title;self.choice.setAccessibleDescription('');self.choice.animate_caption(self.choice.title,False);self.period_line.setText('等待账号额度' if 'accounts' in self.ledger else '重置后开始记录新一轮')
            self.metrics.set_values('—','—');self.quality='缺少额度记录，无法只靠 Token 还原总量。';return
        self.choice.title=quota_text(c);self.choice.short_title=quota_text(c,compact=True)
        self.choice.setAccessibleDescription(self.choice.title);self.choice.animate_caption(self.choice.title,False)
        self.period_line.setText(period_label(c));self.period_line.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.metrics.set_values('—' if c.get('unassigned') and not c['used'] else compact_tokens(c['used']),compact_tokens(c['estimated_total']) if c['estimated_total'] else '—')
        parts=[]
        if c.get('recovered'):parts.append('仅汇总可核对的历史用量，不参与当前额度估算。')
        elif c.get('estimate_as_of'):parts.append('上次估算 '+last_estimate(c))
        elif self.history.get('pending'):parts.append('正在补齐历史记录')
        elif partial_segment_count(c):parts.append(presentation['estimate'])
        elif not c['complete']:parts.append('部分记录受限')
        elif c.get('cached'):parts.append('保留上次完整统计')
        elif not c['fresh']:parts.append('额度待刷新')
        elif c.get('rise_pending'):parts.append('额度回升待确认')
        elif c.get('corrected'):parts.append('额度读数曾回升，本轮不推测')
        else:parts.append(f"已记录额度下降 {c['drop']:g} 个百分点")
        if c.get('per_percent'):parts.append('每 1% ≈ '+compact_tokens(round(c['per_percent']))+' Token')
        if c.get('model'):parts.append('主模型 '+c['model']+f"（{c.get('model_share',0):.0%}）")
        self.quality='\n'.join(parts)
