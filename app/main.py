from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from contextlib import asynccontextmanager
from datetime import datetime

from app.config import settings
from app.database import engine, Base
from app.api.routes import router as api_router
from app.services.log_service import LoggingMiddleware
from app.utils.file_utils import ensure_upload_dir
from sqlalchemy import text


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_upload_dir()

    if "sqlite" in settings.DATABASE_URL:
        with engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL;"))
            conn.execute(text("PRAGMA synchronous=NORMAL;"))
            conn.execute(text("PRAGMA busy_timeout=30000;"))
            conn.commit()

    yield


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="""
## 保险理赔AI初审平台后端服务

为保险理赔系统提供材料初审能力，对外提供以下八类核心接口：

### 📋 1. 案件提交接口
- **POST** `/api/v1/cases` - 提交新的理赔案件
- **GET** `/api/v1/cases` - 分页查询案件列表
- **GET** `/api/v1/cases/{case_id}` - 查询案件详情

### 📷 2. 图片识别接口（OCR）
- **POST** `/api/v1/cases/{case_id}/ocr` - 执行OCR识别
- **GET** `/api/v1/cases/{case_id}/ocr` - 获取识别结果
- **POST** `/api/v1/cases/{case_id}/materials` - 上传保单/票据材料

### 📝 3. 文本抽取接口
- **POST** `/api/v1/cases/{case_id}/extract` - 抽取关键字段（姓名/证件/金额/日期）
- **GET** `/api/v1/cases/{case_id}/extract` - 获取抽取结果

### ✅ 4. 规则核对接口
- **POST** `/api/v1/cases/{case_id}/rules` - 执行12项规则核对
- **GET** `/api/v1/cases/{case_id}/rules` - 获取规则结果

### ⚠️ 5. 风险提示接口
- **POST** `/api/v1/cases/{case_id}/risk` - 执行10项风险评估
- **GET** `/api/v1/cases/{case_id}/risk` - 获取风险结果

### 👨‍⚖️ 6. 人工复核接口
- **POST** `/api/v1/cases/{case_id}/reviewer` - 分派复核人
- **POST** `/api/v1/cases/{case_id}/review` - 提交复核意见（可解释理由）
- **GET** `/api/v1/cases/{case_id}/reviews` - 获取复核记录

### 📊 7. 进度查询接口
- **GET** `/api/v1/cases/{case_id}/progress` - 查询处理进度
- **GET** `/api/v1/cases/{case_id}/supplements` - 补件清单
- **GET** `/api/v1/cases/{case_id}/summary` - 审查摘要

### 📤 8. 结果回传接口
- **POST** `/api/v1/cases/{case_id}/callback` - 触发结果回调
- **POST** `/api/v1/cases/{case_id}/withdraw` - 撤回重审

### 🔧 辅助接口
- **POST** `/api/v1/cases/{case_id}/process` - 一键完整处理流程
- **GET** `/api/v1/logs` - 调用记录查询
- **GET** `/api/v1/logs/statistics/summary` - 调用统计
- **GET** `/health` - 健康检查
    """,
    lifespan=lifespan
)

app.add_middleware(LoggingMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-Process-Time"]
)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": exc.status_code,
            "message": str(exc.detail) if isinstance(exc.detail, (str, int)) else "请求处理失败",
            "details": exc.detail if not isinstance(exc.detail, (str, int)) else None,
            "timestamp": datetime.now().isoformat(),
            "path": request.url.path
        }
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = []
    for err in exc.errors():
        loc = " -> ".join(str(x) for x in err.get("loc", []))
        errors.append({
            "field": loc,
            "message": err.get("msg", "验证失败"),
            "type": err.get("type", "unknown")
        })

    return JSONResponse(
        status_code=422,
        content={
            "code": 422,
            "message": "请求参数验证失败",
            "errors": errors,
            "timestamp": datetime.now().isoformat(),
            "path": request.url.path
        }
    )


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    return JSONResponse(
        status_code=400,
        content={
            "code": 400,
            "message": str(exc),
            "timestamp": datetime.now().isoformat(),
            "path": request.url.path
        }
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={
            "code": 500,
            "message": "服务器内部错误",
            "error_type": type(exc).__name__,
            "error_detail": str(exc) if settings.DEBUG else None,
            "timestamp": datetime.now().isoformat(),
            "path": request.url.path
        }
    )


app.include_router(api_router)


@app.get("/", tags=["根路径"])
async def root():
    return {
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "docs": "/docs",
        "redoc": "/redoc",
        "health": "/health",
        "timestamp": datetime.now().isoformat()
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.DEBUG,
        log_level="info"
    )
