import json
import time
from typing import Optional, Dict, Any, List, Tuple
from datetime import datetime
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from app.models import ApiCallLog, ClaimCase
from app.database import SessionLocal
from app.config import settings


class ApiLogService:
    def __init__(self, db: Session):
        self.db = db

    def log_call(
        self,
        api_name: str,
        endpoint: str,
        method: str,
        request_params: Optional[Dict[str, Any]] = None,
        request_body: Optional[str] = None,
        response_status: Optional[int] = None,
        response_body: Optional[str] = None,
        error_message: Optional[str] = None,
        caller_ip: Optional[str] = None,
        caller_id: Optional[str] = None,
        case_id: Optional[int] = None,
        duration_ms: Optional[int] = None,
    ) -> ApiCallLog:
        log = ApiCallLog(
            case_id=case_id,
            api_name=api_name,
            endpoint=endpoint,
            method=method,
            request_params=request_params,
            request_body=request_body[:4000] if request_body else None,
            response_status=response_status,
            response_body=response_body[:4000] if response_body else None,
            error_message=error_message[:1000] if error_message else None,
            caller_ip=caller_ip,
            caller_id=caller_id,
            duration_ms=duration_ms
        )
        self.db.add(log)
        self.db.commit()
        self.db.refresh(log)
        return log

    def query_logs(
        self,
        api_name: Optional[str] = None,
        case_id: Optional[int] = None,
        caller_id: Optional[str] = None,
        has_error: Optional[bool] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        page: int = 1,
        page_size: int = 50
    ) -> Tuple[List[ApiCallLog], int]:
        query = self.db.query(ApiCallLog)

        if api_name:
            query = query.filter(ApiCallLog.api_name.contains(api_name))
        if case_id:
            query = query.filter(ApiCallLog.case_id == case_id)
        if caller_id:
            query = query.filter(ApiCallLog.caller_id == caller_id)
        if has_error is not None:
            if has_error:
                query = query.filter(
                    (ApiCallLog.error_message.isnot(None)) |
                    (ApiCallLog.response_status >= 400)
                )
            else:
                query = query.filter(
                    ApiCallLog.error_message.is_(None),
                    ApiCallLog.response_status < 400
                )
        if start_time:
            query = query.filter(ApiCallLog.started_at >= start_time)
        if end_time:
            query = query.filter(ApiCallLog.started_at <= end_time)

        total = query.count()
        logs = query.order_by(ApiCallLog.started_at.desc()).offset(
            (page - 1) * page_size
        ).limit(page_size).all()
        return logs, total

    def get_log_detail(self, log_id: int) -> Optional[ApiCallLog]:
        return self.db.query(ApiCallLog).filter(ApiCallLog.id == log_id).first()

    def get_statistics(self, start_time: datetime, end_time: datetime) -> Dict[str, Any]:
        logs = self.db.query(ApiCallLog).filter(
            ApiCallLog.started_at >= start_time,
            ApiCallLog.started_at <= end_time
        ).all()

        total_calls = len(logs)
        error_calls = sum(1 for l in logs if l.error_message or (l.response_status and l.response_status >= 400))
        avg_duration = sum(l.duration_ms or 0 for l in logs) / total_calls if total_calls else 0

        api_counts: Dict[str, int] = {}
        for l in logs:
            api_counts[l.api_name] = api_counts.get(l.api_name, 0) + 1

        top_apis = sorted(api_counts.items(), key=lambda x: x[1], reverse=True)[:10]

        return {
            "start_time": start_time,
            "end_time": end_time,
            "total_calls": total_calls,
            "success_calls": total_calls - error_calls,
            "error_calls": error_calls,
            "success_rate": round((total_calls - error_calls) / total_calls * 100, 2) if total_calls else 0,
            "avg_duration_ms": round(avg_duration, 2),
            "top_apis": [{"api_name": k, "count": v} for k, v in top_apis]
        }


class LoggingMiddleware(BaseHTTPMiddleware):
    SKIP_PATHS = {"/docs", "/redoc", "/openapi.json", "/health", "/favicon.ico"}
    SKIP_METHODS = {"OPTIONS"}

    API_NAME_MAP = {
        ("POST", "/api/v1/cases"): "提交案件",
        ("GET", "/api/v1/cases"): "查询案件列表",
        ("GET", r"/api/v1/cases/\d+"): "查询案件详情",
        ("POST", r"/api/v1/cases/\d+/materials"): "上传材料",
        ("GET", r"/api/v1/cases/\d+/materials"): "获取材料列表",
        ("POST", r"/api/v1/cases/\d+/ocr"): "OCR图片识别",
        ("POST", r"/api/v1/cases/\d+/extract"): "文本抽取",
        ("POST", r"/api/v1/cases/\d+/rules"): "执行规则核对",
        ("GET", r"/api/v1/cases/\d+/rules"): "获取规则核对结果",
        ("POST", r"/api/v1/cases/\d+/risk"): "执行风险评估",
        ("GET", r"/api/v1/cases/\d+/risk"): "获取风险评估结果",
        ("POST", r"/api/v1/cases/\d+/process"): "执行完整处理流程",
        ("GET", r"/api/v1/cases/\d+/progress"): "查询案件进度",
        ("POST", r"/api/v1/cases/\d+/reviewer"): "分派复核人",
        ("POST", r"/api/v1/cases/\d+/review"): "提交复核意见",
        ("GET", r"/api/v1/cases/\d+/reviews"): "获取复核记录",
        ("GET", r"/api/v1/cases/\d+/supplements"): "获取补件清单",
        ("POST", r"/api/v1/cases/\d+/withdraw"): "撤回重审",
        ("GET", r"/api/v1/cases/\d+/summary"): "导出审查摘要",
        ("POST", r"/api/v1/cases/\d+/callback"): "触发结果回传",
        ("GET", "/api/v1/logs"): "查询调用日志",
        ("GET", r"/api/v1/logs/\d+"): "获取日志详情",
        ("GET", "/api/v1/logs/statistics"): "获取日志统计",
    }

    async def dispatch(self, request: Request, call_next):
        if request.url.path in self.SKIP_PATHS or request.method in self.SKIP_METHODS:
            return await call_next(request)

        start_time = time.time()
        log_data = {}

        try:
            request_params = dict(request.query_params) if request.query_params else None

            body_bytes = await request.body()
            request_body = None
            if body_bytes:
                try:
                    request_body = body_bytes.decode("utf-8")
                    if "multipart/form-data" in (request.headers.get("content-type") or ""):
                        request_body = "[multipart/form-data omitted]"
                    elif len(request_body) > 4000:
                        request_body = request_body[:4000] + "...[truncated]"
                except Exception:
                    request_body = "[binary data omitted]"

            api_name = self._get_api_name(request.method, request.url.path)
            case_id = self._extract_case_id(request.url.path)

            log_data = {
                "api_name": api_name,
                "endpoint": request.url.path,
                "method": request.method,
                "request_params": request_params,
                "request_body": request_body,
                "caller_ip": self._get_client_ip(request),
                "caller_id": request.headers.get("X-Caller-Id"),
                "case_id": case_id
            }

            response = await call_next(request)

            response_body = None
            if response.media_type and "application/json" in response.media_type:
                try:
                    body_chunks = []
                    async for chunk in response.body_iterator:
                        if isinstance(chunk, bytes):
                            body_chunks.append(chunk.decode("utf-8", errors="replace"))
                        else:
                            body_chunks.append(chunk)
                    response_body = "".join(body_chunks)
                    if len(response_body) > 4000:
                        response_body = response_body[:4000] + "...[truncated]"

                    from starlette.responses import StreamingResponse
                    response = StreamingResponse(
                        iter([response_body.encode("utf-8") if response_body else b""]),
                        status_code=response.status_code,
                        headers=dict(response.headers),
                        media_type=response.media_type
                    )
                except Exception:
                    pass

            duration_ms = int((time.time() - start_time) * 1000)
            log_data["response_status"] = response.status_code
            log_data["response_body"] = response_body
            log_data["duration_ms"] = duration_ms

            self._write_log(log_data)
            return response

        except Exception as e:
            duration_ms = int((time.time() - start_time) * 1000)
            log_data["error_message"] = str(e)[:1000]
            log_data["duration_ms"] = duration_ms
            self._write_log(log_data)
            raise

    def _write_log(self, log_data: dict):
        try:
            db = SessionLocal()
            try:
                log_entry = ApiCallLog(**{k: v for k, v in log_data.items() if v is not None})
                db.add(log_entry)
                db.commit()
            finally:
                db.close()
        except Exception:
            pass

    def _get_api_name(self, method: str, path: str) -> str:
        import re
        for (m, pattern), name in self.API_NAME_MAP.items():
            if m == method and re.fullmatch(pattern, path):
                return name
        return f"{method} {path}"

    def _extract_case_id(self, path: str) -> Optional[int]:
        import re
        match = re.search(r"/cases/(\d+)", path)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                return None
        return None

    def _get_client_ip(self, request: Request) -> str:
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[0].strip()
        real_ip = request.headers.get("X-Real-IP")
        if real_ip:
            return real_ip
        try:
            return request.client.host if request.client else "unknown"
        except Exception:
            return "unknown"
