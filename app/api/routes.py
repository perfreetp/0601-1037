from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query, BackgroundTasks
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime, date

from app.database import get_db
from app.models import CaseStatus, MaterialType, RiskLevel
from app.schemas import (
    CaseSubmitRequest, CaseResponse, MaterialUploadResponse,
    OcrResultResponse, TextExtractionResponse, TextExtractRequest,
    RuleCheckResponse, RiskAssessmentResponse, AssignReviewerRequest,
    ReviewSubmitRequest, ManualReviewResponse, SupplementListResponse,
    CaseProgressResponse, ReviewSummaryResponse, CallbackRequest,
    WithdrawRequest, MissingDocumentResponse, ApiCallLogResponse,
    ExtractedField
)
from app.services.case_service import CaseService
from app.services.ocr_service import OCRService
from app.services.rule_engine import RuleEngineService
from app.services.risk_service import RiskAssessmentService
from app.services.log_service import ApiLogService

router = APIRouter(prefix="/api/v1", tags=["保险理赔AI初审平台"])


def get_case_service(db: Session = Depends(get_db)):
    return CaseService(db)


def get_ocr_service(db: Session = Depends(get_db)):
    return OCRService(db)


def get_rule_service(db: Session = Depends(get_db)):
    return RuleEngineService(db)


def get_risk_service(db: Session = Depends(get_db)):
    return RiskAssessmentService(db)


def get_log_service(db: Session = Depends(get_db)):
    return ApiLogService(db)


@router.post("/cases", response_model=CaseResponse, summary="案件提交", description="提交新的保险理赔案件")
async def submit_case(
    request: CaseSubmitRequest,
    service: CaseService = Depends(get_case_service)
):
    try:
        case = await service.submit_case(request)
        return case
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/cases", response_model=dict, summary="案件列表查询", description="分页查询案件列表")
async def list_cases(
    status: Optional[CaseStatus] = Query(None, description="案件状态过滤"),
    risk_level: Optional[RiskLevel] = Query(None, description="风险等级过滤"),
    claimant_name: Optional[str] = Query(None, description="申请人姓名模糊搜索"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    service: CaseService = Depends(get_case_service)
):
    items, total = service.list_cases(status, risk_level, claimant_name, page, page_size)
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [CaseResponse.model_validate(i) for i in items]
    }


@router.get("/cases/{case_id}", response_model=CaseResponse, summary="案件详情查询")
async def get_case(
    case_id: int,
    service: CaseService = Depends(get_case_service)
):
    case = service.get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")
    return case


@router.post("/cases/{case_id}/materials", response_model=MaterialUploadResponse, summary="上传理赔材料", description="上传保单、票据、病历等材料")
async def upload_material(
    case_id: int,
    file: UploadFile = File(..., description="上传的文件"),
    material_type: MaterialType = Form(MaterialType.OTHER, description="材料类型"),
    service: CaseService = Depends(get_case_service)
):
    try:
        material = await service.upload_material(case_id, file, material_type)
        return material
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/cases/{case_id}/materials", response_model=List[MaterialUploadResponse], summary="获取材料列表")
async def list_materials(
    case_id: int,
    db: Session = Depends(get_db)
):
    from app.models import ClaimMaterial
    materials = db.query(ClaimMaterial).filter(ClaimMaterial.case_id == case_id).all()
    return materials


@router.post("/cases/{case_id}/ocr", response_model=List[OcrResultResponse], summary="图片识别（OCR）", description="对案件材料执行OCR图片识别")
async def run_ocr(
    case_id: int,
    service: CaseService = Depends(get_case_service),
    ocr_service: OCRService = Depends(get_ocr_service),
    db: Session = Depends(get_db)
):
    case = service.get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")

    from app.models import ClaimMaterial, OcrResult
    materials = db.query(ClaimMaterial).filter(
        ClaimMaterial.case_id == case_id,
        ClaimMaterial.is_duplicate == False
    ).all()

    results = []
    case.status = CaseStatus.OCR_PROCESSING
    db.commit()

    for material in materials:
        existing = db.query(OcrResult).filter(
            OcrResult.material_id == material.id, OcrResult.processed == True
        ).first()
        if existing:
            results.append(existing)
            continue
        result = await ocr_service.process_material(material)
        results.append(result)

    case.status = CaseStatus.OCR_COMPLETED
    case.updated_at = datetime.now()
    db.commit()

    return results


@router.get("/cases/{case_id}/ocr", response_model=List[OcrResultResponse], summary="获取OCR识别结果")
async def get_ocr_results(
    case_id: int,
    db: Session = Depends(get_db)
):
    from app.models import OcrResult, ClaimMaterial
    results = db.query(OcrResult).join(ClaimMaterial).filter(
        ClaimMaterial.case_id == case_id
    ).all()
    return results


@router.post("/cases/{case_id}/extract", response_model=List[TextExtractionResponse], summary="文本抽取", description="从识别结果中抽取关键字段（姓名、证件号、金额、日期等）")
async def extract_text(
    case_id: int,
    request: Optional[TextExtractRequest] = None,
    service: CaseService = Depends(get_case_service),
    ocr_service: OCRService = Depends(get_ocr_service),
    db: Session = Depends(get_db)
):
    case = service.get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")

    from app.models import ClaimMaterial
    materials = db.query(ClaimMaterial).filter(
        ClaimMaterial.case_id == case_id, ClaimMaterial.is_duplicate == False
    ).all()

    if not materials:
        raise HTTPException(status_code=400, detail="案件无材料可供抽取")

    case.status = CaseStatus.EXTRACTING
    db.commit()

    default_fields = ["name", "id_number", "amount", "date", "policy_number", "invoice_number", "diagnosis"]
    fields = request.fields if request and request.fields else default_fields

    all_results = []
    for material in materials:
        results = ocr_service.extract_fields(material, fields)
        all_results.extend(results)

    case.status = CaseStatus.EXTRACTION_COMPLETED
    case.updated_at = datetime.now()
    db.commit()

    return all_results


@router.get("/cases/{case_id}/extract", response_model=List[TextExtractionResponse], summary="获取文本抽取结果")
async def get_extraction_results(
    case_id: int,
    db: Session = Depends(get_db)
):
    from app.models import TextExtraction, ClaimMaterial
    results = db.query(TextExtraction).join(ClaimMaterial).filter(
        ClaimMaterial.case_id == case_id
    ).all()
    return results


@router.post("/cases/{case_id}/rules", response_model=List[RuleCheckResponse], summary="规则核对", description="执行12项规则核对（完整性、一致性、逻辑性、防欺诈）")
async def run_rule_check(
    case_id: int,
    service: CaseService = Depends(get_case_service),
    rule_service: RuleEngineService = Depends(get_rule_service),
    db: Session = Depends(get_db)
):
    case = service.get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")

    case.status = CaseStatus.RULE_CHECKING
    db.commit()

    results = rule_service.run_all_checks(case)
    case.updated_at = datetime.now()
    db.commit()

    return results


@router.get("/cases/{case_id}/rules", response_model=List[RuleCheckResponse], summary="获取规则核对结果")
async def get_rule_results(
    case_id: int,
    rule_service: RuleEngineService = Depends(get_rule_service)
):
    return rule_service.get_rule_results(case_id)


@router.post("/cases/{case_id}/risk", response_model=RiskAssessmentResponse, summary="风险评估", description="执行10项风险因素检测并标记高风险案件")
async def run_risk_assessment(
    case_id: int,
    service: CaseService = Depends(get_case_service),
    risk_service: RiskAssessmentService = Depends(get_risk_service),
    db: Session = Depends(get_db)
):
    case = service.get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")

    case.status = CaseStatus.RISK_ASSESSING
    db.commit()

    result = risk_service.assess_risk(case)
    case.updated_at = datetime.now()
    db.commit()

    return result


@router.get("/cases/{case_id}/risk", response_model=RiskAssessmentResponse, summary="获取风险评估结果")
async def get_risk_results(
    case_id: int,
    risk_service: RiskAssessmentService = Depends(get_risk_service)
):
    return risk_service.get_risk_assessment(case_id)


@router.post("/cases/{case_id}/process", response_model=CaseResponse, summary="一键完整处理流程", description="依次执行OCR识别→文本抽取→规则核对→风险评估")
async def process_full_pipeline(
    case_id: int,
    background_tasks: BackgroundTasks,
    service: CaseService = Depends(get_case_service)
):
    case = service.get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案件不存在")

    processed = await service.process_case_pipeline(case_id)
    return processed


@router.get("/cases/{case_id}/progress", response_model=CaseProgressResponse, summary="进度查询", description="查询案件处理进度和阶段")
async def get_case_progress(
    case_id: int,
    service: CaseService = Depends(get_case_service)
):
    try:
        return service.get_case_progress(case_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/cases/{case_id}/reviewer", response_model=CaseResponse, summary="分派复核人", description="为高风险或需人工介入的案件指派复核人")
async def assign_reviewer(
    case_id: int,
    request: AssignReviewerRequest,
    service: CaseService = Depends(get_case_service)
):
    try:
        return service.assign_reviewer(case_id, request)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/cases/{case_id}/review", response_model=ManualReviewResponse, summary="提交复核意见", description="人工复核并给出审批意见，必须包含可解释理由")
async def submit_review(
    case_id: int,
    request: ReviewSubmitRequest,
    service: CaseService = Depends(get_case_service)
):
    try:
        return service.submit_review(case_id, request)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/cases/{case_id}/reviews", response_model=List[ManualReviewResponse], summary="获取复核记录")
async def get_reviews(
    case_id: int,
    service: CaseService = Depends(get_case_service)
):
    return service.get_reviews(case_id)


@router.get("/cases/{case_id}/supplements", response_model=SupplementListResponse, summary="生成补件清单", description="根据规则核对结果生成缺失材料清单")
async def get_supplement_list(
    case_id: int,
    service: CaseService = Depends(get_case_service)
):
    return service.get_supplement_list(case_id)


@router.patch("/cases/{case_id}/supplements/{doc_id}", response_model=MissingDocumentResponse, summary="标记补件已提供")
async def mark_document_provided(
    case_id: int,
    doc_id: int,
    service: CaseService = Depends(get_case_service)
):
    try:
        return service.mark_document_provided(case_id, doc_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/cases/{case_id}/withdraw", response_model=CaseResponse, summary="撤回重审", description="撤回已处理案件并重新进入审核流程")
async def withdraw_case(
    case_id: int,
    request: WithdrawRequest,
    service: CaseService = Depends(get_case_service)
):
    try:
        return await service.withdraw_case(case_id, request.reason, request.operator)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/cases/{case_id}/summary", response_model=ReviewSummaryResponse, summary="导出审查摘要", description="生成包含抽取字段、规则结果、风险因素、复核决策的完整审查摘要")
async def get_review_summary(
    case_id: int,
    service: CaseService = Depends(get_case_service)
):
    try:
        return service.generate_review_summary(case_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/cases/{case_id}/callback", response_model=dict, summary="触发结果回传", description="将案件处理结果回调到提交时指定的URL")
async def trigger_callback(
    case_id: int,
    service: CaseService = Depends(get_case_service)
):
    try:
        return await service.send_callback(case_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/logs", response_model=dict, summary="查询调用记录", description="分页查询API调用日志")
async def list_api_logs(
    api_name: Optional[str] = Query(None, description="API名称过滤"),
    case_id: Optional[int] = Query(None, description="关联案件ID"),
    caller_id: Optional[str] = Query(None, description="调用方ID"),
    has_error: Optional[bool] = Query(None, description="是否仅查错误"),
    start_time: Optional[datetime] = Query(None, description="开始时间"),
    end_time: Optional[datetime] = Query(None, description="结束时间"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    log_service: ApiLogService = Depends(get_log_service)
):
    logs, total = log_service.query_logs(
        api_name, case_id, caller_id, has_error, start_time, end_time, page, page_size
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [ApiCallLogResponse.model_validate(l) for l in logs]
    }


@router.get("/logs/{log_id}", response_model=ApiCallLogResponse, summary="获取调用记录详情")
async def get_log_detail(
    log_id: int,
    log_service: ApiLogService = Depends(get_log_service)
):
    log = log_service.get_log_detail(log_id)
    if not log:
        raise HTTPException(status_code=404, detail="日志不存在")
    return log


@router.get("/logs/statistics/summary", response_model=dict, summary="调用记录统计")
async def get_log_statistics(
    start_time: Optional[datetime] = Query(None, description="开始时间，默认7天前"),
    end_time: Optional[datetime] = Query(None, description="结束时间，默认现在"),
    log_service: ApiLogService = Depends(get_log_service)
):
    from datetime import timedelta
    if not start_time:
        start_time = datetime.now() - timedelta(days=7)
    if not end_time:
        end_time = datetime.now()
    return log_service.get_statistics(start_time, end_time)


@router.get("/health", summary="健康检查")
async def health_check():
    return {
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "service": "保险理赔AI初审平台"
    }
