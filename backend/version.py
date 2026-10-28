# -*- coding: utf-8 -*-
"""backend.version · 应用版本单一事实源（T53）。

FastAPI 实例、/api/health、/api/agent/manifest 三处版本号统一引用本常量，
杜绝散落硬编码漂移（此前 health=2.0.0 / manifest=2.0.17 / 实际 v2.0.19）。
发版时只改这一处。
"""
APP_VERSION = '2.0.27'
