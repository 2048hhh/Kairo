"""Generic onboarding sample schedule for Kairo (fresh first-run demo data).

All user edits are stored locally in `schedule_data.json` (gitignored).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any


def _iso(delta_days: int) -> str:
    return (date.today() + timedelta(days=delta_days)).isoformat()


def build_default_schedule() -> dict[str, Any]:
    return {
        "meta": {
            "app_name": "Kairo",
            "version": 2,
            "pin_expanded": False,
            "glass_color": "#141826",
            "glass_opacity": 35,
            "frost_blur": False,
            "language": "zh-CN",
            "close_action": "ask",
            "always_on_top": True,
            "long_term_open": True,
            "panel_width": 456,
            "panel_height": 624,
        },
        "long_term": [
            {
                "id": "lt-demo-1",
                "title": "把你的跨天大目标或固定周计划钉在这里",
                "note": "支持起止时间段、按每周几重复、月历自由多选日期，以及按天独立打卡",
                "start_date": _iso(0),
                "end_date": _iso(30),
                "deadline": _iso(30),
                "schedule_type": "weekdays",
                "weekdays": [1, 3, 5],
                "dates": [],
                "completed_dates": [],
                "done": False,
                "links": [
                    {
                        "type": "url",
                        "label": "Kairo GitHub",
                        "target": "https://github.com/2048hhh/Kairo",
                    }
                ],
            }
        ],
        "days": {
            _iso(0): {
                "tag": "Welcome",
                "tag_type": "accent",
                "title": "欢迎使用 Kairo · 快速上手",
                "tasks": [
                    {
                        "id": "demo-1",
                        "title": "体验外观与通用设置（透明度、颜色、五种语言、置顶开关）",
                        "note": "点击右上角 ⚙️ 设置，0%–100% 可平滑调节玻璃不透明度",
                        "done": False,
                        "links": [
                            {
                                "type": "url",
                                "label": "Kairo GitHub 仓库",
                                "target": "https://github.com/2048hhh/Kairo",
                            }
                        ],
                    },
                    {
                        "id": "demo-2",
                        "title": "试着点下方「+ 新增日程 / 链接」绑定常用网页或本地文件夹",
                        "note": "也可以点击任务右侧的「推迟」按钮把任务自由挪到任意一天",
                        "done": False,
                        "links": [
                            {
                                "type": "url",
                                "label": "Python 官方文档",
                                "target": "https://docs.python.org/3/",
                            }
                        ],
                    },
                ],
            },
            _iso(1): {
                "tag": "Tip",
                "tag_type": "normal",
                "title": "滚轮快捷浏览与自由缩放",
                "tasks": [
                    {
                        "id": "demo-3",
                        "title": "在顶栏总览与日历区滑动鼠标滚轮，支持横向滚动与逐日切换",
                        "note": "展开后拖动窗口四边或四角，可像浏览器一样自由调整宽高",
                        "done": False,
                        "links": [],
                    }
                ],
            },
            _iso(3): {
                "tag": "Goal",
                "tag_type": "normal",
                "title": "把你的下一个目标写在这里",
                "tasks": [
                    {
                        "id": "demo-4",
                        "title": "规划本周重点任务并附上直达链接",
                        "note": "所有数据均仅保存在本地 schedule_data.json，不上传云端",
                        "done": False,
                        "links": [],
                    }
                ],
            },
        },
    }
