"""Inline connection cards; no native tooltip windows or account content."""
from theme_runtime import set_theme_style,theme_style_source
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget,QGridLayout,QVBoxLayout,QHBoxLayout,QLabel
from connection_health import CAPABILITIES,LABELS,REASONS,IPC_LABELS,success_time
from ui_theme import SURFACE,BORDER,HEALTH_COLORS,MUTED

class CapabilityPanel(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent);grid=QGridLayout(self);grid.setContentsMargins(0,0,0,0);grid.setSpacing(6);self.labels={}
        for i,(key,title) in enumerate(CAPABILITIES.items()):
            card=QWidget();card.setObjectName('health_'+key);card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            set_theme_style(card,f'QWidget#health_{key}{{background:{SURFACE};border:1px solid {BORDER};border-radius:7px;}}')
            layout=QVBoxLayout(card);layout.setContentsMargins(8,6,8,6);layout.setSpacing(3)
            row=QHBoxLayout();name=QLabel(title);set_theme_style(name,'font-size:12px;font-weight:500;');row.addWidget(name)
            state=QLabel();state.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter);row.addWidget(state);layout.addLayout(row)
            stamp=QLabel();set_theme_style(stamp,f'font-size:11px;color:{MUTED};');layout.addWidget(stamp)
            detail=QLabel();detail.setWordWrap(True);set_theme_style(detail,'font-size:11px;');layout.addWidget(detail)
            self.labels[key]=(state,stamp,detail);grid.addWidget(card,i//2,i%2)
        self.set_snapshot({})
    def set_snapshot(self,snapshot):
        for key,(state,stamp,detail) in self.labels.items():
            value=snapshot.get('capabilities',{}).get(key,{});status=value.get('state','unknown')
            state.setText(LABELS.get(status,'待检测'));set_theme_style(state,f'font-size:11px;font-weight:500;color:{HEALTH_COLORS.get(status,MUTED)};')
            last=value.get('last_success')
            stamp.setText('最近成功 '+success_time(last) if last else '尚无成功记录')
            detail.setText(REASONS.get(value.get('code','starting'),REASONS['unavailable']))
            if key=='tokens' and value.get('code')=='token_scanning':
                state.setText('扫描中')
                if value.get('total'):
                    detail.setText(f"已读取 {value['scanned']} / {value['total']} 份日志")
            if key=='compaction' and value.get('ipc_code') in IPC_LABELS and value.get('code')!='stale':
                stamp.setText('最近检查 '+success_time(value.get('checked')))
                ipc='IPC '+IPC_LABELS[value['ipc_code']]
                if value.get('ipc_at'):ipc+='\n最近快照 '+success_time(value['ipc_at'])
                lines=[ipc]
                for name,field in [('PreCompact','pre_at'),('PostCompact','post_at')]:
                    lines.append(name+' '+(success_time(value[field]) if value.get(field) else '暂无记录'))
                if value.get('compacting'):lines.append('正在压缩上下文')
                elif value['ipc_code']=='ipc_ready':lines.append('未见进行中的压缩')
                else:lines.append('等待新的压缩信号')
                detail.setText('\n'.join(lines))
