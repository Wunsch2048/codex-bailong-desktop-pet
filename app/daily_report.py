"""Manually opened, animated daily report anchored above the status bubble."""
from settings_controls import play_animation
from theme_registry import color as theme_color,chart_color
from theme_runtime import set_theme_style,theme_style_source,set_theme_text
import math,random
from collections import OrderedDict
from time import monotonic
from html import escape
from datetime import date,datetime,timedelta
from performance_metrics import measured
from PySide6.QtCore import Qt,QRect,QRectF,QPointF,QPoint,QSize,QEvent,Signal,QVariantAnimation,QEasingCurve,QAbstractAnimation,QTimer
from PySide6.QtGui import QPainter,QPainterPath,QPen,QColor,QFontMetrics,QPixmap,QRegion
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QToolButton,QScrollArea,QApplication,QSizePolicy,QProgressBar,QStackedWidget
from compact_bubble import font,INK,MUTED,FONT_CSS,action_button
from token_calendar import compact_tokens
from token_analytics import model_series,token_analogy
from book_reference import analogy as book_analogy,catalog as book_catalog
from chart_reveal import ChartReveal,RasterChart
from rate_chart import chart_cost_buckets,ComboChart,colors as rate_colors,rate_text,model_swatch,daily_rates,combined_rate
from report_metrics import ReportMetricPair
from report_calendar import DateButton,ReportCalendar
from report_dates import CALENDAR_PERIODS,DAY,axis_dates,date_bounds,period_text,range_key
from spring_motion import island_response,dismiss_progress,stage,EXPAND_MS,DISMISS_MS
from card_motion import card_geometry,paint_card

from ui_theme import MODEL_COLORS,PANEL,PRIMARY,SELECTED
from settings_controls import SlidingSegments
from quota_compare_ui import QuotaCompareView
from project_cost_ui import ProjectCosts,ProjectSearchBar,DailyCostButton,ExplanationOverlay,SmoothCostScroll,CostMoreButton
COLORS=MODEL_COLORS

# Radix Colors light: mauve for surfaces/text, purple for the quota accent.
CYCLE_SURFACE='#f5f0f8';CYCLE_INK='#393343';CYCLE_MUTED='#706879'
CYCLE_ACCENT='#8b78a6';CYCLE_TRACK='#e4dfea'

class ReportTabs(QWidget):
    """The selected tab travels on the body slide's clock, including reversals."""
    def __init__(self,animation):
        super().__init__()
        self.pill=None
        animation.valueChanged.connect(self.advance)
        animation.stateChanged.connect(self.state_changed)

    def current_rect(self,selected):
        return QRectF(self.pill if self.pill is not None else selected.geometry())

    def travel(self,source,target):
        self.pill=self.source=source;self.target=QRectF(target.geometry())
        self.update()

    def advance(self,progress):
        if self.pill is None:return
        self.pill=self.source.translated((self.target.x()-self.source.x())*progress,0.)
        self.update()

    def state_changed(self,state,old):
        if state==QAbstractAnimation.State.Stopped and self.pill is not None:
            self.pill=None
            self.update()

    def paintEvent(self,event):
        if self.pill is None:return
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(theme_color(PRIMARY)))
        p.drawRoundedRect(self.pill,7,7)


class ReportTabButton(QToolButton):
    def paintEvent(self,event):
        pill=self.parentWidget().pill
        if pill is None:
            super().paintEvent(event);return
        # Clip the moving accent's text instead of swapping label colours at
        # click time. Buttons stay live and keep their ordinary checked state.
        p=QPainter(self)
        highlight=QPainterPath();highlight.addRoundedRect(pill.translated(-self.x(),-self.y()),7,7)
        outside=QPainterPath();outside.addRect(QRectF(self.rect()));outside.addPath(highlight)
        p.setClipPath(outside);p.setPen(QColor(theme_color(MUTED)))
        p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,self.text())
        p.setClipPath(highlight)
        p.setPen(QColor(theme_color('#ffffff')))
        p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,self.text())


def tab(text,slot,checked=False,checkable=True):
    b=ReportTabButton() if checkable else QToolButton()
    b.setText(text);b.setCheckable(checkable);b.setChecked(checked);b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setCursor(Qt.CursorShape.PointingHandCursor);b.setFixedHeight(25)
    if checkable:b.setFixedWidth(50)
    set_theme_style(b,'QToolButton{'+FONT_CSS+'font-size:12px;font-weight:500;color:#706879;border:0;border-radius:7px;padding:1px 4px;background:transparent;}'
                    'QToolButton:hover{background:#f0e9f6;}QToolButton:checked{color:#ffffff;background:#75618d;font-weight:600;}')
    b.clicked.connect(slot);return b

class ScopeReadout(QLabel):
    def __init__(self,caption,parent=None):
        super().__init__(parent);self.caption=caption;self.unit=''
        self.setMinimumWidth(0);self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed);self.setFixedHeight(24)
    def value_layout(self):
        small=QFontMetrics(font(11));unit=small.horizontalAdvance(self.unit)+3 if self.unit else 0
        minimum=small.horizontalAdvance(self.caption)+4
        for size in (16,15,14,13,12,11):
            large=font(size,True);available=self.width()-unit-QFontMetrics(large).horizontalAdvance(self.text())
            if available>=minimum:break
        return large,max(minimum,min(available,small.horizontalAdvance('全模型速率')+6)),unit
    def paintEvent(self,event):
        p=QPainter(self);small=font(11);large,x,unit_width=self.value_layout();fm=QFontMetrics(large)
        baseline=(self.height()-fm.height())//2+fm.ascent()
        p.setFont(small);p.setPen(QColor(theme_color(MUTED)));p.drawText(0,baseline,self.caption)
        shown=fm.elidedText(self.text(),Qt.TextElideMode.ElideRight,max(0,self.width()-x-unit_width))
        p.setFont(large);p.setPen(QColor(theme_color(INK)));p.drawText(x,baseline,shown)
        if self.unit:
            p.setFont(small);p.setPen(QColor(theme_color(MUTED)));p.drawText(x+fm.horizontalAdvance(shown)+3,baseline,self.unit)

class OverviewStats(QWidget):
    def __init__(self,report,parent=None):
        super().__init__(parent);self.report=report
    def set_columns(self,width):
        self.columns=2;self.setFixedHeight(126)
    def cell_rect(self,index):
        width=(self.width()-4)/2
        return QRectF((index%2)*(width+4),18+(index//2)*41,width,37)
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing);r=self.report
        cells=[('会话数',f"{r.get('sessions',0):,}"),('活跃天数',str(r.get('active_days',0))),
               ('Token 总量',compact_tokens(r.get('all_total',0))),('最常用模型',r.get('favorite_model','暂无记录')),
               ('消息数',f"{r.get('messages',0):,}"),('高峰时段',f"{r['peak_hour']:02}:00–{r['peak_hour']+1:02}:00" if r.get('peak_hour') is not None else '暂无用量')]
        p.setPen(QColor(theme_color(INK)));p.setFont(font(12,True));p.drawText(QRectF(1,0,self.width()-2,16),Qt.AlignmentFlag.AlignVCenter,'累计统计')
        p.drawText(QRectF(1,105,self.width()-2,18),Qt.AlignmentFlag.AlignVCenter,'昨日')
        p.setPen(QColor(theme_color(MUTED)));p.setFont(font(11))
        day=r.get('day','')
        shown=axis_dates(day,day,reference=r.get('through'))[0] if day else ''
        p.drawText(QRectF(32,105,self.width()/2-32,18),Qt.AlignmentFlag.AlignVCenter,shown)
        p.drawText(QRectF(1,105,self.width()-2,18),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,f"{r.get('messages',0):,} 条消息")
        for i,(label,value) in enumerate(cells[:4]):
            rect=self.cell_rect(i)
            p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(theme_color('#f1ecf6')));p.drawRoundedRect(rect,6,6)
            p.setPen(theme_color(MUTED));p.setFont(font(11));p.drawText(rect.adjusted(8,2,-5,-20),Qt.AlignmentFlag.AlignVCenter,label)
            p.setPen(theme_color(INK));p.setFont(font(12 if i==3 else 15,True))
            p.drawText(rect.adjusted(8,17,-5,-2),Qt.AlignmentFlag.AlignVCenter,QFontMetrics(p.font()).elidedText(value,Qt.TextElideMode.ElideRight,round(rect.width()-13)))

class ModelUsageSummary(ReportMetricPair):
    def __init__(self):
        super().__init__(('单日峰值','日均用量'),'report_model_usage_summary')

    def set_usage(self,series,model,total):
        peak=series['model_peaks'].get(model) if model else series['peak']
        self.set_values(*(compact_tokens(peak),compact_tokens(round(total/series['days']))) if peak is not None else ('—','—'))

class ReportPlot(QWidget,RasterChart,ComboChart):
    hoverText=Signal(str)
    def __init__(self,report,mode='line',period='7d',selected=None,parent=None,series=None):
        super().__init__(parent);self.report=report;self.mode=mode;self.series=(series if series is not None else model_series(report,period)) if mode=='bars' else None
        self.selected=selected;self.hits=[];self.points=[];self._hover='';self._resume_time=None;self.setMouseTracking(True);self.setFixedHeight(94)
        self.reveal=ChartReveal(self,420 if mode=='line' else 620);self.init_combo();self._pending_chart_data=False
        self.reveal.animation.finished.connect(self._apply_chart_data)
        self._axis_font=font(10,True);self._axis_metrics=QFontMetrics(self._axis_font)
    def set_data(self,report,series=None,selected=None):
        context=lambda r,s,selection:(r.get('day'),(s or {}).get('start'),(s or {}).get('end'),selection)
        held=self.hold_inspection() if context(self.report,self.series,self.selected)==context(report,series,selected) else None
        if held is None:self.dismiss_inspection()
        self.report=report;self.series=series;self.selected=selected
        self._pending_inspection=held
        if self.reveal.animation.state()==QAbstractAnimation.State.Running and getattr(self,'_layer_key',None) is not None:
            # Keep this entry's axes/columns fixed when a background scan
            # delivers another snapshot. Commit the latest data once landed.
            self._pending_chart_data=True;return
        self._pending_chart_data=False;self.hits=[];self.invalidate_layers();self._set_hover('');self.resume_inspection(held);self._pending_inspection=None;self.update()
    def _apply_chart_data(self):
        if not self._pending_chart_data:return
        self._pending_chart_data=False;self.hits=[];self.invalidate_layers();self._set_hover('');self.resume_inspection(getattr(self,'_pending_inspection',None));self._pending_inspection=None;self.update()
    def begin_reveal(self):self._apply_chart_data();self.ensure_layers();self._resume_time=None;self.reveal.prepare()
    def freeze_reveal(self):
        if self.reveal.animation.state()==QAbstractAnimation.State.Running:self._resume_time=self.reveal.animation.currentTime()
        self.reveal.stop()
    def start_reveal(self):
        if getattr(self.window(),'chart_covered',False):return
        from settings_controls import motion_enabled
        if not motion_enabled():
            self._resume_time=None;self.reveal.prepare();return
        if self._resume_time is not None and self.isVisible():
            ms=self._resume_time;self._resume_time=None
            self.reveal.animation.start();self.reveal.animation.setCurrentTime(ms)
        else:self.reveal.start()
    def showEvent(self,event):
        super().showEvent(event)
        # Newly inserted scroll-area children are not visible in the click
        # handler. Start after their first layout/show, rather than lose the
        # pending reveal forever. Hidden/replaced plots cannot start a timer.
        if self.reveal.pending or self._resume_time is not None:QTimer.singleShot(0,self,self.start_reveal)
    def hideEvent(self,event):self.dismiss_inspection();self.reveal.stop();super().hideEvent(event)
    def chart_rect(self):
        top=19 if self.mode=='line' else math.ceil(self._axis_metrics.height()/2)+2
        return QRectF(3,top,max(1,self.width()-9),max(1,self.height()-self._axis_metrics.height()-6-top))
    def chart_mode(self):return self.mode
    trace_color=COLORS[0]
    def paintEvent(self,event):self.paint_combo()
    def render_layers(self,p,dynamic):
        if self.mode=='line':
            self._render_combo(p,dynamic)
            return
        chart=self.chart_rect()
        series=self.series
        selected=self.selected
        bins=[]
        for bucket in series['bins']:
            models={selected:bucket['values'].get(selected,0)} if selected else bucket['values']
            label=bucket['start'] if bucket['start']==bucket['end'] else bucket['start']+' 至 '+bucket['end']
            bins.append(dict(bucket,label=label,models=models,value=sum(models.values()),future=bucket['start']>series['through']))
        rates=(self.report.get('rates') or {}).get('days') or {}
        items=daily_rates(bins,{day:value for day,value in rates.items() if day<=series['through']})
        order={entry['model']:index for index,entry in enumerate(series['models'])}
        rate_label='全模型回合均速' if selected else '回合均速'
        self.combo_layers(p,dynamic,bins,items,chart,by_model=True,model_order=order,rate_label=rate_label,
                          cost_buckets=chart_cost_buckets(bins,self.report.get('_projects'),selected=selected,through=series['through']))
        self.hits=[(record['rect'],record['label']+'  '+record['amount']) for record in self._combo_records]
        self.points=[QPointF(record['rect'].center().x(),chart.bottom()) for record in self._combo_records]
        p.setFont(self._axis_font);p.setPen(theme_color(MUTED))
        labels=axis_dates(series['start'],series['end'],reference=self.report.get('through'))
        for edge,label in enumerate(labels):
            x=chart.center().x() if edge else chart.left()
            align=Qt.AlignmentFlag.AlignRight if edge else Qt.AlignmentFlag.AlignLeft
            p.drawText(QRectF(x,chart.bottom()+4,chart.width()/2,self._axis_metrics.height()+2),
                       align|Qt.AlignmentFlag.AlignVCenter,label)
        if not any(bucket['value'] for bucket in bins):
            p.drawText(chart,Qt.AlignmentFlag.AlignCenter,'暂无 Token 用量')
    def _render_combo(self,p,dynamic):
        values=self.report.get('hours',[0]*24);plot=self.chart_rect()
        models=self.report.get('hour_models') or []
        bins=[dict(label=f'{i:02}:00–{i+1:02}:00',value=v,models=models[i] if i<len(models) else {}) for i,v in enumerate(values)]
        rates=self.report.get('rates') or {}
        items=rates.get('yesterday') or []
        self.combo_layers(p,dynamic,bins,items,plot,by_model=True,output_rates=rates.get('yesterday_output') or [])
        self.hits=[(r['rect'],b['label']+'  '+format(b['value'],',')+' Tokens') for r,b in zip(self._combo_records,bins)]
        self.points=[QPointF(r['rect'].center().x(),plot.bottom()) for r in self._combo_records]
        theme,bar,line=rate_colors();p.setFont(font(10));p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(bar));p.drawRoundedRect(QRectF(3,3,5,7),1,1)
        if any(models):
            p.setBrush(QColor(model_swatch(0)));p.drawRoundedRect(QRectF(3,3,5,7),1,1)
        p.setPen(QColor(theme['muted']));p.drawText(QRectF(12,0,53,16),Qt.AlignmentFlag.AlignVCenter,'模型用量' if any(models) else '用量')
        p.setPen(QPen(QColor(line),1.8));p.drawLine(QPointF(62,7),QPointF(74,7));p.setPen(QColor(theme['muted']));p.drawText(QRectF(79,0,85,16),Qt.AlignmentFlag.AlignVCenter,'小时输出速率')
        p.setPen(QColor(theme['muted']));p.setFont(font(10))
        for f,label in [(0,'00时'),(.5,'12'),(1,'24时')]:
            p.drawText(QRectF(plot.left()+f*plot.width()-(32 if f==1 else 15 if f==.5 else 0),plot.bottom()+2,32,18),Qt.AlignmentFlag.AlignVCenter|(Qt.AlignmentFlag.AlignRight if f==1 else Qt.AlignmentFlag.AlignLeft),label)
    def keyPressEvent(self,event):
        if not self.combo_key(event):super().keyPressEvent(event)
    def focusOutEvent(self,event):
        if event.reason()!=Qt.FocusReason.ActiveWindowFocusReason:self.leave_inspection()
        super().focusOutEvent(event)
    def mouseMoveEvent(self,event):
        self.inspect_at(event.position())
        hovered=''
        for rect,text in self.hits:
            if rect.contains(event.position()):hovered=text;break
        self._set_hover(hovered)
        super().mouseMoveEvent(event)
    def _set_hover(self,text):
        if text!=self._hover:self._hover=text;self.hoverText.emit(text)
    def leaveEvent(self,event):self.leave_inspection();self._set_hover('');super().leaveEvent(event)

class ModelRow(QToolButton):
    def __init__(self,item,total,index,selected,slot):
        super().__init__();self.item=item;self.total=total;self.index=index;self.selected=selected
        self.setFixedHeight(38);self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor);self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(item['model']+f"  {item['total']:,} Tokens")
        self.setCheckable(True);self.setChecked(selected)
        self.clicked.connect(slot)
    def title_layout(self):
        amount=compact_tokens(self.item['total'])
        share=f"{self.item['total']/max(1,self.total)*100:.1f}%"
        # Leave a fixed slot for the checkmark so selecting a row never shifts its numbers.
        percent_width=QFontMetrics(font(11)).horizontalAdvance('100.0%')+2
        amount_width=QFontMetrics(font(12,True)).horizontalAdvance(amount)+2
        left=self.width()-22-percent_width-6-amount_width
        return left,amount_width,amount,percent_width,share
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent=QColor(theme_color(PRIMARY))
        if self.selected or self.underMouse():
            fill=QColor(accent)
            fill.setAlpha(30 if self.isDown() else 22 if self.selected else 12)
            outline=QColor(accent);outline.setAlpha(90)
            p.setPen(QPen(outline,1) if self.selected else Qt.PenStyle.NoPen)
            p.setBrush(fill);p.drawRoundedRect(QRectF(self.rect()).adjusted(2.5,1.5,-2.5,-1.5),7,7)
        swatch=QColor(theme_color(MUTED) if self.item.get('no_usage') else model_swatch(self.index))
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(swatch)
        p.drawRoundedRect(QRectF(9,9,7,7),2,2)
        left,amount_width,amount,percent_width,share=self.title_layout()
        p.setFont(font(11));p.setPen(QColor(theme_color(MUTED)))
        p.drawText(QRectF(self.width()-22-percent_width,3,percent_width,18),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,share)
        p.setFont(font(12,True));p.setPen(QColor(theme_color(INK)))
        p.drawText(QRectF(left,3,amount_width,18),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,amount)
        if self.selected:p.setPen(accent)
        name_width=max(0,left-26)
        name=QFontMetrics(p.font()).elidedText(self.item['model'],Qt.TextElideMode.ElideRight,name_width)
        p.drawText(QRectF(22,3,name_width,18),Qt.AlignmentFlag.AlignVCenter,name)
        if self.selected:
            p.setPen(QPen(accent,1.5,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
            x=self.width()-13
            p.drawLine(QPointF(x-3,13),QPointF(x-1,15));p.drawLine(QPointF(x-1,15),QPointF(x+3,10))
        p.setPen(QColor(theme_color(MUTED)));p.setFont(font(11))
        detail='输入 '+compact_tokens(self.item['input'])+'    输出 '+compact_tokens(self.item['output']) if self.item['known'] else '输入和输出记录不完整'
        if self.item.get('no_usage'):detail='本期无用量，点击取消筛选'
        p.drawText(QRectF(22,19,self.width()-31,16),Qt.AlignmentFlag.AlignVCenter,detail)

class DailyReport(QWidget):
    refreshRequested=Signal()
    GAP=6
    PAD=8
    MIN_WIDTH=268
    def __init__(self,bubble):
        flags=Qt.WindowType.Tool|Qt.WindowType.FramelessWindowHint
        from surface_policy import card_layer
        layer=card_layer(bubble)
        if layer=='top':flags|=Qt.WindowType.WindowStaysOnTopHint
        elif layer=='bottom':flags|=Qt.WindowType.WindowStaysOnBottomHint
        super().__init__(bubble,flags);self.bubble=bubble;self.requested=False;self.page='overview';self.period='all';self.selected_model=None
        self.snapshot={};self.natural_height=412;self._overview_height=412;self.fraction=0.;self._building=False
        self.book_index=0;self._book_opened=False
        self._animating=False;self._frame=None;self._pending_rebuild=False;self._syncing=False;self._series_cache={}
        self.refresh_busy=False;self._body_cache={};self._data_revision=0
        self.calendar=None;self.calendar_picks={'models':{},'projects':{}}
        self._calendar_transition=False;self._failed_cost_range=None
        self._cost_range_cache=OrderedDict()
        self._calendar_usage={};self._calendar_usage_rows=None
        self._host_open_page=None;self._host_prepared_page=None;self._host_return=False;self._host_closing=False
        self.setWindowTitle('白龙数据面板');self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating);self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        set_theme_style(self,'QLabel{'+FONT_CSS+'color:#393343;background:transparent;}QScrollArea{border:0;background:transparent;}QScrollBar:vertical{background:#f5f0f8;width:7px;margin:0;border-radius:3px;}QScrollBar::handle:vertical{background:#c7b7d7;min-height:18px;border-radius:3px;}QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}')
        self.surface=QWidget(self);self.surface.installEventFilter(self);self.layout=QVBoxLayout(self.surface);self.layout.setContentsMargins(10,8,10,8);self.layout.setSpacing(5)
        from data_page_motion import BodyPageFade
        self.page_fade=BodyPageFade(self.surface)
        self._page_motion_scope=False
        self.page_fade.animation.finished.connect(self._page_motion_finished)
        self.refresh_button=action_button('refresh','刷新数据面板',parent=self.surface,hit_size=28)
        self.refresh_button.setObjectName('report_refresh');self.refresh_button.clicked.connect(self.request_refresh)
        self.refresh_button.hide()
        self.animation=QVariantAnimation(self);self.animation.setDuration(260);self.animation.setEasingCurve(QEasingCurve.Type.Linear)
        self.animation.valueChanged.connect(self._advance);self.animation.finished.connect(self._finished)
        from linked_report_motion import LinkedReportMotion
        self.follow=LinkedReportMotion(self);self.animation.finished.connect(bubble._apply_pending_mode)
        bubble.size_transition.animation.finished.connect(self._host_motion_finished)
        bubble.installEventFilter(self);self.hide();self.rebuild()
    def label(self,text,size=11,bold=False):
        size=max(11,size)
        w=QLabel(text);w.setFont(font(size,bold));w.setTextFormat(Qt.TextFormat.PlainText)
        # Bubble's inherited QLabel rule otherwise overrides setFont(…).
        set_theme_style(w,FONT_CSS+f'font-size:{size}px;font-weight:{600 if bold else 400};color:{"#393343" if bold else "#706879"};background:transparent;');return w
    def card(self,name):
        w=QWidget();w.setObjectName(name)
        set_theme_style(w,'QWidget#'+name+'{background:#f5f0f8;border-radius:7px;}')
        layout=QVBoxLayout(w);layout.setContentsMargins(8,5,8,5);layout.setSpacing(0)
        return w,layout
    def secondary(self,label):
        set_theme_style(label,theme_style_source(label)+'color:#62576e;background:transparent;');return label
    def set_snapshot(self,snapshot):
        snapshot=snapshot or {};previous=self.snapshot
        r=snapshot.get('report') or {};old=previous.get('report') or {}
        if r and not r.get('through') and snapshot.get('today'):
            r=dict(r,through=snapshot['today'])
            snapshot=dict(snapshot,report=r)
        self.snapshot=snapshot
        if r==old and all(snapshot.get(k)==previous.get(k) for k in ('partial','unavailable','refresh_failed','readable_files','week_cycle','quota_history','projects')):
            # Private identities intentionally do not participate in dict or JSON
            # comparisons. A rebuilt ledger may reuse an account row number.
            def handles(source):
                history=source.get('quota_history') or {}
                return tuple(getattr(row,'identity','') for row in history.get('accounts',()))
            if handles(snapshot)==handles(previous):return
        self._data_revision+=1
        changed_day=any(r.get(key)!=old.get(key) for key in ('day','through'))
        if changed_day or r.get('daily_models')!=old.get('daily_models'):self._series_cache.clear()
        if self._animating or self.follow.active:
            self._pending_rebuild=True;return
        if self.requested:
            if r and self.report:
                self.report=r
                self.day_label.setText('本机记录' if self.page=='overview' else '')
                if self.page=='overview':
                    self.stats.report=r;self.stats.update()
                    self.hour_total.setText(compact_tokens(r.get('yesterday_total',0)));self.daily_cost.set_data(r,self.snapshot.get('projects'))
                    if any(r.get(key)!=old.get(key) for key in ('hours','hour_models','rates')):self.plot.set_data(r)
                    self.readout.setText(self._daily_readout(r))
                    self._update_analogy(r)
                elif self.page=='models':
                    if changed_day:self.ensure_chrome(r)
                    self._update_models()
                elif self.page=='projects':self._update_projects()
                else:self._update_cycle()
                self.note_label.setText(self._note(r));self.update()
                self._update_data_state()
                self._refresh_calendar()
                if self.page=='overview':self.sync_geometry()
                self._refresh_page_frame()
            else:
                self.rebuild();self.sync_geometry();self.chart_entry()
    def _daily_readout(self,r):
        item=(r.get('rates') or {}).get('yesterday_mean') or {}
        return '昨日回合均速  '+(rate_text(item) if item.get('rate') is not None else '—')
    def open_yesterday_cost(self):
        self.calendar_picks['projects'].pop(DAY,None)
        self.period=DAY;self.set_page('projects')
        self.ensure_chrome(self.report)
        view=self.project_view
        view.search.clear();view.archive='all'
        blocked=view.archive_control.blockSignals(True);view.archive_control.setCurrentIndex(view.archive_control.findData('all'),False);view.archive_control.blockSignals(blocked)
        self._update_projects();view.reset_navigation()

    def show_cost_explanation(self):
        ExplanationOverlay(self.scroll.viewport(),'金额怎么估算',[
            '按本机 Token 记录折算成 API 等价金额，单位为美元。它不是 Plus 或 Pro 订阅账单。',
            '非缓存输入 × 输入价\n＋ 缓存输入 × 缓存价\n＋ 输出 × 输出价',
            '推理已包含在输出中。未知模型、价格或计数不完整的部分不当作零元。',
            '回合均速为输出 Token（含推理）除以整轮任务耗时，包含思考、工具和等待，不能据此直接断定模型限速。首 Token 等待仅在有可靠记录时显示。',
            '小时输出速率按日志中的输出增量和采样时长计算。间隔超过 5 分钟的采样留空，跨整点的短区间按时长分摊。',
            '昨日按本地时间 00:00–24:00 统计。点击昨日金额可查看当日全部项目，含已归档项目。'])

    def request_refresh(self):
        if self.refresh_busy:return
        self.set_refresh_busy(True);self.refreshRequested.emit()
    def set_refresh_busy(self,busy):
        self.refresh_busy=bool(busy);self.refresh_button.set_busy(self.refresh_busy)
        self.refresh_button.setToolTip('正在刷新数据…' if busy else '刷新数据')
    def finish_refresh(self,success=True):
        self.refresh_busy=False;self.refresh_button.finish(success)
        self.refresh_button.setToolTip('数据已刷新' if success else '刷新失败，保留上次统计；点击重试')
    def _series(self):
        bounds=self._calendar_bounds('models');key=(self.period,bounds)
        if key not in self._series_cache:
            self._series_cache[key]=model_series(self.report,self.period,bounds) if bounds else model_series(self.report,self.period)
            while len(self._series_cache)>10:self._series_cache.pop(next(iter(self._series_cache)))
        series=self._series_cache[key]
        if self.selected_model and self.selected_model not in self._model_calendar_data():self.selected_model=None
        return series
    def _model_calendar_data(self):
        rows=self.report.get('daily_models')
        if rows is not self._calendar_usage_rows:
            available={}
            for row in rows or ():
                if row['total']>0:available.setdefault(row['model'],set()).add(date.fromisoformat(row['day']))
            self._calendar_usage=available;self._calendar_usage_rows=rows
        return self._calendar_usage
    def _cutoff(self,kind):
        report=self.snapshot.get('report') or {}
        projects=(self.snapshot.get('projects') or {}) if kind=='projects' else {}
        value=projects.get('today') or report.get('through') or self.snapshot.get('today')
        if value:return date.fromisoformat(value)
        # Legacy summaries identify only their last completed day.
        value=projects.get('yesterday') or report.get('day')
        return date.fromisoformat(value) if value else date.today()
    def _calendar_bounds(self,kind):
        if self.period not in CALENDAR_PERIODS:return None
        default=self._cutoff(kind)
        if self.period==DAY:
            yesterday=(self.snapshot.get('projects') or {}).get('yesterday') or (self.snapshot.get('report') or {}).get('day')
            if yesterday:default=date.fromisoformat(yesterday)
        return date_bounds(self.period,self.calendar_picks[kind].get(self.period,default))
    def _watch_project_range(self,bounds,*,refresh=True):
        activity=getattr(self.bubble.owner_pet(),'activity',None)
        watch=getattr(activity,'set_project_range',None)
        if watch:
            if refresh:watch(bounds)
            else:watch(bounds,refresh=False)
        return bool(watch)
    def _update_projects(self):
        projects=self.snapshot.get('projects') or {}
        bounds=self._calendar_bounds('projects')
        title=period_text(self.period,bounds,cost=True,reference=self._cutoff('projects'))
        period=self.period
        if bounds and (projects.get('today') or projects.get('yesterday') or self.period in self.calendar_picks['projects']):
            period=DAY if self.period==DAY and bounds[0].isoformat()==projects.get('yesterday') else range_key(bounds)
        custom=period.startswith('calendar:')
        ranges=projects.get('ranges',{})
        cached=False
        if custom:
            revision=projects.get('price_revision')
            key=(period,revision)
            if period in ranges and not projects.get('initial_pending'):
                rows=ranges[period]
                if key not in self._cost_range_cache or self._cost_range_cache[key][1] is not rows:
                    self._cost_range_cache[key]=(monotonic(),rows)
                self._cost_range_cache.move_to_end(key)
                if len(self._cost_range_cache)>8:self._cost_range_cache.popitem(last=False)
            elif key in self._cost_range_cache:
                stamp,rows=self._cost_range_cache[key]
                if monotonic()-stamp<120:
                    projects=dict(projects,ranges=ranges|{period:rows})
                    cached=True
        default=custom and self.period!=DAY and bounds==date_bounds(self.period,self._cutoff('projects'))
        requested=bounds if custom and self.requested and (not default or period not in ranges) else None
        watching=self._watch_project_range(requested,refresh=False) if cached else self._watch_project_range(requested)
        if custom and period not in projects.get('ranges',{}):
            failed=bool(self.snapshot.get('refresh_failed')) or self._failed_cost_range==bounds
            projects=dict(projects,calendar_loading=watching and not failed,calendar_error=failed)
        elif self._failed_cost_range==bounds:self._failed_cost_range=None
        self.project_view.set_data(projects,period,date_caption=title,calendar_enabled=bounds is not None)
    def cost_range_failed(self,bounds):
        if self.requested and self.page=='projects' and bounds==self._calendar_bounds('projects'):
            self._failed_cost_range=bounds;self._update_projects()
    def _calendar_args(self,kind):
        cutoff=self._cutoff(kind)
        if kind=='quota':
            cycles=self.cycle_view.cycles;selected=self.cycle_view.selected_id
            if not cycles or selected is None:return
            args=(selected,cutoff,(),cycles)
        else:
            bounds=self._calendar_bounds(kind)
            if bounds is None:return
            if kind=='models':
                available=self._model_calendar_data()
                all_days=set().union(*available.values())
                days=available.get(self.selected_model,()) if self.selected_model else all_days
            else:
                days={date.fromisoformat(day) for day in (self.snapshot.get('projects') or {}).get('calendar_days',())}
                all_days=days
            checked=((self.snapshot.get('projects') or {}) if kind=='projects' else self.snapshot).get('checked')
            earliest=min(min(all_days,default=cutoff),bounds[0])
            args=(bounds[0],cutoff,{day for day in days if day<=cutoff},(),earliest,checked)
        return args
    def _refresh_calendar(self):
        if not self.calendar:return
        args=self._calendar_args(self.calendar.kind)
        if args is None:self.close_calendar(False)
        else:self.calendar.refresh_choices(*args)
    def open_calendar(self,kind):
        if self.calendar or self._animating or self.follow.active:return
        args=self._calendar_args(kind)
        if args is None:return
        before=self._calendar_frame()
        if self.plot:self.plot.freeze_reveal()
        self.page_fade.clear()
        self.calendar=ReportCalendar(self.surface,kind,self.period,*args)
        self.calendar.set_surface_scale(self.bubble.card_pixels)
        self.calendar.cancelled.connect(self.close_calendar)
        self.calendar.accepted.connect(self.apply_calendar)
        self.calendar.setGeometry(self.surface.rect());self.calendar.show();self.calendar.raise_()
        self.calendar.setFocus(Qt.FocusReason.OtherFocusReason)
        self._calendar_slide(before,1)
    def _calendar_slide(self,before,direction):
        from panel_transition import settle_visible
        settle_visible(self.surface)
        self._calendar_transition=before is not None
        if self._calendar_transition:
            self.page_fade.present(before,self.page_fade.snapshot(self.surface),self.surface.rect(),direction=direction)
    def _calendar_frame(self):
        from settings_controls import motion_enabled
        if not motion_enabled() or not self.isVisible():return None
        if self._calendar_transition and self.page_fade.isVisible():return self.page_fade.current_frame()
        return self.page_fade.snapshot(self.surface)
    def close_calendar(self,animate=True):
        if self.calendar is None:return
        before=self._calendar_frame() if animate else None
        self.page_fade.clear();self._calendar_transition=False
        calendar=self.calendar;self.calendar=None;calendar.hide();calendar.deleteLater()
        if animate:self._calendar_slide(before,-1)
        if not self._calendar_transition and self.isVisible() and self.requested and self.plot:self.plot.start_reveal()
    def apply_calendar(self,value):
        if self.calendar is None:return
        kind=self.calendar.kind
        if kind=='quota':self.cycle_view.select_id(value)
        else:
            self.calendar_picks[kind][self.period]=value
            if kind=='models':
                self.ensure_chrome(self.report);self._update_models()
            else:
                self._failed_cost_range=None
                self.project_view.reset_navigation();self._update_projects()
        self.close_calendar()
    @property
    def chart_covered(self):
        # Deferred show callbacks and width landings can also ask the chart
        # to resume. They must not spend its one-shot reveal under a cover.
        return bool(self.calendar or self.page_fade.isVisible() or self._animating or self.follow.active)
    def chart_entry(self):
        if not self._animating and not self.follow.active and self.plot:
            self.plot.begin_reveal()
            if self.page_fade.animation.state()==QAbstractAnimation.State.Running:self._refresh_page_frame()
            else:QTimer.singleShot(0,self.plot,self.plot.start_reveal)
    def _refresh_page_frame(self):
        if self.page_fade.slide and self.page_fade.animation.state()==QAbstractAnimation.State.Running:
            if self._calendar_transition:
                from panel_transition import settle_visible
                settle_visible(self.calendar or self.surface)
                self.page_fade.next_frame=self._capture_page(self.surface.rect())
            else:
                self.page_fade.next_frame=self._capture_page(self.page_fade.geometry()) if self._page_motion_scope else self.page_fade.snapshot(self.scroll)
    def _page_rect(self,include_scope):
        if not include_scope:return self.scroll.geometry()
        top=self.nav_panel.y()+27
        return QRect(self.scroll.x(),top,self.scroll.width(),max(1,self.surface.height()-self.layout.contentsMargins().bottom()-top))
    def _capture_page(self,rect,include_cover=False):
        """Composite ready siblings; never hide a live native cover to capture.

        Scope controls and body travel together when their shared layout changes.
        Navigation/header and the native panel remain outside this rectangle.
        """
        from data_page_motion import PageFade
        ratio=self.surface.devicePixelRatioF();frame=QPixmap(round(rect.width()*ratio),round(rect.height()*ratio));frame.setDevicePixelRatio(ratio)
        frame.fill(QColor(theme_color('#fcfafc')));p=QPainter(frame)
        try:
            for child in self.surface.findChildren(QWidget,options=Qt.FindChildOption.FindDirectChildrenOnly):
                if child is self.page_fade and not include_cover:continue
                if child.isVisibleTo(self.surface) and rect.intersects(child.geometry()):
                    image=PageFade.snapshot(child);p.drawPixmap(child.pos()-rect.topLeft(),image)
        finally:p.end()
        return frame
    def set_page(self,page):
        self.close_calendar(False)
        if self.page=='projects' and page!='projects':self._watch_project_range(None)
        if self.page==page:
            if page=='projects':self.project_view.select(None)
            self.page_buttons[page].setChecked(True);return
        if page=='models' and self.period=='yesterday':self.period='all'
        from settings_controls import motion_enabled
        frame=None;previous=self.page
        tab_start=self.tabs.current_rect(self.page_buttons[previous])
        scope_change=previous in ('models','projects') or page in ('models','projects')
        include_scope=scope_change or (self.page_fade.isVisible() and self._page_motion_scope)
        if self.isVisible() and not self._animating and not self.follow.active and motion_enabled():
            if self.plot:self.plot.freeze_reveal()
            if include_scope or self._calendar_transition:
                frame=self._capture_page(self._page_rect(include_scope),include_cover=True)
            else:
                frame=self.page_fade.current_frame() if self.page_fade.isVisible() else self.page_fade.snapshot(self.scroll)
        from panel_transition import present_barrier
        guarded=self.isVisible() and not self._animating and not self.follow.active and QApplication.platformName()=='windows'
        opacity=self.windowOpacity()
        if guarded:
            self.follow.shield.present(self.grab(),self.geometry());present_barrier();self.setWindowOpacity(0.)
        enabled=self.updatesEnabled();self.setUpdatesEnabled(False)
        try:
            self.page_fade.clear();self._calendar_transition=False
            self.page=page;self.rebuild();self.sync_geometry();self.layout.activate()
            # A newly shown scope can auto-focus its first button before the
            # inactive Tool settles, tinting only the transition snapshot.
            # Explicit navigation focuses the reader; background data updates
            # never take this path or disturb an input already being edited.
            self.scroll.setFocus(Qt.FocusReason.OtherFocusReason)
            if page=='projects':self.project_view.reset_navigation()
            self._page_motion_scope=include_scope
            rect=self._page_rect(include_scope)
            if frame is not None:self.page_fade.hold(frame,rect)
            self.setUpdatesEnabled(enabled)
            if frame is not None:
                # Resolve only this report's descendants. A global flush can
                # run unrelated card layout work during native handoff.
                from panel_transition import settle_visible
                settle_visible(self.surface if include_scope else self.scroll)
                if self.plot:self.plot.begin_reveal()
                target=self._capture_page(rect) if include_scope else self.page_fade.snapshot(self.scroll)
                order=('overview','models','cycle','projects')
                self.tabs.travel(tab_start,self.page_buttons[page])
                self.page_fade.present(frame,target,rect,direction=1 if order.index(page)>order.index(previous) else -1)
                self.scroll.repaint()
            else:self.chart_entry()
        finally:
            self.setUpdatesEnabled(enabled)
            if guarded:
                self.repaint();self.setWindowOpacity(opacity);self.repaint();present_barrier()
                self.follow.park(self.follow.shield)
    def _page_motion_finished(self):
        self._calendar_transition=False
        if self.requested and self.isVisible() and self.plot and not self.calendar:self.plot.start_reveal()
    def set_period(self,period):
        if self.period==period:
            if period in self.range_buttons:self.range_buttons[period].setChecked(True)
            return
        self.period=period
        self.ensure_chrome(self.report,animate_period=True)
        if self._animating or self.follow.active:self._pending_rebuild=True;return
        self.page_fade.clear()
        if self.page=='models' and self.report:self._update_models();self.chart_entry()
        elif self.page=='projects' and hasattr(self,'project_view'):self.project_view.reset_navigation();self._update_projects()
    def select_model(self,model):
        self.selected_model=None if self.selected_model==model else model
        if self._animating or self.follow.active:self._pending_rebuild=True;return
        self.page_fade.clear()
        if self.page=='models' and self.report:
            # The plot is already on screen. Restarting its entrance scales
            # every bar to zero and briefly makes the chart look collapsed.
            self.plot.reveal.stop()
            self.plot._resume_time=None
            self.plot.reveal.pending=False
            self.plot.reveal.progress=1.
            self._update_models()
    def _update_models(self):
        series=self._series()
        shown=next((m['total'] for m in series['models'] if m['model']==self.selected_model),0) if self.selected_model else series['total']
        self.model_total.setText(compact_tokens(shown))
        self.plot.set_data(dict(self.report,_projects=self.snapshot.get('projects')),series,self.selected_model)
        self.model_usage.set_usage(series,self.selected_model,shown)
        for period,button in self.range_buttons.items():button.setChecked(period==self.period)
        if self.period_control:
            blocked=self.period_control.blockSignals(True)
            self.period_control.setCurrentIndex(self.period_control.findData(self.period));self.period_control.blockSignals(blocked)
        items=self._model_items(series)
        # Keep the clicked controls and scroll-area alive. Only changed model
        # membership requires new rows; a filter updates their paint state.
        if [r.item['model'] for r in self.model_rows]!=[item['model'] for item in items]:
            while self.model_layout.count():
                w=self.model_layout.takeAt(0).widget()
                if w:w.hide();w.deleteLater()
            self._add_model_rows(series)
            # A refresh may add many models while the viewport already exists.
            # Resolve the new extent now, instead of waiting for a nested
            # LayoutRequest and showing clipped rows until another UI event.
            self.model_layout.invalidate();self.model_layout.activate();body=self.scroll.widget()
            body.layout().invalidate();body.layout().activate()
            self._sync_scroll_extent();body.updateGeometry()
        else:
            for i,(row,item) in enumerate(zip(self.model_rows,items)):
                row.item=item;row.total=series['total'];row.index=max(0,i-int(bool(items[0].get('no_usage'))));row.selected=self.selected_model==item['model']
                row.setChecked(row.selected)
                row.setAccessibleName(item['model']+f"  {item['total']:,} Tokens");row.update()
        self._update_model_rate()
        if 'models' in self._body_cache:self._body_cache['models']['model_state']=(self._data_revision,self.period,self.selected_model)
    def _update_model_rate(self):
        series=self._series()
        rates=(self.report.get('rates') or {}).get('days') or {}
        value=combined_rate(rate for day,rate in rates.items() if series['start']<=day<=series['through'])
        self.model_rate_label.unit='tok/s' if value else ''
        self.model_rate_label.caption='全模型速率' if self.selected_model else 'Token 速率'
        self.model_rate_label.update()
        number=f"{value['rate']:.1f}" if value else '—'
        self.model_rate_label.setText(number)
        self.model_rate_label.setAccessibleName(('全模型平均 Token 速率 ' if self.selected_model else '平均 Token 速率 ')+number+' '+self.model_rate_label.unit)
        self.model_rate_label.setAccessibleDescription('曲线和平均速率按所选日期内全部模型的回合输出 Token 除以已记录回合总耗时')
    def _cycle_text(self,text,size=12,strong=False):
        label=QLabel(text);label.setTextFormat(Qt.TextFormat.PlainText)
        label.setFont(font(size,strong));set_theme_style(label,FONT_CSS+f'font-size:{size}px;font-weight:{600 if strong else 500};'
            f'color:{CYCLE_INK if strong else CYCLE_MUTED};background:transparent;')
        return label
    def _cycle_card(self,title,name):
        card=QWidget();set_theme_style(card,f'background:{CYCLE_SURFACE};border-radius:8px;')
        layout=QVBoxLayout(card);layout.setContentsMargins(9,7,9,7);layout.setSpacing(2)
        layout.addWidget(self._cycle_text(title));value=self._cycle_text('—',18,True)
        value.setObjectName(name);layout.addWidget(value)
        return card,value
    def _update_cycle(self):
        self.cycle_view.set_snapshot(self.snapshot)
        if 'cycle' in self._body_cache:self._body_cache['cycle']['cycle_revision']=self._data_revision
    def _model_items(self,series):
        items=series['models']
        if self.selected_model and not any(item['model']==self.selected_model for item in items):
            return [dict(model=self.selected_model,total=0,known=False,no_usage=True),*items]
        return items
    def _add_model_rows(self,series):
        self.model_rows=[]
        items=self._model_items(series)
        for i,item in enumerate(items):
            color_index=max(0,i-int(bool(items[0].get('no_usage'))))
            row=ModelRow(item,series['total'],color_index,self.selected_model==item['model'],lambda checked=False,m=item['model']:self.select_model(m))
            self.model_rows.append(row);self.model_layout.addWidget(row);row.show()
        if not self.model_rows:self.model_layout.addWidget(self.label('该时间范围内暂无模型用量',11))
    def _note(self,r):
        if self.page=='cycle':return ''
        if not r:return ''
        if self.snapshot.get('unavailable') or self.snapshot.get('refresh_failed'):return '当前统计暂不可用，保留上次成功记录。'
        if self.snapshot.get('readable_files')==0:return '源日志暂不可读；显示本机历史统计，近期用量可能不完整。'
        if self.page=='overview':
            note='成本按 API 价格估算'
            return note+('  部分日志受限' if self.snapshot.get('partial') else '')+('  部分模型未识别' if r.get('metadata_incomplete') else '')
        note='输入含缓存，输出含推理'
        return note+(' 部分日志受限。' if self.snapshot.get('partial') else '')+(' 部分历史记录缺少模型信息。' if r.get('metadata_incomplete') else '')
    def _update_data_state(self):
        if not hasattr(self,'data_state'):return
        if self.page in ('cycle','projects'):self.data_state.setVisible(False);return
        unavailable=self.snapshot.get('unavailable');partial=self.snapshot.get('partial')
        self.data_state.setText('当前受限  以下为上次成功统计' if unavailable else '部分日志受限  统计可能不完整')
        self.data_state.setVisible(bool(unavailable or partial) and bool(self.report))
    def _update_analogy(self,r):
        data=book_analogy(r.get('all_total',0),self.book_index)
        set_theme_text(self.analogy,'<span style="font-size:11px;font-weight:500;color:#62576e">累计用量相当于约</span><br><span style="font-size:12px;font-weight:500;color:#514360">'+escape(data['quantity']+' 本《'+data['book']['title']+'》')+'</span>')
        self.analogy.setAccessibleName(data['sentence'])
        self.book_estimate.setText(data['estimate'])
        self.book_estimate.setAccessibleName(data['estimate']+'；Project Gutenberg '+data['book']['source']+'；o200k_base 参考计数，非账单精确值')
    def next_book(self):
        self.book_index=(self.book_index+1)%len(book_catalog()['books'])
        self._update_analogy(self.report)
        self.sync_geometry()
    def ensure_chrome(self,r,animate_period=False):
        if not hasattr(self,'header_title'):
            header=QWidget();header.setFixedHeight(28);row=QHBoxLayout(header);row.setContentsMargins(0,0,0,0);row.setSpacing(3)
            self.header_title=self.label('数据面板',14,True);self.day_label=self.secondary(self.label('',11));self.day_label.setFixedWidth(76);self.day_label.setMargin(3)
            row.addWidget(self.header_title);row.addWidget(self.day_label);row.addStretch();row.addWidget(self.refresh_button);self.refresh_button.show()
            close=action_button('close','关闭数据面板',hit_size=28);close.clicked.connect(self.dismiss);row.addWidget(close);self.layout.addWidget(header)
            nav=QWidget();self.nav_panel=nav;nav_layout=QVBoxLayout(nav);nav_layout.setContentsMargins(0,0,0,0);nav_layout.setSpacing(2)
            tabs=self.tabs=ReportTabs(self.page_fade.animation);tabs.setFixedHeight(27);row=QHBoxLayout(tabs);row.setContentsMargins(0,0,0,0);row.setSpacing(2);nav_layout.addWidget(tabs)
            self.page_buttons={}
            for page,text in [('overview','日报'),('models','模型'),('cycle','额度'),('projects','成本')]:
                b=tab(text,lambda checked=False,k=page:self.set_page(k),False);b.setObjectName('report_'+page);row.addWidget(b);self.page_buttons[page]=b
            row.addStretch()
            self.cost_more_button=CostMoreButton();self.cost_more_button.clicked.connect(lambda:self.project_view.more() if hasattr(self,'project_view') else None);row.addWidget(self.cost_more_button)
            self.quota_more_button=CostMoreButton();self.quota_more_button.setAccessibleName('更多额度操作')
            self.quota_more_button.clicked.connect(lambda:self.cycle_view.more(self.quota_more_button))
            row.addWidget(self.quota_more_button)
            self.scope_row=QWidget();scope=QHBoxLayout(self.scope_row);scope.setContentsMargins(0,0,0,0);scope.setSpacing(4)
            self.scope_left=QStackedWidget();self.scope_left.setMinimumWidth(0)
            model_summary=QWidget();summary=QVBoxLayout(model_summary);summary.setContentsMargins(0,0,0,0);summary.setSpacing(0)
            self.scope_model_total=ScopeReadout('Token');self.model_rate_label=ScopeReadout('Token 速率')
            self.scope_model_total.setFixedHeight(27)
            self.model_rate_label.setObjectName('report_model_rate')
            summary.addWidget(self.scope_model_total);summary.addWidget(self.model_rate_label);summary.addStretch()
            self.scope_project_search=ProjectSearchBar()
            self.scope_left.addWidget(model_summary);self.scope_left.addWidget(self.scope_project_search);scope.addWidget(self.scope_left,1);nav_layout.addWidget(self.scope_row)
            control=SlidingSegments([('全部','all'),('月','30d'),('周','7d'),('日','yesterday')],compact=True)
            control.setObjectName('report_periods');control.setFixedWidth(94);self.period_control=control;self.range_buttons=control.buttons
            for period,b in control.buttons.items():
                b.setObjectName('report_range_'+period);b.setAccessibleName({'all':'全部历史','30d':'按月','7d':'按周','yesterday':'按日'}[period])
            control.currentIndexChanged.connect(lambda index:self.set_period(control.currentData()))
            filters=QWidget();filter_layout=QVBoxLayout(filters);filter_layout.setContentsMargins(0,0,0,0);filter_layout.setSpacing(0)
            filter_layout.addWidget(control,0,Qt.AlignmentFlag.AlignRight)
            self.model_date_entry=DateButton();self.model_date_entry.setObjectName('report_model_date');self.model_date_entry.clicked.connect(lambda:self.open_calendar('models'))
            filter_layout.addWidget(self.model_date_entry,0,Qt.AlignmentFlag.AlignRight);filter_layout.addStretch()
            scope.addWidget(filters);self.layout.addWidget(nav)
        self.day_label.setText('本机记录' if self.page=='overview' and r else '')
        for page,b in self.page_buttons.items():b.setChecked(page==self.page)
        show_period=self.page in ('models','projects')
        self.cost_more_button.setVisible(self.page=='projects')
        self.quota_more_button.setVisible(self.page=='cycle')
        height=51 if self.page=='models' else 27
        self.scope_row.setFixedHeight(height);self.scope_left.setFixedHeight(height)
        self.scope_row.setVisible(show_period);self.nav_panel.setFixedHeight(29+height if show_period else 27)
        is_cost=self.page=='projects'
        self.period_control.setVisible(show_period)
        self.period_control.setFixedWidth(122 if is_cost else 94)
        self.scope_left.setCurrentIndex(1 if is_cost else 0)
        model_bounds=self._calendar_bounds('models') if self.page=='models' else None
        self.model_date_entry.setVisible(model_bounds is not None)
        if model_bounds:
            self._sync_model_date(model_bounds)
        for period,b in self.range_buttons.items():b.setVisible(show_period and (period!='yesterday' or is_cost))
        index=self.period_control.findData(self.period)
        if self.period_control.currentIndex()!=index:
            blocked=self.period_control.blockSignals(True)
            self.period_control.setCurrentIndex(index,animate_period)
            self.period_control.blockSignals(blocked)
    def _sync_model_date(self,bounds):
        cutoff=self._cutoff('models')
        button=self.model_date_entry
        full=period_text(self.period,bounds,full=True,reference=cutoff)
        # Keep the rate, including its unit, visible next to a cross-year week.
        room=self.surface.width()-24-17-QFontMetrics(font(11)).horizontalAdvance('全模型速率  999.9 tok/s')
        text=full if button.fontMetrics().horizontalAdvance(full)<=room else period_text(self.period,bounds,reference=cutoff)
        if button.text()!=text:
            button.setText(text);button.setFixedWidth(button.sizeHint().width());button.update()
        button.setAccessibleName(full+'，打开模型日历')
    def _empty_message(self):
        if self.snapshot.get('unavailable') or self.snapshot.get('refresh_failed'):return '统计暂不可用，请稍后刷新'
        if self.snapshot.get('readable_files')==0 and not self.snapshot.get('scan_pending'):return '暂无可读记录'
        return '正在整理本机 Token 记录…'
    def rebuild(self):
        if self._animating or self.follow.active:
            self._pending_rebuild=True;return
        self._building=True
        self._pending_rebuild=False
        width=self.panel_width();self.surface.setFixedWidth(width)
        r=self.snapshot.get('report') or {};self.report=r
        self.ensure_chrome(r)
        cached=self._body_cache.get(self.page)
        if cached and cached['ready']==bool(r) and self.layout.indexOf(cached['refs']['scroll'])==2:
            self._update_cached_body(r,cached);self._building=False;self._measure_overview();return
        for item in self._body_cache.values():
            if item['refs']['scroll'] is getattr(self,'scroll',None):
                item['refs'].update({name:getattr(self,name) for name in item['refs']})
        while self.layout.count()>2:
            w=self.layout.takeAt(2).widget()
            if w:
                w.hide()
                if not any(item['refs']['scroll'] is w for item in self._body_cache.values()):w.deleteLater()
        if cached and cached['ready']==bool(r):
            for name,value in cached['refs'].items():setattr(self,name,value)
            self.layout.addWidget(self.scroll,1);self.scroll.show()
            self._update_cached_body(r,cached);self._building=False;self._measure_overview();return
        if cached:
            cached['refs']['scroll'].deleteLater();del self._body_cache[self.page]
        self.readout=None
        self.scroll=QScrollArea();self.scroll.setMinimumSize(0,0);self.scroll.setWidgetResizable(True);self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Keep the existing fixed report canvas and wheel scrolling. The
        # narrow scrollbar is hidden on every page, not replaced by auto-height.
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll._smooth_scroll=SmoothCostScroll(self.scroll)
        body=QWidget();set_theme_style(body,'background:transparent;');content=QVBoxLayout(body);content.setContentsMargins(0,0,2,0);content.setSpacing(4)
        self.data_state=self.label('',11,True);self.data_state.setWordWrap(True);set_theme_style(self.data_state,theme_style_source(self.data_state)+'color:#89566c;');content.addWidget(self.data_state);self._update_data_state()
        if self.page=='projects':
            self.project_view=ProjectCosts(search_bar=self.scope_project_search);self._update_projects()
            self.project_view.calendarRequested.connect(lambda:self.open_calendar('projects'))
            self.project_view.more_anchor=self.cost_more_button
            self.project_view.changed.connect(self._refresh_page_frame);content.addWidget(self.project_view,1)
            self.plot=None;self.body_height=270
        elif not r and self.page!='cycle':
            self.empty_message=self.label(self._empty_message())
            content.addWidget(self.empty_message);self.plot=None
            self.body_height=100
        elif self.page=='cycle':
            self.cycle_view=QuotaCompareView();content.addWidget(self.cycle_view)
            self.cycle_view.choice.calendar_enabled=True
            self.cycle_view.choice.calendarRequested.connect(lambda:self.open_calendar('quota'))
            self.plot=self.cycle_view.plot;self._update_cycle();self.body_height=290
        elif self.page=='overview':
            self.stats=OverviewStats(r);self.stats.set_columns(width-22);content.addWidget(self.stats)
            chart,chart_layout=self.card('report_hourly_card')
            title=QHBoxLayout();title.setContentsMargins(0,0,0,0)
            self.hour_total=self.label(compact_tokens(r.get('yesterday_total',0)),14,True);self.hour_total.hide()
            self.daily_cost=DailyCostButton();self.daily_cost.set_data(r,self.snapshot.get('projects'));self.daily_cost.clicked.connect(self.open_yesterday_cost)
            chart_layout.addWidget(self.daily_cost)
            self.plot=ReportPlot(r);chart_layout.addWidget(self.plot)
            self.readout=self.secondary(self.label(self._daily_readout(r),9))
            self.readout.setObjectName('report_hourly_readout');chart_layout.addWidget(self.readout)
            # Hourly detail is shown in the chart's hover window.
            content.addWidget(chart)
            hint_row=QHBoxLayout();hint_row.setSpacing(4)
            chart_layout.removeWidget(self.readout);hint_row.addWidget(self.readout,1)
            info=tab('估算说明',self.show_cost_explanation,checkable=False);info.setObjectName('report_daily_explanation');info.setFixedHeight(20);hint_row.addWidget(info);chart_layout.addLayout(hint_row)
            self.body_height=self.stats.height()+94+18+17+20
        else:
            series=self._series()
            shown=next((m['total'] for m in series['models'] if m['model']==self.selected_model),0) if self.selected_model else series['total']
            self.model_total=self.scope_model_total;self.model_total.setText(compact_tokens(shown))
            self.plot=ReportPlot(dict(r,_projects=self.snapshot.get('projects')),'bars',self.period,self.selected_model,series=series);content.addWidget(self.plot)
            self.model_usage=ModelUsageSummary();self.model_usage.set_usage(series,self.selected_model,shown);content.addWidget(self.model_usage)
            self._update_model_rate()
            model_group=QWidget();self.model_layout=QVBoxLayout(model_group);self.model_layout.setContentsMargins(0,0,0,0);self.model_layout.setSpacing(4)
            self._add_model_rows(series);content.addWidget(model_group)
            self.body_height=174+min(4,max(1,len(series['models'])))*43
        self.body_height+=30
        if self.readout:
            self.readout.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
            self.readout.setFixedHeight(max(16,QFontMetrics(self.readout.font()).height()+2))
        if self.page=='overview' and r:
            comparison,comparison_layout=self.card('report_comparison_card');comparison_layout.setSpacing(2)
            line=QHBoxLayout();line.setContentsMargins(0,0,0,0);line.setSpacing(2)
            analogy=self.label('',9);analogy.setTextFormat(Qt.TextFormat.RichText);analogy.setWordWrap(True)
            analogy.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
            self.analogy=analogy;line.addWidget(analogy,1)
            change=action_button('book','换一本书',hit_size=28);change.setObjectName('report_next_book');change.clicked.connect(self.next_book);line.addWidget(change)
            comparison_layout.addLayout(line)
            self.book_estimate=self.secondary(self.label('',8));self.book_estimate.setWordWrap(True);comparison_layout.addWidget(self.book_estimate)
            self._update_analogy(r)
            content.addWidget(comparison)
            self.body_height+=43
        foot=self._cycle_text(self._note(r),strong=False) if self.page=='cycle' else self.secondary(self.label(self._note(r),8))
        foot.setWordWrap(True);self.note_label=foot
        foot.setVisible(self.page not in ('cycle','projects'))
        content.addWidget(foot)
        if self.page!='projects':content.addStretch()
        # Attach once the complete body exists. Showing the scroll area earlier
        # leaves later cards pending ShowToParent, so their height is omitted.
        self.scroll.setWidget(body);self.layout.addWidget(self.scroll,1);self.scroll.show()
        # Measure the whole overview, including wrapped book/source notes.
        # Models reuse this canvas and scroll only when their rows overflow it.
        self._building=False
        self._measure_overview()
        common=('scroll','plot','readout','data_state','note_label','body_height')
        extra={'overview':('stats','hour_total','daily_cost','analogy','book_estimate'),'models':('model_total','model_usage','model_rows','model_layout'),'cycle':('cycle_view',),'projects':('project_view',)}
        names=common+extra[self.page] if r or self.page in ('cycle','projects') else common+('empty_message',)
        self._body_cache[self.page]=dict(ready=bool(r),refs={name:getattr(self,name) for name in names})
        if self.page=='models':self._body_cache[self.page]['model_state']=(self._data_revision,self.period,self.selected_model)
        if self.page=='cycle':self._body_cache[self.page]['cycle_revision']=self._data_revision
    def _update_cached_body(self,r,cached):
        if r:
            if self.page=='overview':
                self.stats.report=r;self.stats.update();self.hour_total.setText(compact_tokens(r.get('yesterday_total',0)));self.daily_cost.set_data(r,self.snapshot.get('projects'))
                if self.plot.report!=r:self.plot.set_data(r)
                self.readout.setText(self._daily_readout(r))
                self._update_analogy(r)
            elif self.page=='models' and cached.get('model_state')!=(self._data_revision,self.period,self.selected_model):
                self._update_models();cached['model_state']=(self._data_revision,self.period,self.selected_model)
        if self.page=='cycle' and cached.get('cycle_revision')!=self._data_revision:
            self._update_cycle();cached['cycle_revision']=self._data_revision
        if self.page=='projects':self._update_projects()
        if not r and self.page in ('overview','models'):self.empty_message.setText(self._empty_message())
        self._refresh_calendar()
        self._update_data_state();self.note_label.setText(self._note(r))
    def _measure_overview(self):
        if self.page=='overview':self._overview_height=473
        self.natural_height=self.bubble.card_pixels(self._overview_height)
        if isinstance(self.plot,ReportPlot):self.plot.setFixedHeight(self.bubble.card_pixels(94))
        if self.calendar:self.calendar.set_surface_scale(self.bubble.card_pixels)
    def reserved_height(self,host_size=None):
        area=(self.bubble.screen() or QApplication.primaryScreen()).availableGeometry()
        height=self.bubble.height() if host_size is None else host_size.height()
        return min(self.bubble.card_pixels(self._overview_height)+self.PAD,max(0,area.height()-height-self.GAP)) if self.requested else 0
    def panel_width(self,host=None):
        host=self.bubble.geometry() if host is None else host
        area=(self.bubble.screen() or QApplication.primaryScreen()).availableGeometry()
        return min(max(self.bubble.card_pixels(self.MIN_WIDTH),round(host.width())),max(1,area.width()))
    def geometry_for_host(self,host):
        """Small hosts anchor a readable panel; they do not dictate its width."""
        area=(self.bubble.screen() or QApplication.primaryScreen()).availableGeometry()
        width=self.panel_width(host)
        x=round(host.x()+(host.width()-width)/2)
        # Clamp the visible card, not its transparent shadow canvas. The
        # host may touch either screen edge; reserving PAD here shifts only
        # the report and makes equal-width cards visibly misalign.
        x=max(area.left(),min(x,area.right()-width+1))
        height=max(1,min(self.bubble.card_pixels(self._overview_height),round(host.y())-area.top()-self.GAP-self.PAD))
        return QRect(x,round(host.y())-self.GAP-height,width,height)
    def toggle(self):self.dismiss() if self.requested else self.open()
    def _host_motion_finished(self):
        transition=self.bubble.size_transition
        if transition.running or transition.preparing:return
        if not self.bubble.isVisible():
            self._host_open_page=None;self._host_prepared_page=None;self._host_return=False;self.requested=False;return
        if self._host_return:
            self._host_return=False;self._restore_host();return
        page=self._host_open_page
        if page is not None:
            prepared=page==self._host_prepared_page
            self._host_open_page=None;self._host_prepared_page=None
            if self.requested:self.open(page,_prepared=prepared)
    @measured('report_open_dispatch')
    def open(self,page='overview',_prepared=False):
        from panel_transition import present_barrier
        if getattr(self,'_open_present_waiting',False):
            if page==self.page:return
            self._cancel_open_present()
        if not _prepared and not self.requested and not self.isVisible() and not self._animating and self._host_open_page is None:
            self._reset_model_visit()
        self._host_closing=False
        if self._host_open_page is not None or (not self.isVisible() and self.bubble.size_transition.running):
            self._host_open_page=page;self.requested=True;self._host_return=False;return
        reversing=self._animating
        self.animation.stop()
        page=page if page in ('overview','models','cycle','projects') else 'overview'
        if self.page!=page:
            # Prepare the requested body while the surface is still hidden by
            # the old reveal. Never reopen a stale cached page for one frame.
            self.page_fade.clear();self.page=page;self._animating=False;reversing=False
        self.requested=True
        native_open=not self.isVisible() and QApplication.platformName()=='windows'
        opacity=self.windowOpacity()
        try:
            # Keep preparation hidden. A cold HWND has no Qt Expose yet, so
            # repaint alone cannot establish the transparent opening frame.
            if not reversing:
                if not _prepared:
                    count=len(book_catalog()['books'])
                    self.book_index=(self.book_index+1+random.randrange(count-1))%count if self._book_opened else random.randrange(count)
                    self._book_opened=True
                from surface_policy import card_layer,update_qt_layer
                if not self.isVisible():update_qt_layer(self,card_layer(self.bubble))
                # The fixed overview height is established at construction;
                # a direct quota/cost entry does not need a second body build.
                if not _prepared:
                    self.rebuild()
                    if self.page=='projects':self.project_view.reset_navigation()
                owner=self.bubble.owner_pet()
                if owner and getattr(owner,'enhanced_ready',False):
                    owner.stop_walk()
                    from settings_controls import motion_enabled
                    transition=self.bubble.size_transition
                    target=self.bubble.content_geometry()
                    # Reserve room once, then let the existing host transaction
                    # move its cached surface. Do not expose the report early.
                    if (not self.isVisible() and motion_enabled() and self.bubble.isVisible()
                        and not transition.running and not transition.preparing and target!=self.bubble.geometry()):
                        self._host_open_page=page;self._host_prepared_page=page;self._host_return=False
                        transition.begin();transition.commit();return
                    owner.position_bubble()
                self.sync_geometry();self._prepare_frame()
            if native_open:
                from native_landing import publish
                self._open_native_seeded=False;self._open_native_error=''
                try:self._open_native_seeded=publish(self,None)
                except OSError as error:self._open_native_error=str(error)
                # A reused Qt backing store can overwrite the seeded HWND
                # during Expose. Keep that first flush masked until an actual
                # exposed repaint, rather than restoring alpha before Expose.
                self._open_present_opacity=opacity;self._open_present_waiting=True
                self.setWindowOpacity(0.)
                self.winId()
                self.windowHandle().installEventFilter(self)
            self.show();self.raise_();self._input_passthrough(True)
            if not self.follow.active:self.follow.park(self.follow.shield)
            if native_open:
                QTimer.singleShot(0,self,self._open_present_ready)
                return
        except Exception:
            self._cancel_open_present()
            raise
        finally:
            if native_open and not getattr(self,'_open_present_waiting',False) and self.windowOpacity()!=opacity:self.setWindowOpacity(opacity)
        self._start_animation(1.)
    def _open_present_ready(self):
        if not getattr(self,'_open_present_waiting',False):return
        if not self.isVisible() or not self.requested:return
        handle=self.windowHandle()
        if handle is None or not handle.isExposed():return
        self._open_present_waiting=False
        from panel_transition import present_barrier
        self.repaint();present_barrier()
        self.setWindowOpacity(self._open_present_opacity)
        self._start_animation(1.)
    def _cancel_open_present(self):
        if not getattr(self,'_open_present_waiting',False):return False
        self._open_present_waiting=False;opacity=self._open_present_opacity
        self.hide();self.setWindowOpacity(opacity)
        return True
    def _reset_model_visit(self):
        """Fresh panel entry resets UI state, independently of cached data."""
        self.selected_model=None;self.period='all'
        self.calendar_picks['models'].clear();self.calendar_picks['projects'].clear()
        if 'cycle' in self._body_cache:
            view=self._body_cache['cycle']['refs']['cycle_view']
            view.close_accounts()
            view.follow_account()
        cached=self._body_cache.get('models')
        if not cached:return
        area=cached['refs']['scroll'];smooth=getattr(area,'_smooth_scroll',None)
        if smooth:smooth.animation.stop();smooth.target=0
        area.verticalScrollBar().setValue(0);area.horizontalScrollBar().setValue(0)
        plot=cached['refs'].get('plot')
        if plot:plot.dismiss_inspection()
    def dismiss(self):
        if self._host_open_page is not None:
            self._host_open_page=None;self._host_prepared_page=None;self.requested=False;self._host_return=True;return
        if not self.requested and not self.isVisible():return
        if self._cancel_open_present():
            self.requested=False;self._restore_host();return
        if self.follow.active:
            if self.follow.committed:self._dismiss_after_host=True;return
            self.follow.cancel()
        self.close_calendar(False)
        self.animation.stop();self.requested=False;self._host_closing=True
        if not self._animating:
            self.sync_geometry();self._prepare_frame()
        self._input_passthrough(True);self._start_animation(0.)
    def _input_passthrough(self,value):
        # Do not recreate the layered window with QWidget.setWindowFlags.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,value)
        if self.windowHandle():self.windowHandle().setFlag(Qt.WindowType.WindowTransparentForInput,value)
    def nativeEvent(self,event_type,message):
        from native_window_style import preserve_layered_style
        if preserve_layered_style(self,event_type,message):return True,0
        return super().nativeEvent(event_type,message)
    @measured('report_prepare_frame')
    def _prepare_frame(self):
        self.refresh_button.freeze_motion('surface')
        if self.plot and not self.requested:self.plot.freeze_reveal()
        # Nested cards/scroll content must settle before raster capture, rather
        # than processing their first LayoutRequest after the reveal finishes.
        from panel_transition import settle_visible
        settle_visible(self.surface)
        # Wrapped labels now have their final metrics; settle the complete
        # target before freezing it, never grow a pixel at native handoff.
        self.sync_geometry()
        if self.plot and self.requested:self.plot.begin_reveal()
        ratio=self.devicePixelRatioF();size=self.surface.size()
        frame=QPixmap(round(size.width()*ratio),round(size.height()*ratio));frame.setDevicePixelRatio(ratio)
        frame.fill(QColor(theme_color('#fcfafc')))
        self.surface.render(frame,QPoint(),QRegion(),QWidget.RenderFlag.DrawChildren)
        self._frame=frame;self._animating=True;self.page_fade.clear()
        button=self.bubble.findChild(QToolButton,'bubble_report')
        x=button.mapToGlobal(button.rect().center()).x() if button and button.isVisible() else self.bubble.geometry().center().x()
        self._merge_anchor=QPointF(x-self.x(),self.bubble.y()+1-self.y())
        # Native children/scroll areas are absent from the animated presentation.
        # The complete opaque image is ready before changing their visibility.
        self.surface.hide();self.repaint()
    def _start_animation(self,target):
        start=self.fraction
        # Changing duration/range can emit valueChanged using the old current
        # time. Configure atomically so a quick reversal never jumps to 1/0.
        blocked=self.animation.blockSignals(True)
        self._motion_start=start;self._motion_target=target
        # The opening spring settles at .82, before the chart handoff.
        self.animation.setDuration(max(1,round((DISMISS_MS if target==0. else EXPAND_MS*.82)*min(1.,abs(target-start)))))
        self.animation.setStartValue(0.);self.animation.setEndValue(1.);self.animation.setCurrentTime(0)
        self.animation.blockSignals(blocked);self.fraction=start;play_animation(self.animation)
    def content_geometry(self):
        return QRect(self.x()+self.PAD,self.y()+self.PAD,self.surface.width(),self.surface.height())
    def visual_rect(self):
        bounds=QRectF(self.PAD,self.PAD,self.surface.width(),self.surface.height())
        if self._frame is None:return bounds
        # A true zero-size endpoint joins the main surface instead of leaving
        # a floating 132x32 seed in the six-pixel gap.
        f=max(0.,self.fraction);a=self._merge_anchor
        width=bounds.width()*(math.sqrt(f) if f<=1. else 1.+(f-1.)*.35)
        height=bounds.height()*f
        center=a.x()+(bounds.center().x()-a.x())*f
        bottom=a.y()+(bounds.bottom()-a.y())*f
        return QRectF(center-width/2,bottom-height,width,height)
    def visible_height(self):return 0 if self.fraction<=0. else round(self.visual_rect().height())
    def _advance(self,value):
        progress=dismiss_progress(value) if self._motion_target==0. else island_response(value*.82)
        self.fraction=self._motion_start+(self._motion_target-self._motion_start)*progress
        # One fixed-size native window, one raster draw. No move/resize/layout
        # operations on animation frames, in either direction.
        self.repaint()
    def _finished(self):
        from panel_transition import present_barrier
        guarded=self.requested and self._animating and QApplication.platformName()=='windows'
        if guarded and not self._pending_rebuild:
            # Keep the raster and live children in one HWND when the canvas
            # is already at its final bounds. Only a layout change needs cover.
            target=self.geometry_for_host(self.bubble.geometry())
            guarded=self.geometry()!=target.adjusted(-self.PAD,-self.PAD,self.PAD,self.PAD)
        opacity=self.windowOpacity()
        if guarded:
            self.follow.shield.present(self.grab(),self.geometry());present_barrier()
            self.setWindowOpacity(0.)
        self._animating=False
        if not self.requested:
            self.fraction=0.;self._frame=None;self.surface.hide()
            self.repaint();self.hide();self._restore_host();return
        enabled=self.updatesEnabled();self.setUpdatesEnabled(False)
        try:
            if self._pending_rebuild:
                self._pending_rebuild=False;self.rebuild()
                if self.plot:self.plot.begin_reveal()
            self.fraction=1.;self.sync_geometry();self.surface.move(self.PAD,self.PAD);self.surface.show()
        finally:self.setUpdatesEnabled(enabled)
        # Keep the prepared raster underneath until the live, possibly long-idle
        # child hierarchy has painted at its final native size. The old order
        # dropped _frame before this first real paint, exposing stale/blank
        # scroll-area backing pixels for one compositor frame on Windows.
        self.surface.repaint()
        if self.scroll and self.scroll.isVisible():self.scroll.repaint()
        self.refresh_button.resume_motion('surface')
        self._frame=None;self._input_passthrough(False)
        self.repaint()
        if guarded:
            present_barrier();self.setWindowOpacity(opacity);self.repaint();present_barrier();self.follow.park(self.follow.shield)
        if self.plot:self.plot.start_reveal()
        # The landing surface is only used by later host transitions. Keep
        # its cold native show out of the report's first visible frame.
        QTimer.singleShot(0,self,self._park_open_landing)
    def _park_open_landing(self):
        if self.requested and self.isVisible() and not self._animating and not self.follow.active:
            self.follow.park(self.follow.landing)
    def _restore_host(self):
        self._host_closing=False;b=self.bubble
        owner=b.owner_pet()
        if self.requested or not b.isVisible() or not owner or not getattr(owner,'enhanced_ready',False):return
        if getattr(getattr(owner,'drag_panel',None),'active',False):return
        transition=b.size_transition
        if transition.running or transition.preparing:self._host_return=True;return
        if b.content_geometry()!=b.geometry():
            transition.begin();transition.commit(preserve_reveals=True)
    def _sync_scroll_extent(self):
        area=getattr(self,'scroll',None);body=area.widget() if area else None
        if body is None or body.layout() is None:return
        content=body.layout();width=max(1,area.viewport().width())
        content.invalidate();content.activate()
        height=content.totalHeightForWidth(width) if self.page!='projects' else content.minimumSize().height()
        if height<0:height=content.sizeHint().height()
        body.setMinimumHeight(max(0,height));body.updateGeometry()
    def sync_geometry(self):
        if self._building or self._syncing or self.follow.active:return
        b=self.bubble
        # A host's union canvas is a presentation surface, not its visible
        # card. A closing report must never chase that temporary native rect.
        if b.size_transition.running or b.size_transition.preparing:return
        if not b.isVisible():self.hide();return
        if self._animating or self.follow.active:
            # Follow an anchor move without invalidating the backing store.
            # Width/height changes wait until the frozen frame is released.
            if self.requested:
                rect=self.geometry_for_host(b.geometry())
                self.move(rect.x()-self.PAD,b.y()-self.GAP-self.surface.height()-self.PAD)
            return
        self._syncing=True
        try:
            width=self.panel_width()
            if self.surface.width()!=width:
                self.surface.setFixedWidth(width)
                if self.page=='overview' and getattr(self,'stats',None):self.stats.set_columns(width-22)
            self._measure_overview()
            rect=self.geometry_for_host(b.geometry());target=rect.height()
            if self.surface.size()!=QSize(width,target):self.surface.setFixedSize(width,target)
            self.surface.move(self.PAD,self.PAD);self.layout.activate()
            self._sync_scroll_extent()
            self.setGeometry(rect.adjusted(-self.PAD,-self.PAD,self.PAD,self.PAD))
            if self.isVisible():self.repaint()
        finally:self._syncing=False
    def eventFilter(self,obj,event):
        if getattr(self,'_open_present_waiting',False) and obj is self.windowHandle() and event.type()==QEvent.Type.Expose:
            QTimer.singleShot(0,self,self._open_present_ready)
        if obj is self.surface and event.type()==QEvent.Type.Resize:
            if self.calendar:self.calendar.setGeometry(self.surface.rect())
            if self.page=='models' and self.period in CALENDAR_PERIODS and hasattr(self,'model_date_entry'):
                self._sync_model_date(self._calendar_bounds('models'))
        if obj is self.bubble:
            if event.type() in (QEvent.Type.Move,QEvent.Type.Resize):
                if not self.follow.active and (self.requested or self.isVisible()):self.sync_geometry()
            elif event.type()==QEvent.Type.Hide:
                self._host_open_page=None;self._host_prepared_page=None;self._host_return=False;self.requested=False;self.hide()
        return False
    def hideEvent(self,event):
        if getattr(self,'_open_present_waiting',False):
            self._open_present_waiting=False;self.setWindowOpacity(self._open_present_opacity)
        self.close_calendar(False);self.page_fade.clear()
        if self.page=='projects':self._watch_project_range(None)
        self.follow.cancel()
        self.animation.stop();self.requested=False;self.fraction=0.;self._animating=False;self._frame=None
        self._host_closing=False
        self._input_passthrough(False);self.surface.hide()
        self.refresh_button.resume_motion('surface')
        super().hideEvent(event)
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Explicitly clear the previous reveal region in the same backing store.
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(),Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if self.follow.active:return  # Only the independent fixed canvas presents linked motion.
        if not self.requested and not self._animating and self.surface.isHidden():return
        content=stage(self.fraction,.02,.28) if self._animating and not self.requested else None
        paint_card(p,self.visual_rect(),self._frame,self.fraction if self._frame is not None else 1.,content_progress=content)
