import json
import hashlib
import asyncio
import httpx
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime, date
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_
from fastapi import UploadFile
from app.models import (
    ClaimCase, ClaimMaterial, ManualReview, ReviewResult,
    CaseStatus, MaterialType, MissingDocument, ApiCallLog,
    TextExtraction, RuleCheck, RiskFactor, OcrResult
)
from app.schemas import CaseSubmitRequest, ReviewSubmitRequest, AssignReviewerRequest
from app.utils.file_utils import generate_case_number, save_upload_file, is_allowed_file, calculate_file_hash
from app.services.ocr_service import OCRService
from app.services.rule_engine import RuleEngineService
from app.services.risk_service import RiskAssessmentService
from app.config import settings


class CaseService:
    STATUS_DESCRIPTIONS = {
        CaseStatus.SUBMITTED: "案件已提交，等待材料处理",
        CaseStatus.OCR_PROCESSING: "正在进行材料OCR识别",
        CaseStatus.OCR_COMPLETED: "OCR识别完成",
        CaseStatus.EXTRACTING: "正在抽取关键字段",
        CaseStatus.EXTRACTION_COMPLETED: "字段抽取完成",
        CaseStatus.RULE_CHECKING: "正在执行规则核对",
        CaseStatus.RULE_CHECK_COMPLETED: "规则核对完成",
        CaseStatus.RISK_ASSESSING: "正在进行风险评估",
        CaseStatus.PENDING_REVIEW: "等待人工复核",
        CaseStatus.UNDER_REVIEW: "人工复核中",
        CaseStatus.REVIEW_COMPLETED: "复核完成，等待终审",
        CaseStatus.APPROVED: "案件已通过审批",
        CaseStatus.REJECTED: "案件已拒绝",
        CaseStatus.SUPPLEMENT_REQUESTED: "需要补充材料",
        CaseStatus.WITHDRAWN: "案件已撤回",
        CaseStatus.CALLBACK_SENT: "结果已回传",
    }

    STAGE_ORDER = [
        CaseStatus.SUBMITTED,
        CaseStatus.OCR_PROCESSING,
        CaseStatus.OCR_COMPLETED,
        CaseStatus.EXTRACTING,
        CaseStatus.EXTRACTION_COMPLETED,
        CaseStatus.RULE_CHECKING,
        CaseStatus.RULE_CHECK_COMPLETED,
        CaseStatus.RISK_ASSESSING,
        CaseStatus.PENDING_REVIEW,
        CaseStatus.UNDER_REVIEW,
        CaseStatus.REVIEW_COMPLETED,
        CaseStatus.APPROVED,
    ]

    def __init__(self, db: Session):
        self.db = db

    async def submit_case(self, request: CaseSubmitRequest) -> ClaimCase:
        case_number = generate_case_number()
        case = ClaimCase(
            case_number=case_number,
            policy_number=request.policy_number,
            claimant_name=request.claimant_name,
            claimant_id_number=request.claimant_id_number,
            claimant_phone=request.claimant_phone,
            insured_name=request.insured_name,
            insured_id_number=request.insured_id_number,
            accident_date=request.accident_date,
            claim_amount=request.claim_amount,
            claim_type=request.claim_type,
            description=request.description,
            submitted_by=request.submitted_by,
            callback_url=request.callback_url,
            status=CaseStatus.SUBMITTED
        )
        self.db.add(case)
        self.db.commit()
        self.db.refresh(case)
        return case

    async def upload_material(
        self,
        case_id: int,
        file: UploadFile,
        material_type: MaterialType = MaterialType.OTHER
    ) -> ClaimMaterial:
        case = self.db.query(ClaimCase).filter(ClaimCase.id == case_id).first()
        if not case:
            raise ValueError(f"案件不存在: {case_id}")

        if not is_allowed_file(file.filename or ""):
            raise ValueError(f"不支持的文件类型")

        file_path, file_hash, file_size = await save_upload_file(file, case.case_number)

        existing_dup = None
        if file_hash:
            existing_dup = self.db.query(ClaimMaterial).filter(
                ClaimMaterial.case_id == case_id,
                ClaimMaterial.file_hash == file_hash
            ).first()

        cross_case_dup = None
        if file_hash and not existing_dup:
            cross_case_dup = self.db.query(ClaimMaterial).filter(
                ClaimMaterial.file_hash == file_hash,
                ClaimMaterial.case_id != case_id
            ).first()

        material = ClaimMaterial(
            case_id=case_id,
            material_type=material_type,
            file_name=file.filename,
            file_path=file_path,
            file_size=file_size,
            file_hash=file_hash,
            mime_type=file.content_type,
            is_duplicate=existing_dup is not None,
            duplicate_of_id=existing_dup.id if existing_dup else (cross_case_dup.id if cross_case_dup else None)
        )
        self.db.add(material)
        self.db.commit()
        self.db.refresh(material)
        return material

    async def process_case_pipeline(self, case_id: int) -> ClaimCase:
        case = self.db.query(ClaimCase).filter(ClaimCase.id == case_id).first()
        if not case:
            raise ValueError(f"案件不存在: {case_id}")

        ocr_service = OCRService(self.db)
        rule_service = RuleEngineService(self.db)
        risk_service = RiskAssessmentService(self.db)

        materials = self.db.query(ClaimMaterial).filter(
            ClaimMaterial.case_id == case_id,
            ClaimMaterial.is_duplicate == False
        ).all()

        case.status = CaseStatus.OCR_PROCESSING
        self.db.commit()

        for material in materials:
            await ocr_service.process_material(material)
            default_fields = ["name", "id_number", "amount", "date",
                              "policy_number", "invoice_number", "diagnosis"]
            ocr_service.extract_fields(material, default_fields)

        case.status = CaseStatus.EXTRACTION_COMPLETED
        self.db.commit()

        case.status = CaseStatus.RULE_CHECKING
        self.db.commit()
        rule_service.run_all_checks(case)

        case.status = CaseStatus.RISK_ASSESSING
        self.db.commit()
        risk_service.assess_risk(case)

        if case.status not in [CaseStatus.PENDING_REVIEW, CaseStatus.SUPPLEMENT_REQUESTED]:
            case.status = CaseStatus.REVIEW_COMPLETED

        case.updated_at = datetime.now()
        self.db.commit()
        self.db.refresh(case)
        return case

    def get_case(self, case_id: int) -> Optional[ClaimCase]:
        return self.db.query(ClaimCase).filter(ClaimCase.id == case_id).first()

    def get_case_by_number(self, case_number: str) -> Optional[ClaimCase]:
        return self.db.query(ClaimCase).filter(ClaimCase.case_number == case_number).first()

    def list_cases(
        self,
        status: Optional[CaseStatus] = None,
        risk_level: Optional[str] = None,
        claimant_name: Optional[str] = None,
        page: int = 1,
        page_size: int = 20
    ) -> Tuple[List[ClaimCase], int]:
        query = self.db.query(ClaimCase)
        if status:
            query = query.filter(ClaimCase.status == status)
        if risk_level:
            query = query.filter(ClaimCase.risk_level == risk_level)
        if claimant_name:
            query = query.filter(ClaimCase.claimant_name.contains(claimant_name))

        total = query.count()
        items = query.order_by(ClaimCase.submitted_at.desc()).offset(
            (page - 1) * page_size
        ).limit(page_size).all()
        return items, total

    def get_case_progress(self, case_id: int) -> Dict[str, Any]:
        case = self.get_case(case_id)
        if not case:
            raise ValueError(f"案件不存在: {case_id}")

        current_idx = self.STAGE_ORDER.index(case.status) if case.status in self.STAGE_ORDER else 0
        percentage = int((current_idx / max(len(self.STAGE_ORDER) - 1, 1)) * 100)

        history = []
        for i, stage in enumerate(self.STAGE_ORDER):
            if i <= current_idx:
                history.append({
                    "stage": stage.value,
                    "description": self.STATUS_DESCRIPTIONS.get(stage, stage.value),
                    "completed": True
                })
            else:
                history.append({
                    "stage": stage.value,
                    "description": self.STATUS_DESCRIPTIONS.get(stage, stage.value),
                    "completed": False
                })

        materials = self.db.query(ClaimMaterial).filter(ClaimMaterial.case_id == case_id).all()
        ocr_count = self.db.query(OcrResult).join(ClaimMaterial).filter(
            ClaimMaterial.case_id == case_id, OcrResult.processed == True
        ).count()
        rule_count = self.db.query(RuleCheck).filter(RuleCheck.case_id == case_id).count()
        risk_count = self.db.query(RiskFactor).filter(RiskFactor.case_id == case_id).count()

        return {
            "case_id": case.id,
            "case_number": case.case_number,
            "status": case.status,
            "status_description": self.STATUS_DESCRIPTIONS.get(case.status, case.status.value),
            "submitted_at": case.submitted_at,
            "current_stage": case.status.value,
            "stage_percentage": percentage,
            "estimated_completion": None,
            "history": history,
            "statistics": {
                "materials_uploaded": len(materials),
                "ocr_processed": ocr_count,
                "rules_checked": rule_count,
                "risk_factors": risk_count
            }
        }

    def assign_reviewer(self, case_id: int, request: AssignReviewerRequest) -> ClaimCase:
        case = self.get_case(case_id)
        if not case:
            raise ValueError(f"案件不存在: {case_id}")

        case.reviewer_id = request.reviewer_id
        case.reviewer_name = request.reviewer_name
        case.assigned_at = datetime.now()
        case.status = CaseStatus.UNDER_REVIEW
        case.updated_at = datetime.now()

        review = ManualReview(
            case_id=case_id,
            reviewer_id=request.reviewer_id,
            reviewer_name=request.reviewer_name,
            review_result=ReviewResult.ESCALATED,
            started_at=datetime.now()
        )
        self.db.add(review)
        self.db.commit()
        self.db.refresh(case)
        return case

    def submit_review(self, case_id: int, request: ReviewSubmitRequest) -> ManualReview:
        case = self.get_case(case_id)
        if not case:
            raise ValueError(f"案件不存在: {case_id}")

        active_review = self.db.query(ManualReview).filter(
            ManualReview.case_id == case_id,
            ManualReview.completed_at.is_(None)
        ).first()

        if not active_review:
            active_review = ManualReview(
                case_id=case_id,
                reviewer_id=request.reviewer_id,
                started_at=datetime.now()
            )
            self.db.add(active_review)

        active_review.reviewer_id = request.reviewer_id
        active_review.reviewer_name = request.reviewer_name
        active_review.review_result = request.review_result
        active_review.comments = request.comments
        active_review.decision_reason = request.decision_reason
        active_review.adjusted_amount = request.adjusted_amount
        active_review.completed_at = datetime.now()

        if request.review_result == ReviewResult.APPROVED:
            case.status = CaseStatus.APPROVED
            if request.adjusted_amount is not None:
                case.claim_amount = request.adjusted_amount
        elif request.review_result == ReviewResult.REJECTED:
            case.status = CaseStatus.REJECTED
        elif request.review_result == ReviewResult.SUPPLEMENT:
            case.status = CaseStatus.SUPPLEMENT_REQUESTED
        elif request.review_result == ReviewResult.ESCALATED:
            case.status = CaseStatus.PENDING_REVIEW

        case.updated_at = datetime.now()
        case.completed_at = datetime.now() if request.review_result in [ReviewResult.APPROVED, ReviewResult.REJECTED] else None

        self.db.commit()
        self.db.refresh(active_review)
        return active_review

    def get_reviews(self, case_id: int) -> List[ManualReview]:
        return self.db.query(ManualReview).filter(
            ManualReview.case_id == case_id
        ).order_by(ManualReview.completed_at.desc().nullslast()).all()

    def get_supplement_list(self, case_id: int) -> Dict[str, Any]:
        docs = self.db.query(MissingDocument).filter(
            MissingDocument.case_id == case_id
        ).order_by(
            MissingDocument.priority.desc(),
            MissingDocument.generated_at.desc()
        ).all()
        return {
            "case_id": case_id,
            "missing_documents": docs,
            "total_count": len(docs)
        }

    async def withdraw_case(self, case_id: int, reason: str, operator: Optional[str] = None) -> ClaimCase:
        case = self.get_case(case_id)
        if not case:
            raise ValueError(f"案件不存在: {case_id}")

        if case.status in [CaseStatus.APPROVED, CaseStatus.REJECTED, CaseStatus.CALLBACK_SENT]:
            review = ManualReview(
                case_id=case_id,
                reviewer_id=operator or "system",
                reviewer_name=operator or "系统撤回",
                review_result=ReviewResult.ESCALATED,
                comments=f"撤回重审，原因: {reason}",
                decision_reason=reason,
                started_at=datetime.now(),
                completed_at=datetime.now()
            )
            self.db.add(review)

        case.status = CaseStatus.SUBMITTED
        case.risk_level = "low"
        case.risk_score = 0.0
        case.reviewer_id = None
        case.reviewer_name = None
        case.assigned_at = None
        case.completed_at = None
        case.updated_at = datetime.now()

        self.db.query(RuleCheck).filter(RuleCheck.case_id == case_id).delete()
        self.db.query(RiskFactor).filter(RiskFactor.case_id == case_id).delete()
        self.db.query(MissingDocument).filter(MissingDocument.case_id == case_id).delete()

        self.db.commit()
        self.db.refresh(case)
        return case

    def generate_review_summary(self, case_id: int) -> Dict[str, Any]:
        case = self.get_case(case_id)
        if not case:
            raise ValueError(f"案件不存在: {case_id}")

        extractions = self.db.query(TextExtraction).join(ClaimMaterial).filter(
            ClaimMaterial.case_id == case_id
        ).all()

        seen_fields = {}
        for ext in extractions:
            if ext.field_name not in seen_fields or ext.confidence > seen_fields[ext.field_name]["confidence"]:
                seen_fields[ext.field_name] = {
                    "field_name": ext.field_name,
                    "field_value": ext.field_value,
                    "confidence": ext.confidence
                }
        extracted_fields = list(seen_fields.values())

        rule_results = self.db.query(RuleCheck).filter(RuleCheck.case_id == case_id).all()
        risk_factors = self.db.query(RiskFactor).filter(RiskFactor.case_id == case_id).all()
        missing_docs = self.db.query(MissingDocument).filter(MissingDocument.case_id == case_id).all()
        reviews = self.get_reviews(case_id)
        last_review = reviews[0] if reviews else None

        return {
            "case_number": case.case_number,
            "claimant_name": case.claimant_name,
            "claim_amount": case.claim_amount,
            "submitted_at": case.submitted_at,
            "status": case.status,
            "risk_level": case.risk_level,
            "risk_score": case.risk_score,
            "extracted_fields": extracted_fields,
            "rule_results": rule_results,
            "risk_factors": risk_factors,
            "missing_documents": missing_docs,
            "review_decision": last_review.review_result if last_review else None,
            "review_reason": last_review.decision_reason if last_review else None,
            "generated_at": datetime.now()
        }

    async def send_callback(self, case_id: int) -> Dict[str, Any]:
        case = self.get_case(case_id)
        if not case:
            raise ValueError(f"案件不存在: {case_id}")

        if not case.callback_url:
            raise ValueError("案件未设置回调地址")

        summary = self.generate_review_summary(case_id)

        payload = {
            "case_id": case.id,
            "case_number": case.case_number,
            "status": case.status.value,
            "risk_level": case.risk_level.value if case.risk_level else "low",
            "risk_score": case.risk_score,
            "summary": {
                "claimant_name": summary["claimant_name"],
                "claim_amount": summary["claim_amount"],
                "review_decision": summary["review_decision"].value if summary["review_decision"] else None,
                "review_reason": summary["review_reason"]
            },
            "timestamp": datetime.now().isoformat()
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    case.callback_url,
                    json=payload,
                    headers={"Content-Type": "application/json"}
                )
                case.callback_status = str(response.status_code)
                case.callback_response = response.text[:2000] if response.text else None
                case.status = CaseStatus.CALLBACK_SENT
                success = True
        except Exception as e:
            case.callback_status = "ERROR"
            case.callback_response = str(e)[:2000]
            success = False

        case.updated_at = datetime.now()
        self.db.commit()

        return {
            "success": success,
            "case_id": case_id,
            "callback_url": case.callback_url,
            "status": case.callback_status,
            "payload": payload
        }

    def mark_document_provided(self, case_id: int, doc_id: int) -> MissingDocument:
        doc = self.db.query(MissingDocument).filter(
            MissingDocument.id == doc_id,
            MissingDocument.case_id == case_id
        ).first()
        if not doc:
            raise ValueError(f"缺失文档不存在")

        doc.is_provided = True
        doc.provided_at = datetime.now()
        self.db.commit()
        self.db.refresh(doc)
        return doc
