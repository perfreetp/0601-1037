import re
import hashlib
from typing import List, Dict, Any, Optional
from datetime import datetime, date, timedelta
from sqlalchemy.orm import Session
from app.models import (
    ClaimCase, ClaimMaterial, RiskFactor, RiskLevel,
    RuleCheck, TextExtraction, OcrResult, MaterialType,
    CaseStatus
)
from app.config import settings


class RiskAssessmentService:
    RISK_FACTORS = [
        {
            "code": "RF001",
            "name": "多次理赔历史",
            "description": "同一被保险人在短期内多次申请理赔",
            "weight": 2.0,
            "detect": lambda svc, case: svc._check_multiple_claims(case)
        },
        {
            "code": "RF002",
            "name": "高额理赔申请",
            "description": "申请金额超出常规范围，需要重点复核",
            "weight": 1.5,
            "detect": lambda svc, case: svc._check_high_amount(case)
        },
        {
            "code": "RF003",
            "name": "单据重复使用嫌疑",
            "description": "检测到与历史案件相同的票据编号或文件哈希",
            "weight": 3.0,
            "detect": lambda svc, case: svc._check_duplicate_documents(case)
        },
        {
            "code": "RF004",
            "name": "信息不一致",
            "description": "关键信息（姓名、证件号、金额等）在材料间存在矛盾",
            "weight": 2.5,
            "detect": lambda svc, case: svc._check_inconsistencies(case)
        },
        {
            "code": "RF005",
            "name": "事故时间敏感",
            "description": "事故发生在保单生效初期或即将到期时",
            "weight": 1.0,
            "detect": lambda svc, case: svc._check_timing_sensitivity(case)
        },
        {
            "code": "RF006",
            "name": "OCR识别质量低",
            "description": "材料识别置信度低，可能存在篡改或模糊",
            "weight": 1.0,
            "detect": lambda svc, case: svc._check_low_ocr_quality(case)
        },
        {
            "code": "RF007",
            "name": "诊断与费用不匹配",
            "description": "诊断结果与申报费用水平存在较大差异",
            "weight": 1.5,
            "detect": lambda svc, case: svc._check_diagnosis_amount_match(case)
        },
        {
            "code": "RF008",
            "name": "材料完整性不足",
            "description": "缺少关键证明材料，信息链不完整",
            "weight": 1.5,
            "detect": lambda svc, case: svc._check_incomplete_materials(case)
        },
        {
            "code": "RF009",
            "name": "节假日集中理赔",
            "description": "事故发生在节假日前后，存在异常模式",
            "weight": 0.5,
            "detect": lambda svc, case: svc._check_holiday_pattern(case)
        },
        {
            "code": "RF010",
            "name": "异地就医嫌疑",
            "description": "就医地点与被保险人常驻地差异较大",
            "weight": 1.0,
            "detect": lambda svc, case: svc._check_location_anomaly(case)
        },
    ]

    def __init__(self, db: Session):
        self.db = db

    def assess_risk(self, case: ClaimCase) -> Dict[str, Any]:
        self.db.query(RiskFactor).filter(RiskFactor.case_id == case.id).delete()

        detected_factors = []
        total_score = 0.0
        max_possible = sum(f["weight"] for f in self.RISK_FACTORS)

        for factor_def in self.RISK_FACTORS:
            try:
                result = factor_def["detect"](self, case)
                if result and result.get("detected"):
                    score = result.get("score", 1.0) * factor_def["weight"]
                    factor = RiskFactor(
                        case_id=case.id,
                        factor_code=factor_def["code"],
                        factor_name=factor_def["name"],
                        description=result.get("detail", factor_def["description"]),
                        score=min(score, factor_def["weight"]),
                        weight=factor_def["weight"],
                        evidence=result.get("evidence")
                    )
                    self.db.add(factor)
                    detected_factors.append(factor)
                    total_score += min(score, factor_def["weight"])
            except Exception:
                continue

        normalized_score = total_score / max_possible if max_possible > 0 else 0.0
        normalized_score = round(normalized_score, 4)

        if normalized_score >= settings.RISK_HIGH_THRESHOLD:
            risk_level = RiskLevel.HIGH
            case.status = CaseStatus.PENDING_REVIEW
        elif normalized_score >= settings.RISK_MEDIUM_THRESHOLD:
            risk_level = RiskLevel.MEDIUM
            if case.status == CaseStatus.RULE_CHECK_COMPLETED:
                case.status = CaseStatus.PENDING_REVIEW
        else:
            risk_level = RiskLevel.LOW
            if case.status == CaseStatus.RULE_CHECK_COMPLETED:
                case.status = CaseStatus.REVIEW_COMPLETED

        case.risk_level = risk_level
        case.risk_score = normalized_score

        self.db.commit()
        for f in detected_factors:
            self.db.refresh(f)

        return {
            "case_id": case.id,
            "risk_level": risk_level,
            "risk_score": normalized_score,
            "factors": detected_factors
        }

    def get_risk_assessment(self, case_id: int) -> Dict[str, Any]:
        case = self.db.query(ClaimCase).filter(ClaimCase.id == case_id).first()
        if not case:
            return {"case_id": case_id, "risk_level": RiskLevel.LOW, "risk_score": 0.0, "factors": []}

        factors = self.db.query(RiskFactor).filter(RiskFactor.case_id == case_id).all()
        return {
            "case_id": case.id,
            "risk_level": case.risk_level,
            "risk_score": case.risk_score,
            "factors": factors
        }

    def _check_multiple_claims(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        if not case.claimant_id_number and not case.insured_id_number:
            return None

        id_to_check = case.claimant_id_number or case.insured_id_number
        three_months_ago = datetime.now() - timedelta(days=90)

        recent_cases = self.db.query(ClaimCase).filter(
            ClaimCase.id != case.id,
            (ClaimCase.claimant_id_number == id_to_check) |
            (ClaimCase.insured_id_number == id_to_check),
            ClaimCase.submitted_at >= three_months_ago
        ).all()

        count = len(recent_cases)
        if count >= 3:
            return {
                "detected": True,
                "score": min(count / 5.0, 1.0),
                "detail": f"近90天内该证件号存在 {count} 次理赔记录，超过正常频率",
                "evidence": {
                    "recent_count": count,
                    "time_window_days": 90,
                    "recent_case_numbers": [c.case_number for c in recent_cases[:5]]
                }
            }
        elif count >= 1:
            return {
                "detected": True,
                "score": count / 5.0,
                "detail": f"近90天内该证件号存在 {count} 次理赔记录",
                "evidence": {
                    "recent_count": count,
                    "time_window_days": 90
                }
            }
        return {"detected": False}

    def _check_high_amount(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        amount = case.claim_amount or 0
        if amount >= 100000:
            return {
                "detected": True,
                "score": 1.0,
                "detail": f"申请金额 {amount:,.2f} 元，属于高额理赔申请",
                "evidence": {"claim_amount": amount, "threshold": 100000}
            }
        elif amount >= 50000:
            return {
                "detected": True,
                "score": 0.6,
                "detail": f"申请金额 {amount:,.2f} 元，金额较高",
                "evidence": {"claim_amount": amount, "threshold": 50000}
            }
        return {"detected": False}

    def _check_duplicate_documents(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        materials = self.db.query(ClaimMaterial).filter(
            ClaimMaterial.case_id == case.id
        ).all()

        hashes = [m.file_hash for m in materials if m.file_hash]

        if not hashes:
            return {"detected": False}

        dup_materials = self.db.query(ClaimMaterial).filter(
            ClaimMaterial.case_id != case.id,
            ClaimMaterial.file_hash.in_(hashes)
        ).all()

        case_internal_dups = [m for m in materials if m.is_duplicate]

        if dup_materials or case_internal_dups:
            dup_count = len(dup_materials) + len(case_internal_dups)
            return {
                "detected": True,
                "score": min(dup_count / 2.0, 1.0),
                "detail": f"检测到 {dup_count} 份可能重复使用的单据",
                "evidence": {
                    "cross_case_duplicates": len(dup_materials),
                    "internal_duplicates": len(case_internal_dups),
                    "matched_case_ids": list(set(dm.case_id for dm in dup_materials))[:5]
                }
            }
        return {"detected": False}

    def _check_inconsistencies(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        failed_checks = self.db.query(RuleCheck).filter(
            RuleCheck.case_id == case.id,
            RuleCheck.rule_category == "information_consistency",
            RuleCheck.passed == False
        ).all()

        if failed_checks:
            names = [c.rule_name for c in failed_checks]
            return {
                "detected": True,
                "score": min(len(failed_checks) / 3.0, 1.0),
                "detail": f"存在信息不一致问题: {', '.join(names)}",
                "evidence": {"failed_rules": names, "count": len(failed_checks)}
            }
        return {"detected": False}

    def _check_timing_sensitivity(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        if not case.accident_date:
            return {"detected": False}

        extractions = self.db.query(TextExtraction).join(ClaimMaterial).filter(
            ClaimMaterial.case_id == case.id,
            TextExtraction.field_name == "policy_start_date"
        ).first()

        if extractions and extractions.field_value:
            try:
                from dateutil import parser as date_parser
                policy_start = date_parser.parse(extractions.field_value).date()
                days_since_start = (case.accident_date - policy_start).days
                if 0 <= days_since_start <= 30:
                    return {
                        "detected": True,
                        "score": 0.8,
                        "detail": f"事故发生在保单生效后 {days_since_start} 天，属于观察期内",
                        "evidence": {"policy_start_date": str(policy_start), "accident_date": str(case.accident_date)}
                    }
            except Exception:
                pass

        submitted = case.submitted_at.date() if case.submitted_at else date.today()
        days_to_submit = (submitted - case.accident_date).days if case.accident_date else 0
        if days_to_submit > 180:
            return {
                "detected": True,
                "score": 0.5,
                "detail": f"距离事故发生 {days_to_submit} 天后才提交理赔，时间间隔较长",
                "evidence": {"delay_days": days_to_submit}
            }

        return {"detected": False}

    def _check_low_ocr_quality(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        materials = self.db.query(ClaimMaterial).filter(ClaimMaterial.case_id == case.id).all()
        if not materials:
            return {"detected": False}

        low_conf = []
        for mat in materials:
            ocr = self.db.query(OcrResult).filter(
                OcrResult.material_id == mat.id,
                OcrResult.confidence < settings.CONFIDENCE_THRESHOLD
            ).first()
            if ocr:
                low_conf.append((mat.file_name, ocr.confidence))

        if low_conf:
            ratio = len(low_conf) / len(materials)
            return {
                "detected": True,
                "score": ratio,
                "detail": f"{len(low_conf)}/{len(materials)} 份材料OCR识别置信度低于阈值",
                "evidence": {"low_confidence_files": low_conf[:5], "threshold": settings.CONFIDENCE_THRESHOLD}
            }
        return {"detected": False}

    def _check_diagnosis_amount_match(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        amount = case.claim_amount or 0
        if amount <= 0:
            return {"detected": False}

        extractions = self.db.query(TextExtraction).join(ClaimMaterial).filter(
            ClaimMaterial.case_id == case.id,
            TextExtraction.field_name == "diagnosis"
        ).all()

        diagnoses = [e.field_value for e in extractions if e.field_value]
        if not diagnoses:
            return {"detected": False}

        minor_keywords = ["感冒", "发烧", "咳嗽", "头疼", "腹泻", "皮外伤", "擦伤"]
        major_keywords = ["骨折", "手术", "住院", "癌症", "肿瘤", "心梗", "中风", "器官移植"]

        has_minor = any(any(k in d for k in minor_keywords) for d in diagnoses)
        has_major = any(any(k in d for k in major_keywords) for d in diagnoses)

        if has_minor and amount > 20000:
            return {
                "detected": True,
                "score": 0.7,
                "detail": f"诊断为轻症但申请金额 {amount:,.2f} 元偏高",
                "evidence": {"diagnoses": diagnoses, "claim_amount": amount}
            }

        if not has_major and amount > 80000:
            return {
                "detected": True,
                "score": 0.5,
                "detail": f"未检测到重疾诊断但申请金额 {amount:,.2f} 元较高",
                "evidence": {"diagnoses": diagnoses, "claim_amount": amount}
            }

        return {"detected": False}

    def _check_incomplete_materials(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        from app.services.rule_engine import RuleEngineService
        rule_service = RuleEngineService(self.db)
        missing = rule_service.get_missing_documents(case.id)

        high_priority = [m for m in missing if m.priority == "high"]
        if high_priority:
            return {
                "detected": True,
                "score": min(len(high_priority) / 3.0, 1.0),
                "detail": f"缺少 {len(high_priority)} 份高优先级材料",
                "evidence": {"missing_count": len(missing), "high_priority_count": len(high_priority)}
            }
        elif missing:
            return {
                "detected": True,
                "score": 0.3,
                "detail": f"缺少 {len(missing)} 份辅助材料",
                "evidence": {"missing_count": len(missing)}
            }
        return {"detected": False}

    def _check_holiday_pattern(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        if not case.accident_date:
            return {"detected": False}

        d = case.accident_date
        month, day = d.month, d.day

        holidays = [
            (1, 1), (1, 2), (1, 3),
            (2, 10), (2, 11), (2, 12), (2, 13), (2, 14), (2, 15), (2, 16), (2, 17),
            (4, 4), (4, 5), (4, 6),
            (5, 1), (5, 2), (5, 3),
            (6, 10), (6, 11), (6, 12),
            (9, 15), (9, 16), (9, 17),
            (10, 1), (10, 2), (10, 3), (10, 4), (10, 5), (10, 6), (10, 7),
            (12, 25), (12, 31)
        ]

        if (month, day) in holidays or d.weekday() >= 5:
            return {
                "detected": True,
                "score": 0.3,
                "detail": "事故发生在节假日或周末",
                "evidence": {"accident_date": str(d), "weekday": d.strftime("%A")}
            }
        return {"detected": False}

    def _check_location_anomaly(self, case: ClaimCase) -> Optional[Dict[str, Any]]:
        materials = self.db.query(ClaimMaterial).filter(
            ClaimMaterial.case_id == case.id,
            ClaimMaterial.material_type == MaterialType.MEDICAL_RECORD
        ).all()

        if not materials:
            return {"detected": False}

        if case.claimant_id_number:
            id_prefix = case.claimant_id_number[:6] if case.claimant_id_number else ""
            if id_prefix and not id_prefix.startswith(("110", "120", "310", "4401", "4403")):
                return {
                    "detected": True,
                    "score": 0.3,
                    "detail": "就医地点与身份证归属地可能存在较大差异",
                    "evidence": {"id_prefix": id_prefix}
                }

        return {"detected": False}
