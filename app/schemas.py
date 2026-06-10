from pydantic import BaseModel, Field, validator
from typing import Optional, List, Dict, Any
from datetime import datetime, date
from enum import Enum
import re


class CaseStatus(str, Enum):
    SUBMITTED = "submitted"
    OCR_PROCESSING = "ocr_processing"
    OCR_COMPLETED = "ocr_completed"
    EXTRACTING = "extracting"
    EXTRACTION_COMPLETED = "extraction_completed"
    RULE_CHECKING = "rule_checking"
    RULE_CHECK_COMPLETED = "rule_check_completed"
    RISK_ASSESSING = "risk_assessing"
    PENDING_REVIEW = "pending_review"
    UNDER_REVIEW = "under_review"
    REVIEW_COMPLETED = "review_completed"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPPLEMENT_REQUESTED = "supplement_requested"
    WITHDRAWN = "withdrawn"
    CALLBACK_SENT = "callback_sent"


class MaterialType(str, Enum):
    POLICY = "policy"
    INVOICE = "invoice"
    RECEIPT = "receipt"
    MEDICAL_RECORD = "medical_record"
    DISCHARGE_SUMMARY = "discharge_summary"
    PRESCRIPTION = "prescription"
    ID_CARD = "id_card"
    BANK_CARD = "bank_card"
    DEATH_CERTIFICATE = "death_certificate"
    ACCIDENT_PROOF = "accident_proof"
    OTHER = "other"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ReviewResult(str, Enum):
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPPLEMENT = "supplement"
    ESCALATED = "escalated"


class CaseSubmitRequest(BaseModel):
    policy_number: Optional[str] = Field(None, max_length=64, description="保单号")
    claimant_name: str = Field(..., min_length=2, max_length=128, description="申请人姓名")
    claimant_id_number: Optional[str] = Field(None, max_length=64, description="申请人身份证号")
    claimant_phone: Optional[str] = Field(None, max_length=32, description="申请人电话")
    insured_name: Optional[str] = Field(None, max_length=128, description="被保险人姓名")
    insured_id_number: Optional[str] = Field(None, max_length=64, description="被保险人身份证号")
    accident_date: Optional[date] = Field(None, description="事故日期")
    claim_amount: Optional[float] = Field(0.0, ge=0, description="申请理赔金额")
    claim_type: Optional[str] = Field(None, max_length=64, description="理赔类型")
    description: Optional[str] = Field(None, description="案件描述")
    submitted_by: Optional[str] = Field(None, max_length=128, description="提交人")
    callback_url: Optional[str] = Field(None, max_length=512, description="结果回传回调地址")

    @validator("claimant_id_number")
    def validate_id_number(cls, v):
        if v and not re.match(r"^\d{17}[\dXx]$", v):
            raise ValueError("身份证号格式不正确")
        return v

    @validator("claimant_phone")
    def validate_phone(cls, v):
        if v and not re.match(r"^1[3-9]\d{9}$", v):
            raise ValueError("手机号格式不正确")
        return v


class CaseResponse(BaseModel):
    id: int
    case_number: str
    policy_number: Optional[str]
    claimant_name: str
    claimant_id_number: Optional[str]
    insured_name: Optional[str]
    claim_amount: float
    status: CaseStatus
    risk_level: RiskLevel
    risk_score: float
    submitted_by: Optional[str]
    submitted_at: datetime
    updated_at: Optional[datetime]
    reviewer_name: Optional[str]

    class Config:
        from_attributes = True


class MaterialUploadResponse(BaseModel):
    id: int
    material_type: MaterialType
    file_name: str
    file_size: int
    is_duplicate: bool
    uploaded_at: datetime

    class Config:
        from_attributes = True


class OcrResultResponse(BaseModel):
    id: int
    material_id: int
    raw_text: Optional[str]
    confidence: float
    processed: bool
    error_message: Optional[str]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]

    class Config:
        from_attributes = True


class TextExtractionResponse(BaseModel):
    id: int
    material_id: int
    field_name: str
    field_value: Optional[str]
    confidence: float
    page_number: int
    extracted_at: datetime

    class Config:
        from_attributes = True


class ExtractedField(BaseModel):
    field_name: str
    field_value: Optional[str]
    confidence: float = 0.0


class TextExtractRequest(BaseModel):
    material_id: int
    fields: List[str] = Field(..., description="需要抽取的字段列表，如: ['name', 'id_number', 'amount', 'date']")


class RuleCheckResponse(BaseModel):
    id: int
    rule_code: str
    rule_name: str
    rule_category: Optional[str]
    passed: bool
    severity: str
    explanation: Optional[str]
    suggestion: Optional[str]
    checked_at: datetime

    class Config:
        from_attributes = True


class RiskFactorResponse(BaseModel):
    id: int
    factor_code: str
    factor_name: str
    description: Optional[str]
    score: float
    weight: float
    evidence: Optional[Dict[str, Any]]
    detected_at: datetime

    class Config:
        from_attributes = True


class RiskAssessmentResponse(BaseModel):
    case_id: int
    risk_level: RiskLevel
    risk_score: float
    factors: List[RiskFactorResponse]


class AssignReviewerRequest(BaseModel):
    reviewer_id: str = Field(..., max_length=64, description="复核人ID")
    reviewer_name: str = Field(..., max_length=128, description="复核人姓名")


class ReviewSubmitRequest(BaseModel):
    reviewer_id: str = Field(..., max_length=64)
    reviewer_name: Optional[str] = Field(None, max_length=128)
    review_result: ReviewResult
    comments: Optional[str] = None
    decision_reason: Optional[str] = Field(..., description="决策理由（可解释性）")
    adjusted_amount: Optional[float] = Field(None, ge=0)


class ManualReviewResponse(BaseModel):
    id: int
    case_id: int
    reviewer_id: str
    reviewer_name: Optional[str]
    review_result: ReviewResult
    comments: Optional[str]
    decision_reason: Optional[str]
    adjusted_amount: Optional[float]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]

    class Config:
        from_attributes = True


class MissingDocumentResponse(BaseModel):
    id: int
    document_type: MaterialType
    document_name: str
    reason: Optional[str]
    priority: str
    deadline_days: int
    is_provided: bool
    generated_at: datetime

    class Config:
        from_attributes = True


class SupplementListResponse(BaseModel):
    case_id: int
    missing_documents: List[MissingDocumentResponse]
    total_count: int


class CaseProgressResponse(BaseModel):
    case_id: int
    case_number: str
    status: CaseStatus
    status_description: str
    submitted_at: datetime
    current_stage: str
    stage_percentage: int
    estimated_completion: Optional[datetime]
    history: List[Dict[str, Any]]


class ReviewSummaryResponse(BaseModel):
    case_number: str
    claimant_name: str
    claim_amount: float
    submitted_at: datetime
    status: CaseStatus
    risk_level: RiskLevel
    risk_score: float
    extracted_fields: List[ExtractedField]
    rule_results: List[RuleCheckResponse]
    risk_factors: List[RiskFactorResponse]
    missing_documents: List[MissingDocumentResponse]
    review_decision: Optional[ReviewResult]
    review_reason: Optional[str]
    generated_at: datetime


class ApiCallLogResponse(BaseModel):
    id: int
    case_id: Optional[int]
    api_name: str
    endpoint: Optional[str]
    method: Optional[str]
    response_status: Optional[int]
    error_message: Optional[str]
    caller_id: Optional[str]
    started_at: datetime
    duration_ms: Optional[int]

    class Config:
        from_attributes = True


class CallbackRequest(BaseModel):
    case_id: int
    result: Dict[str, Any]
    status: CaseStatus


class WithdrawRequest(BaseModel):
    reason: str = Field(..., description="撤回理由")
    operator: Optional[str] = Field(None, description="操作人")


class PaginatedResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[Any]
