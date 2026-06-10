import re
from typing import List, Dict, Any, Optional
from datetime import datetime, date
from sqlalchemy.orm import Session
from app.models import (
    ClaimCase, ClaimMaterial, RuleCheck, MaterialType,
    MissingDocument, TextExtraction, CaseStatus
)
from app.config import settings


class RuleEngineService:
    RULES = [
        {
            "code": "R001",
            "name": "保单材料完整性检查",
            "category": "document_completeness",
            "severity": "error",
            "check": lambda ctx: ctx.has_material(MaterialType.POLICY),
            "explanation": "缺少保单材料，无法核对保险责任和承保信息",
            "suggestion": "请上传电子保单或保单照片，并确保包含保单号、投保人、被保险人信息",
            "missing_doc": {"type": MaterialType.POLICY, "name": "保险单", "priority": "high", "deadline": 7}
        },
        {
            "code": "R002",
            "name": "身份证明材料检查",
            "category": "document_completeness",
            "severity": "error",
            "check": lambda ctx: ctx.has_material(MaterialType.ID_CARD),
            "explanation": "缺少身份证明材料，无法核实申请人身份",
            "suggestion": "请上传申请人身份证正反面照片",
            "missing_doc": {"type": MaterialType.ID_CARD, "name": "身份证正反面", "priority": "high", "deadline": 7}
        },
        {
            "code": "R003",
            "name": "费用票据检查",
            "category": "document_completeness",
            "severity": "error",
            "check": lambda ctx: ctx.has_any_material([MaterialType.INVOICE, MaterialType.RECEIPT]),
            "explanation": "缺少费用票据，无法核实实际支出金额",
            "suggestion": "请上传医疗发票原件或正规收据",
            "missing_doc": {"type": MaterialType.INVOICE, "name": "医疗费用发票", "priority": "high", "deadline": 7}
        },
        {
            "code": "R004",
            "name": "诊断证明检查",
            "category": "document_completeness",
            "severity": "warning",
            "check": lambda ctx: ctx.has_any_material([MaterialType.MEDICAL_RECORD, MaterialType.DISCHARGE_SUMMARY]),
            "explanation": "缺少诊断证明或病历材料，无法确认理赔事由的真实性",
            "suggestion": "请上传门诊病历、诊断证明或出院小结",
            "missing_doc": {"type": MaterialType.MEDICAL_RECORD, "name": "诊断证明/病历", "priority": "normal", "deadline": 10}
        },
        {
            "code": "R005",
            "name": "保单号一致性检查",
            "category": "information_consistency",
            "severity": "error",
            "check": lambda ctx: ctx.check_field_consistency("policy_number"),
            "explanation": "保单号在不同材料中不一致或无法匹配系统记录",
            "suggestion": "请核对保单号并确保所有材料中的保单号一致",
            "missing_doc": None
        },
        {
            "code": "R006",
            "name": "姓名一致性检查",
            "category": "information_consistency",
            "severity": "error",
            "check": lambda ctx: ctx.check_field_consistency("name"),
            "explanation": "被保险人/申请人姓名在不同材料中不一致",
            "suggestion": "请核对姓名信息，确保身份证件与票据、病历中的姓名一致",
            "missing_doc": None
        },
        {
            "code": "R007",
            "name": "证件号码一致性检查",
            "category": "information_consistency",
            "severity": "error",
            "check": lambda ctx: ctx.check_field_consistency("id_number"),
            "explanation": "身份证号在不同材料中不一致",
            "suggestion": "请核对身份证号码信息",
            "missing_doc": None
        },
        {
            "code": "R008",
            "name": "日期逻辑检查",
            "category": "logical_validity",
            "severity": "warning",
            "check": lambda ctx: ctx.check_date_logic(),
            "explanation": "事故日期、就诊日期、发票日期之间存在逻辑矛盾",
            "suggestion": "请确保事故日期在保险期间内，就诊日期发生在事故日期之后",
            "missing_doc": None
        },
        {
            "code": "R009",
            "name": "金额合理性检查",
            "category": "logical_validity",
            "severity": "warning",
            "check": lambda ctx: ctx.check_amount_reasonableness(),
            "explanation": "申请金额与票据金额差异较大或超出常规范围",
            "suggestion": "请核实申请金额与实际票据总额是否一致",
            "missing_doc": None
        },
        {
            "code": "R010",
            "name": "重复单据检查",
            "category": "fraud_detection",
            "severity": "critical",
            "check": lambda ctx: not ctx.has_duplicate_materials(),
            "explanation": "检测到重复提交的单据材料，可能存在重复理赔风险",
            "suggestion": "请确保每份票据仅提交一次，移除重复上传的材料",
            "missing_doc": None
        },
        {
            "code": "R011",
            "name": "票据日期有效性检查",
            "category": "logical_validity",
            "severity": "warning",
            "check": lambda ctx: ctx.check_invoice_dates_valid(),
            "explanation": "票据日期超出理赔追溯期或发生在未来",
            "suggestion": "请确认票据日期在规定的理赔时效内",
            "missing_doc": None
        },
        {
            "code": "R012",
            "name": "OCR识别置信度检查",
            "category": "data_quality",
            "severity": "info",
            "check": lambda ctx: ctx.check_ocr_confidence(),
            "explanation": "部分材料OCR识别置信度较低，可能影响数据准确性",
            "suggestion": "建议人工核对关键信息或重新上传清晰的材料",
            "missing_doc": None
        },
    ]

    def __init__(self, db: Session):
        self.db = db

    def run_all_checks(self, case: ClaimCase) -> List[RuleCheck]:
        self.db.query(RuleCheck).filter(RuleCheck.case_id == case.id).delete()
        self.db.query(MissingDocument).filter(MissingDocument.case_id == case.id).delete()

        context = RuleContext(self.db, case)
        results = []
        missing_docs = []

        for rule in self.RULES:
            try:
                passed = rule["check"](context)
            except Exception as e:
                passed = False

            check = RuleCheck(
                case_id=case.id,
                rule_code=rule["code"],
                rule_name=rule["name"],
                rule_category=rule["category"],
                passed=passed,
                severity=rule["severity"],
                explanation=rule["explanation"] if not passed else None,
                suggestion=rule["suggestion"] if not passed else None
            )
            self.db.add(check)
            results.append(check)

            if not passed and rule.get("missing_doc"):
                md = rule["missing_doc"]
                existing = self.db.query(MissingDocument).filter(
                    MissingDocument.case_id == case.id,
                    MissingDocument.document_type == md["type"]
                ).first()
                if not existing:
                    missing_docs.append(MissingDocument(
                        case_id=case.id,
                        document_type=md["type"],
                        document_name=md["name"],
                        reason=rule["explanation"],
                        priority=md["priority"],
                        deadline_days=md["deadline"]
                    ))

        for md in missing_docs:
            self.db.add(md)

        has_critical = any(r.severity == "critical" and not r.passed for r in results)
        has_errors = any(r.severity == "error" and not r.passed for r in results)
        has_warnings = any(r.severity == "warning" and not r.passed for r in results)

        if has_critical:
            case.status = CaseStatus.PENDING_REVIEW
        elif has_errors and missing_docs:
            case.status = CaseStatus.SUPPLEMENT_REQUESTED
        else:
            case.status = CaseStatus.RULE_CHECK_COMPLETED

        self.db.commit()
        for r in results:
            self.db.refresh(r)
        return results

    def get_rule_results(self, case_id: int) -> List[RuleCheck]:
        return self.db.query(RuleCheck).filter(RuleCheck.case_id == case_id).all()

    def get_missing_documents(self, case_id: int) -> List[MissingDocument]:
        return self.db.query(MissingDocument).filter(MissingDocument.case_id == case_id).all()


class RuleContext:
    def __init__(self, db: Session, case: ClaimCase):
        self.db = db
        self.case = case
        self._materials = None
        self._extractions = None

    @property
    def materials(self) -> List[ClaimMaterial]:
        if self._materials is None:
            self._materials = self.db.query(ClaimMaterial).filter(
                ClaimMaterial.case_id == self.case.id
            ).all()
        return self._materials

    @property
    def extractions(self) -> Dict[int, List[TextExtraction]]:
        if self._extractions is None:
            self._extractions = {}
            for mat in self.materials:
                exts = self.db.query(TextExtraction).filter(
                    TextExtraction.material_id == mat.id
                ).all()
                self._extractions[mat.id] = exts
        return self._extractions

    def has_material(self, material_type: MaterialType) -> bool:
        return any(m.material_type == material_type and not m.is_duplicate for m in self.materials)

    def has_any_material(self, types: List[MaterialType]) -> bool:
        return any(m.material_type in types and not m.is_duplicate for m in self.materials)

    def has_duplicate_materials(self) -> bool:
        return any(m.is_duplicate for m in self.materials)

    def get_all_field_values(self, field_name: str) -> List[str]:
        values = []
        field_aliases = {
            "name": ["name", "patient_name", "claimant_name", "insured_name", "buyer_name"],
            "id_number": ["id_number", "tax_id", "buyer_tax_id"],
            "amount": ["amount", "total_amount", "total_cost", "total_hospital_cost"],
            "policy_number": ["policy_number"],
        }
        aliases = field_aliases.get(field_name, [field_name])

        for mat_id, exts in self.extractions.items():
            for ext in exts:
                if ext.field_name in aliases and ext.field_value:
                    values.append(str(ext.field_value).strip())
        return list(set(values))

    def check_field_consistency(self, field_name: str) -> bool:
        values = self.get_all_field_values(field_name)

        if field_name == "name":
            if self.case.claimant_name:
                values.append(self.case.claimant_name)
            if self.case.insured_name:
                values.append(self.case.insured_name)
        elif field_name == "id_number":
            if self.case.claimant_id_number:
                values.append(self.case.claimant_id_number)
            if self.case.insured_id_number:
                values.append(self.case.insured_id_number)
        elif field_name == "policy_number":
            if self.case.policy_number:
                values.append(self.case.policy_number)

        values = [v for v in values if v]
        if len(values) <= 1:
            return True

        normalized = [self._normalize(v) for v in values]
        return len(set(normalized)) == 1

    def _normalize(self, value: str) -> str:
        return re.sub(r"[\s\-_·]", "", value).upper()

    def check_date_logic(self) -> bool:
        dates = []
        for mat_id, exts in self.extractions.items():
            for ext in exts:
                if "date" in ext.field_name and ext.field_value:
                    parsed = self._parse_date(ext.field_value)
                    if parsed:
                        dates.append(parsed)

        if self.case.accident_date:
            accident = self.case.accident_date
            for d in dates:
                if d < accident:
                    return False

        today = date.today()
        for d in dates:
            if d > today:
                return False

        return True

    def check_invoice_dates_valid(self) -> bool:
        return self.check_date_logic()

    def check_amount_reasonableness(self) -> bool:
        amounts = []
        for mat_id, exts in self.extractions.items():
            for ext in exts:
                if "amount" in ext.field_name and ext.field_value:
                    try:
                        amt = float(str(ext.field_value).replace(",", "").replace("￥", "").replace("¥", ""))
                        if amt > 0:
                            amounts.append(amt)
                    except (ValueError, TypeError):
                        pass

        if not amounts:
            return True

        total = sum(amounts)
        claimed = self.case.claim_amount or 0

        if claimed <= 0:
            return True

        ratio = claimed / total if total > 0 else 0
        return 0.5 <= ratio <= 1.5

    def check_ocr_confidence(self) -> bool:
        from app.models import OcrResult
        low_conf_count = 0
        for mat in self.materials:
            ocr = self.db.query(OcrResult).filter(
                OcrResult.material_id == mat.id,
                OcrResult.confidence < settings.CONFIDENCE_THRESHOLD
            ).first()
            if ocr:
                low_conf_count += 1
        return low_conf_count == 0

    def _parse_date(self, date_str: str) -> Optional[date]:
        formats = [
            "%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d",
            "%Y年%m月%d日", "%Y年%m月%d",
            "%m/%d/%Y", "%d-%m-%Y"
        ]
        for fmt in formats:
            try:
                return datetime.strptime(date_str.strip(), fmt).date()
            except ValueError:
                continue
        return None
