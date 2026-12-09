# -*- coding: utf-8 -*-
"""T22 / T48 / T61 · 部门级红线配置路由：GET/PUT /api/rules（阈值滑块 + 15 条规则独立开关 + 三模自定义红线）。

数据面：RuleConfig 表（T19，每租户一行）+ config/rules.yaml（15 条规则
元信息清单，前端 Toggle 渲染数据源）。PUT 同时写 audit_logs 留痕
（action='update_rules'，携带 custom_rules 变更时同步写 action='update_custom_rules'；
T23 的鉴权中间件将自动补充 user 信息）。
"""
from datetime import datetime
import json
from pathlib import Path
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
import yaml

from backend import auth as auth_mod
from backend.database import get_session_factory
from backend.models import AuditLog, RuleConfig, Tenant
from backend.schemas import (
    CustomRuleItem,
    RuleConfigOut,
    RuleConfigUpdateRequest,
    RuleMetaItem,
    RulesResponse,
)
from core.rule_engine import NUMERIC_DEFAULT_UNITS, NUMERIC_EXTRACT_PRESETS

_RULES_YAML_PATH = Path(__file__).resolve().parent.parent.parent / 'config' / 'rules.yaml'

# T48 / T61：全部三种自定义红线模式（关键词/数值阈值/AI 语义红线）均取消条数上限限制（保留常量为 None 供兼容）
MAX_CUSTOM_RULES = None
MAX_NL_CUSTOM_RULES = None


def _read_yaml_raw() -> dict:
    """读取并校验 config/rules.yaml，缺失或格式非法抛 RuntimeError。"""
    if not _RULES_YAML_PATH.is_file():
        raise RuntimeError(f"规则配置文件缺失：{_RULES_YAML_PATH}")
    try:
        with open(_RULES_YAML_PATH, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except Exception as e:
        raise RuntimeError(f"无法解析规则配置文件 {_RULES_YAML_PATH}: {e}") from e

    if not isinstance(data, dict) or not isinstance(data.get('rules'), list):
        raise RuntimeError(f"规则配置文件结构非法（缺少 rules 列表）：{_RULES_YAML_PATH}")
    return data


def _validate_and_normalize_custom_rules(
    items: list[CustomRuleItem],
    builtin_ids: set[str],
    rejected_details: list[str] | None = None,
) -> list[dict]:
    """校验并规范化 T48 / T61 自定义规则列表（模式必填项检查 + ID 去重；全部模式不设条数上限）。

    支持 keyword / nl / numeric 三种模式：
    - 若传入的是未经 Pydantic 预校验的原始 dict 或对象且 numeric 参数非法，
      将在剔除时记录原因至 rejected_details（若通过 HTTP 路由请求且违反必填约束，则抛 422）。
    """
    seen_ids: set[str] = set()
    normalized: list[dict] = []

    for idx, raw_item in enumerate(items, start=1):
        if isinstance(raw_item, dict):
            rid = str(raw_item.get('id') or '').strip()
            rname = str(raw_item.get('name') or '').strip()
            rmode = str(raw_item.get('mode') or 'keyword').strip()
            rseverity = str(raw_item.get('severity') or 'medium').strip()
            rcategory = str(raw_item.get('category') or '部门自定义红线').strip()
            renabled = bool(raw_item.get('enabled', True))
            rlogic = str(raw_item.get('logic') or 'contains_any').strip()
            raw_kws = raw_item.get('keywords') or []
            rinstruction = str(raw_item.get('instruction') or '').strip()
            rextract_template = str(raw_item.get('extract_template') or 'percent').strip()
            rextract_pattern = str(raw_item.get('extract_pattern') or '').strip()
            roperator = str(raw_item.get('operator') or 'gt').strip()
            rthreshold = float(raw_item.get('threshold') or 0.0)
            runit = str(raw_item.get('unit') or '').strip()
            rmessage = str(raw_item.get('message') or '').strip()
            rsuggestion = str(raw_item.get('suggestion') or '').strip()
            rlegal_basis = str(raw_item.get('legal_basis') or '').strip()
        else:
            rid = raw_item.id.strip()
            rname = raw_item.name.strip()
            rmode = raw_item.mode
            rseverity = raw_item.severity
            rcategory = (raw_item.category or '部门自定义红线').strip()
            renabled = bool(raw_item.enabled)
            rlogic = raw_item.logic
            raw_kws = raw_item.keywords or []
            rinstruction = (raw_item.instruction or '').strip()
            rextract_template = getattr(raw_item, 'extract_template', 'percent') or 'percent'
            rextract_pattern = (getattr(raw_item, 'extract_pattern', '') or '').strip()
            roperator = getattr(raw_item, 'operator', 'gt') or 'gt'
            rthreshold = float(getattr(raw_item, 'threshold', 0.0) or 0.0)
            runit = (getattr(raw_item, 'unit', '') or '').strip()
            rmessage = (raw_item.message or '').strip()
            rsuggestion = (raw_item.suggestion or '').strip()
            rlegal_basis = (raw_item.legal_basis or '').strip()

        if not rid or not rname:
            raise HTTPException(status_code=422, detail=f"第 {idx} 条自定义规则的 ID 与名称不能为空")
        if rid in builtin_ids:
            raise HTTPException(status_code=422, detail=f"自定义规则 ID '{rid}' 与系统内置规则冲突")
        if rid in seen_ids:
            raise HTTPException(status_code=422, detail=f"自定义规则 ID '{rid}' 重复")
        seen_ids.add(rid)

        clean_keywords = [k.strip() for k in raw_kws if isinstance(k, str) and k.strip()]

        if rmode == 'keyword' and not clean_keywords:
            raise HTTPException(
                status_code=422,
                detail=f"自定义关键词规则「{rname}」至少需要填写 1 个非空关键词",
            )
        if rmode == 'nl' and not rinstruction:
            raise HTTPException(
                status_code=422,
                detail=f"自然语言语义规则「{rname}」的审查指令（instruction）不能为空",
            )

        clean_extract_template = rextract_template if rextract_template in ('percent', 'amount', 'days', 'custom') else 'percent'
        clean_operator = roperator if roperator in ('gt', 'lt', 'gte', 'lte') else 'gt'
        clean_extract_pattern = rextract_pattern
        clean_threshold = rthreshold
        clean_unit = runit

        if rmode == 'numeric':
            if clean_threshold <= 0 or (not clean_extract_pattern and clean_extract_template == 'custom'):
                reason = f"规则「{rname}」（{rid}）numeric 参数非法（threshold={clean_threshold}, template={clean_extract_template}）"
                if rejected_details is not None:
                    rejected_details.append(reason)
                    continue
                raise HTTPException(status_code=422, detail=reason)

            if not clean_extract_pattern and clean_extract_template != 'custom':
                clean_extract_pattern = NUMERIC_EXTRACT_PRESETS.get(clean_extract_template, '')

            try:
                re.compile(clean_extract_pattern)
            except Exception as exc:
                reason = f"规则「{rname}」（{rid}）数值提取正则非法：{exc}"
                if rejected_details is not None:
                    rejected_details.append(reason)
                    continue
                raise HTTPException(status_code=422, detail=reason) from exc

            if not clean_unit:
                clean_unit = NUMERIC_DEFAULT_UNITS.get(clean_extract_template, '')

        if rmode == 'keyword':
            default_msg = f"检出部门自定义红线【{rname}】风险"
        elif rmode == 'numeric':
            default_msg = f"检出部门自定义数值红线【{rname}】风险"
        else:
            default_msg = f"违反部门自定义语义红线【{rname}】"

        normalized.append({
            'id': rid,
            'name': rname,
            'mode': rmode,
            'severity': rseverity,
            'category': rcategory or '部门自定义红线',
            'enabled': renabled,
            'logic': rlogic,
            'keywords': clean_keywords,
            'instruction': rinstruction,
            'extract_template': clean_extract_template,
            'extract_pattern': clean_extract_pattern,
            'operator': clean_operator,
            'threshold': clean_threshold,
            'unit': clean_unit,
            'message': rmessage or default_msg,
            'suggestion': rsuggestion or '建议按本部门自定义红线标准修订该条款',
            'legal_basis': rlegal_basis or '部门自定义风控红线',
        })

    return normalized


def create_rules_router(session_factory) -> APIRouter:
    """构建规则配置路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/rules', tags=['rules'])

    def _load_available_rules() -> list[RuleMetaItem]:
        """从 config/rules.yaml 读 15 条规则元信息（id/name/severity/category），
        yaml 缺失/非法 → RuntimeError（配置损坏是部署问题，不静默）。"""
        data = _read_yaml_raw()
        items: list[RuleMetaItem] = []
        for idx, r in enumerate(data.get('rules', [])):
            if not isinstance(r, dict) or not r.get('id') or not r.get('name'):
                raise RuntimeError(f"规则配置文件第 {idx + 1} 条缺少必填字段 id/name")
            items.append(
                RuleMetaItem(
                    id=str(r['id']),
                    name=str(r['name']),
                    severity=str(r.get('severity', 'low')),
                    category=str(r.get('category', '')),
                )
            )
        return items

    def _load_default_meta() -> dict:
        """从 config/rules.yaml 的 meta 段读取默认红线阈值与我方立场。"""
        data = _read_yaml_raw()
        meta = data.get('meta') or {}
        return {
            'penalty_max_pct': float(meta.get('penalty_max_pct', 20.0)),
            'deposit_max_pct': float(meta.get('deposit_max_pct', 20.0)),
            'payment_max_days': int(meta.get('payment_max_days', 60)),
            'overdue_max_wanfen': float(meta.get('overdue_max_wanfen', 5.0)),
            'our_side': str(meta.get('our_side', '乙方')),
            'our_city': str(meta.get('our_city', '北京市')),
        }

    def _config_to_out(cfg: RuleConfig) -> RuleConfigOut:
        """ORM 行 → RuleConfigOut（updated_at 转 ISO；disabled_rule_ids / custom_rules
        深拷贝防 ORM 可变共享）。"""
        updated_iso = (
            cfg.updated_at.isoformat()
            if getattr(cfg, 'updated_at', None) is not None
            else None
        )
        disabled_copy = list(cfg.disabled_rule_ids) if cfg.disabled_rule_ids else []
        raw_custom = getattr(cfg, 'custom_rules', None)
        custom_copy: list[CustomRuleItem] = []
        if isinstance(raw_custom, list):
            for c_item in raw_custom:
                if isinstance(c_item, dict) and c_item.get('id') and c_item.get('name'):
                    try:
                        custom_copy.append(CustomRuleItem(**c_item))
                    except Exception:
                        continue

        return RuleConfigOut(
            tenant_id=cfg.tenant_id,
            penalty_max_pct=float(cfg.penalty_max_pct),
            deposit_max_pct=float(cfg.deposit_max_pct),
            payment_max_days=int(cfg.payment_max_days),
            overdue_max_wanfen=float(cfg.overdue_max_wanfen),
            our_side=cfg.our_side,
            our_company=getattr(cfg, 'our_company', None),
            our_city=cfg.our_city,
            disabled_rule_ids=disabled_copy,
            custom_rules=custom_copy,
            updated_at=updated_iso,
        )

    @router.get('', response_model=RulesResponse)
    def get_rules(
        tenant_id: int,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """读取指定租户的红线配置 + 可用规则清单：
        先执行角色与部门归属校验（防跨部门枚举），再校验部门存在性；
        RuleConfig 行不存在时自动以 rules.yaml meta 默认值建一行自愈。"""
        auth_mod.require_rule_editor(tenant_id, user_payload, session_factory, write=False)
        available_rules = _load_available_rules()
        default_meta = _load_default_meta()

        session = session_factory()
        try:
            tenant = session.query(Tenant).filter_by(id=tenant_id).first()
            if tenant is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"未找到指定的租户/部门（tenant_id={tenant_id}）",
                )

            cfg = session.query(RuleConfig).filter_by(tenant_id=tenant_id).first()
            if cfg is None:
                cfg = RuleConfig(
                    tenant_id=tenant_id,
                    penalty_max_pct=default_meta['penalty_max_pct'],
                    deposit_max_pct=default_meta['deposit_max_pct'],
                    payment_max_days=default_meta['payment_max_days'],
                    overdue_max_wanfen=default_meta['overdue_max_wanfen'],
                    our_side=default_meta['our_side'],
                    our_company='',
                    our_city=default_meta['our_city'],
                    disabled_rule_ids=[],
                    custom_rules=[],
                )
                session.add(cfg)
                session.commit()
                session.refresh(cfg)

            return RulesResponse(
                config=_config_to_out(cfg),
                available_rules=available_rules,
            )
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"读取规则配置失败：{e}") from e
        finally:
            session.close()

    @router.put('', response_model=RulesResponse)
    def update_rules(
        req: RuleConfigUpdateRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """全量更新指定租户的红线配置（含 T48 / T61 可选 custom_rules 透传与 T79 部门权限隔离）。"""
        auth_mod.require_rule_editor(req.tenant_id, user_payload, session_factory, write=True)
        available_rules = _load_available_rules()
        valid_rule_ids = {item.id for item in available_rules}

        req_disabled = list(req.disabled_rule_ids or [])
        invalid_ids = [rid for rid in req_disabled if rid not in valid_rule_ids]
        if invalid_ids:
            raise HTTPException(
                status_code=422,
                detail=f"disabled_rule_ids 包含未知的规则 ID：{invalid_ids}",
            )

        # 去重并保持请求顺序
        dedup_disabled: list[str] = []
        for rid in req_disabled:
            if rid not in dedup_disabled:
                dedup_disabled.append(rid)

        # T48 / T61：若请求显式携带 custom_rules（非 None），执行校验与规范化；未传则保留存量不变
        validated_custom: list[dict] | None = None
        rejected_details: list[str] = []
        if req.custom_rules is not None:
            validated_custom = _validate_and_normalize_custom_rules(
                req.custom_rules,
                valid_rule_ids,
                rejected_details=None,
            )

        session = session_factory()
        try:
            tenant = session.query(Tenant).filter_by(id=req.tenant_id).first()
            if tenant is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"未找到指定的租户/部门（tenant_id={req.tenant_id}）",
                )

            cfg = session.query(RuleConfig).filter_by(tenant_id=req.tenant_id).first()
            if cfg is None:
                cfg = RuleConfig(
                    tenant_id=req.tenant_id,
                    penalty_max_pct=float(req.penalty_max_pct),
                    deposit_max_pct=float(req.deposit_max_pct),
                    payment_max_days=int(req.payment_max_days),
                    overdue_max_wanfen=float(req.overdue_max_wanfen),
                    our_side=req.our_side,
                    our_company=(req.our_company or '').strip() or None,
                    our_city=req.our_city,
                    disabled_rule_ids=dedup_disabled,
                    custom_rules=validated_custom if validated_custom is not None else [],
                )
                session.add(cfg)
            else:
                cfg.penalty_max_pct = float(req.penalty_max_pct)
                cfg.deposit_max_pct = float(req.deposit_max_pct)
                cfg.payment_max_days = int(req.payment_max_days)
                cfg.overdue_max_wanfen = float(req.overdue_max_wanfen)
                cfg.our_side = req.our_side
                if req.our_company is not None:
                    cfg.our_company = req.our_company.strip() or None
                cfg.our_city = req.our_city
                cfg.disabled_rule_ids = list(dedup_disabled)
                if validated_custom is not None:
                    cfg.custom_rules = list(validated_custom)
                cfg.updated_at = datetime.now()

            audit_detail = json.dumps(
                {
                    'penalty_max_pct': float(req.penalty_max_pct),
                    'deposit_max_pct': float(req.deposit_max_pct),
                    'payment_max_days': int(req.payment_max_days),
                    'overdue_max_wanfen': float(req.overdue_max_wanfen),
                    'our_side': req.our_side,
                    'our_company': getattr(cfg, 'our_company', None),
                    'our_city': req.our_city,
                    'disabled_rule_ids': dedup_disabled,
                },
                ensure_ascii=False,
            )
            audit_user = str((user_payload or {}).get('sub') or 'admin')
            audit_role = str((user_payload or {}).get('role') or 'admin')
            audit_row = AuditLog(
                user_name=audit_user,
                role=audit_role,
                tenant_id=req.tenant_id,
                action='update_rules',
                target=f"tenant:{req.tenant_id}",
                detail=audit_detail,
            )
            session.add(audit_row)

            # T48 / T61 架构侧评审约束 5：自定义规则变更独立审计留痕 action='update_custom_rules'
            if validated_custom is not None:
                custom_audit_detail = json.dumps(
                    {
                        'total_custom_rules': len(validated_custom),
                        'enabled_custom_rules': sum(1 for r in validated_custom if r.get('enabled', True)),
                        'nl_custom_rules': sum(1 for r in validated_custom if r.get('mode') == 'nl'),
                        'numeric_custom_rules': sum(1 for r in validated_custom if r.get('mode') == 'numeric'),
                        'rejected_details': rejected_details,
                        'rule_ids': [r['id'] for r in validated_custom],
                    },
                    ensure_ascii=False,
                )
                session.add(
                    AuditLog(
                        user_name=audit_user,
                        role=audit_role,
                        tenant_id=req.tenant_id,
                        action='update_custom_rules',
                        target=f"tenant:{req.tenant_id}",
                        detail=custom_audit_detail,
                    )
                )

            session.commit()
            session.refresh(cfg)

            return RulesResponse(
                config=_config_to_out(cfg),
                available_rules=available_rules,
            )
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"更新规则配置失败：{e}") from e
        finally:
            session.close()

    return router