# -*- coding: utf-8 -*-
"""跨运行时可移植的任务源文件路径解析（v2.0.2 修复）。

背景：docker compose 将 ./data 挂载进容器，容器与宿主机共用同一个
enterprise.db；但 ReviewTask.file_path 存的是"任务创建时那个运行时"的
绝对路径（宿主机 E:/agent/... 或容器 /app/data/...）。在另一侧运行时里
该绝对路径不可达，导致问答预检 / 报告导出 / 失败重试误报
"源文件不可读或已被清理"——而文件本体实际就在共享的 data/uploads/
目录中（上传时重名自动加时间戳/序号后缀，文件名全局唯一，按名兜底安全）。

解析规则（resolve_task_file_path）：
1. 空路径 → 返回项目根 Path（is_file() 为 False，失败语义留给上层）；
2. 相对路径 → 拼接项目根（与既有行为一致）；
3. 解析结果已存在（is_file）→ 原样返回（原行为不变）；
4. 否则按文件名到本运行时 data/uploads/ 兜底查找（跨运行时场景：
   同一共享文件在两侧目录中的实际落点）；
5. 兜底仍找不到 → 返回解析结果（上层按原语义报 400/422）。
"""
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPLOADS_ROOT = PROJECT_ROOT / 'data' / 'uploads'


def resolve_task_file_path(raw_path: str,
                           uploads_root: Optional[Path] = None) -> Path:
    """把数据库中的 file_path 解析为当前运行时可达的本地 Path。

    uploads_root 参数仅供测试注入临时目录；生产一律用默认 data/uploads/。
    """
    p = Path(raw_path or '')
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    if p.is_file():
        return p
    candidate = (uploads_root or DEFAULT_UPLOADS_ROOT) / p.name
    if candidate.is_file():
        return candidate
    return p
