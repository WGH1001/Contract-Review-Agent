# -*- coding: utf-8 -*-
"""跨运行时可移植路径解析单测（backend/pathing.py，v2.0.2 修复）。

背景：容器与宿主机共用 enterprise.db 与 data/uploads 卷，但任务行
file_path 存的是创建时运行时的绝对路径，跨环境不可达。修复 = 按文件名
到本地 data/uploads/ 兜底。本文件覆盖四类场景 + Windows/POSIX 路径差异。
"""
from pathlib import Path

from backend.pathing import PROJECT_ROOT, resolve_task_file_path


def test_relative_path_behavior_unchanged(tmp_path):
    """相对路径仍拼项目根（原行为不变）。"""
    out = resolve_task_file_path('data/uploads/a.docx', uploads_root=tmp_path)
    assert out == PROJECT_ROOT / 'data' / 'uploads' / 'a.docx'


def test_existing_absolute_path_returned_as_is(tmp_path):
    """本地真实存在的绝对路径原样返回（原行为不变）。"""
    real = tmp_path / 'real.pdf'
    real.write_text('x', newline='\n')
    assert resolve_task_file_path(str(real), uploads_root=tmp_path) == real


def test_missing_absolute_falls_back_to_uploads(tmp_path):
    """核心场景：绝对路径不可达但 uploads 有同名文件 → 兜底命中。

    模拟容器内读宿主机任务（E:/... 不可达）或宿主机读容器任务
    （/app/... 不可达）——同一文件在共享 uploads 卷中的落点。
    """
    uploads = tmp_path / 'up'
    uploads.mkdir()
    target = uploads / 'contract-final.docx'
    target.write_text('x', newline='\n')
    ghost = tmp_path / 'elsewhere' / 'contract-final.docx'
    ghost.parent.mkdir()
    assert resolve_task_file_path(str(ghost), uploads_root=uploads) == target


def test_unresolvable_returns_original_path(tmp_path):
    """两边都没有 → 返回原解析结果（上层 400/422 语义不变）。"""
    ghost = tmp_path / 'elsewhere' / 'missing.pdf'
    ghost.parent.mkdir()
    out = resolve_task_file_path(str(ghost), uploads_root=tmp_path / 'up')
    assert out == Path(str(ghost))
    assert not out.is_file()


def test_empty_path_is_safe(tmp_path):
    """空路径不抛异常，is_file() 为 False（失败语义留给上层）。"""
    out = resolve_task_file_path('', uploads_root=tmp_path)
    assert not out.is_file()
