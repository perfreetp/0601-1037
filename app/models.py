from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Text, Boolean,
    ForeignKey, JSON, Enum as SAEnum, Date
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import enum
from app.database import Base


class CaseStatus(str, enum.Enum):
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


class MaterialType(str, enum.Enum):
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


class RiskLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ReviewResult(str, enum.Enum):
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPPLEMENT = "supplement"
    ESCALATED = "escalated"


class ClaimCase(Base):
    __tablename__ = "claim_cases"

    id = Column(Integer, primary_key=True, index=True)
    case_number = Column(String(64), unique=True, index=True, nullable=False)
    policy_number = Column(String(64), index=True)
    claimant_name = Column(String(128))
    claimant_id_number = Column(String(64), index=True)
    claimant_phone = Column(String(32))
    insured_name = Column(String(128))
    insured_id_number = Column(String(64), index=True)
    accident_date = Column(Date)
    claim_amount = Column(Float, default=0.0)
    claim_type = Column(String(64))
    description = Column(Text)

    status = Column(SAEnum(CaseStatus), default=CaseStatus.SUBMITTED, index=True)
    risk_level = Column(SAEnum(RiskLevel), default=RiskLevel.LOW)
    risk_score = Column(Float, default=0.0)

    submitted_by = Column(String(128))
    submitted_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    completed_at = Column(DateTime(timezone=True))

    reviewer_id = Column(String(64))
    reviewer_name = Column(String(128))
    assigned_at = Column(DateTime(timezone=True))

    callback_url = Column(String(512))
    callback_status = Column(String(32))
    callback_response = Column(Text)

    materials = relationship("ClaimMaterial", back_populates="case", cascade="all, delete-orphan")
    rule_checks = relationship("RuleCheck", back_populates="case", cascade="all, delete-orphan")
    risk_factors = relationship("RiskFactor", back_populates="case", cascade="all, delete-orphan")
    reviews = relationship("ManualReview", back_populates="case", cascade="all, delete-orphan")
    missing_docs = relationship("MissingDocument", back_populates="case", cascade="all, delete-orphan")
    call_logs = relationship("ApiCallLog", back_populates="case")


class ClaimMaterial(Base):
    __tablename__ = "claim_materials"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("claim_cases.id"), nullable=False)

    material_type = Column(SAEnum(MaterialType), default=MaterialType.OTHER)
    file_name = Column(String(256), nullable=False)
    file_path = Column(String(512), nullable=False)
    file_size = Column(Integer)
    file_hash = Column(String(128), index=True)
    mime_type = Column(String(64))

    is_duplicate = Column(Boolean, default=False)
    duplicate_of_id = Column(Integer, ForeignKey("claim_materials.id"))

    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())

    case = relationship("ClaimCase", back_populates="materials")
    ocr_results = relationship("OcrResult", back_populates="material", cascade="all, delete-orphan")
    extractions = relationship("TextExtraction", back_populates="material", cascade="all, delete-orphan")


class OcrResult(Base):
    __tablename__ = "ocr_results"

    id = Column(Integer, primary_key=True, index=True)
    material_id = Column(Integer, ForeignKey("claim_materials.id"), nullable=False)

    raw_text = Column(Text)
    confidence = Column(Float, default=0.0)
    processed = Column(Boolean, default=False)
    error_message = Column(Text)

    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))

    material = relationship("ClaimMaterial", back_populates="ocr_results")


class TextExtraction(Base):
    __tablename__ = "text_extractions"

    id = Column(Integer, primary_key=True, index=True)
    material_id = Column(Integer, ForeignKey("claim_materials.id"), nullable=False)

    field_name = Column(String(64), nullable=False)
    field_value = Column(Text)
    confidence = Column(Float, default=0.0)
    page_number = Column(Integer, default=1)
    bounding_box = Column(JSON)

    extracted_at = Column(DateTime(timezone=True), server_default=func.now())

    material = relationship("ClaimMaterial", back_populates="extractions")


class RuleCheck(Base):
    __tablename__ = "rule_checks"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("claim_cases.id"), nullable=False)

    rule_code = Column(String(64), nullable=False)
    rule_name = Column(String(256), nullable=False)
    rule_category = Column(String(64))

    passed = Column(Boolean, nullable=False)
    severity = Column(String(32), default="warning")
    explanation = Column(Text)
    suggestion = Column(Text)

    checked_at = Column(DateTime(timezone=True), server_default=func.now())

    case = relationship("ClaimCase", back_populates="rule_checks")


class RiskFactor(Base):
    __tablename__ = "risk_factors"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("claim_cases.id"), nullable=False)

    factor_code = Column(String(64), nullable=False)
    factor_name = Column(String(256), nullable=False)
    description = Column(Text)
    score = Column(Float, default=0.0)
    weight = Column(Float, default=1.0)
    evidence = Column(JSON)

    detected_at = Column(DateTime(timezone=True), server_default=func.now())

    case = relationship("ClaimCase", back_populates="risk_factors")


class ManualReview(Base):
    __tablename__ = "manual_reviews"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("claim_cases.id"), nullable=False)

    reviewer_id = Column(String(64), nullable=False)
    reviewer_name = Column(String(128))
    review_result = Column(SAEnum(ReviewResult), nullable=False)

    comments = Column(Text)
    decision_reason = Column(Text)
    adjusted_amount = Column(Float)

    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))

    case = relationship("ClaimCase", back_populates="reviews")


class MissingDocument(Base):
    __tablename__ = "missing_documents"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("claim_cases.id"), nullable=False)

    document_type = Column(SAEnum(MaterialType), nullable=False)
    document_name = Column(String(256), nullable=False)
    reason = Column(Text)
    priority = Column(String(32), default="normal")
    deadline_days = Column(Integer, default=7)

    is_provided = Column(Boolean, default=False)
    provided_at = Column(DateTime(timezone=True))

    generated_at = Column(DateTime(timezone=True), server_default=func.now())

    case = relationship("ClaimCase", back_populates="missing_docs")


class ApiCallLog(Base):
    __tablename__ = "api_call_logs"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(Integer, ForeignKey("claim_cases.id"))

    api_name = Column(String(128), nullable=False, index=True)
    endpoint = Column(String(512))
    method = Column(String(16))
    request_params = Column(JSON)
    request_body = Column(Text)
    response_status = Column(Integer)
    response_body = Column(Text)
    error_message = Column(Text)

    caller_ip = Column(String(64))
    caller_id = Column(String(128))

    started_at = Column(DateTime(timezone=True), server_default=func.now())
    duration_ms = Column(Integer)

    case = relationship("ClaimCase", back_populates="call_logs")
