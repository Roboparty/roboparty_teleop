"""Read-only capture status in the existing teleop viewer."""

from html import escape
import math


def _duration(value):
    seconds = float(value)
    seconds = max(0, int(seconds)) if math.isfinite(seconds) else 0
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02}' if hours else f'{minutes:02}:{seconds:02}'


class RecordingPanel:
    def __init__(self, server, controller):
        self.controller = controller
        self._ever_connected = False
        with server.gui.add_folder('录制 / Recording'):
            self.status = server.gui.add_html('')
            self.warning = server.gui.add_html('', visible=False)
            with server.gui.add_folder('详情', expand_by_default=False):
                self.details = server.gui.add_html('')
        self.refresh()

    def refresh(self):
        s = self.controller.snapshot()
        self._ever_connected |= s['connected']
        state = s['state']
        color, icon, title = '#94a3b8', '●', '空闲'
        show_time = False
        if not s['connected']:
            color, icon = '#d97706', '!'
            title = '连接中断' if self._ever_connected else '等待连接'
        elif s['pending'] == 'stop' or state == 'saving':
            color, title = '#d97706', '正在停止并保存' if s['pending'] == 'stop' else '保存中'
            show_time = True
        elif state == 'starting':
            color, title = '#d97706', '启动中'
        elif state == 'recording':
            color, title = '#ef4444', '录制中'
            show_time = True
        elif state == 'error':
            color, icon, title = '#ef4444', '!', '录制异常'
        elif state == 'idle' and s['result'] == 'saved':
            color, icon, title = '#22c55e', '✓', '已保存'
            show_time = True
        elif state == 'idle' and s['result'] == 'incomplete':
            color, icon, title = '#d97706', '!', '录制未完整保存'
            show_time = True
        elif state != 'idle':
            color, icon, title = '#d97706', '!', '状态未知'

        duration = ''
        if show_time:
            caption = '本段时长' if state == 'idle' else '录制时长'
            duration = (
                '<div style="margin-top:10px;font-size:22px;font-weight:600;'
                'font-variant-numeric:tabular-nums;line-height:1.2">'
                f'{_duration(s["elapsed"])}</div>'
                f'<div style="font-size:11px;opacity:.6;margin-top:4px">{caption}</div>'
            )
        content = (
            f'<div style="padding:12px;border-radius:10px;border:1px solid {color}44;'
            f'background:{color}0d">'
            f'<div style="color:{color};font-size:17px;font-weight:700;line-height:1.4">'
            f'<span style="margin-right:9px">{icon}</span>{title}</div>{duration}'
            '<div style="margin-top:12px;font-size:12px;opacity:.8">B 开始录制，Y 停止并保存</div></div>'
        )
        if self.status.content != content:
            self.status.content = content

        warnings = []
        if s['error']:
            warnings.append(escape(s['error']))
        if s['missing']:
            warnings.append('缺失话题：' + escape(', '.join(s['missing'])))
        warning = (
            '<div style="padding:10px 12px;border-left:3px solid #d97706;'
            'font-size:12px;overflow-wrap:anywhere;white-space:pre-wrap">'
            + '<br>'.join(warnings) + '</div>'
        ) if warnings else ''
        if self.warning.content != warning:
            self.warning.content = warning
        self.warning.visible = bool(warnings)

        details = ''.join(
            '<div style="margin:8px 0;font-size:12px">'
            f'<div style="opacity:.6;margin-bottom:3px">{label}</div>'
            '<div style="overflow-wrap:anywhere;white-space:pre-wrap">'
            f'{escape(str(s[key] or "—"))}</div></div>'
            for key, label in (('task', '任务'), ('session_id', 'Session'), ('path', '保存路径'))
        )
        if self.details.content != details:
            self.details.content = details
