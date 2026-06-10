import os
import hashlib
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple
from fastapi import UploadFile
from app.config import settings


def ensure_upload_dir():
    upload_dir = Path(settings.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)
    for subdir in ["cases", "ocr", "exports"]:
        (upload_dir / subdir).mkdir(parents=True, exist_ok=True)
    return upload_dir


def generate_case_number() -> str:
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    random_str = uuid.uuid4().hex[:8].upper()
    return f"CL{timestamp}{random_str}"


async def save_upload_file(file: UploadFile, case_number: str) -> Tuple[str, str, int]:
    upload_dir = ensure_upload_dir()
    case_dir = upload_dir / "cases" / case_number
    case_dir.mkdir(parents=True, exist_ok=True)

    file_ext = Path(file.filename).suffix.lower().lstrip(".") if file.filename else "bin"
    unique_name = f"{uuid.uuid4().hex}.{file_ext}"
    file_path = case_dir / unique_name

    content = await file.read()
    file_size = len(content)
    file_hash = hashlib.md5(content).hexdigest()

    with open(file_path, "wb") as f:
        f.write(content)

    return str(file_path), file_hash, file_size


def get_file_extension(filename: str) -> str:
    return Path(filename).suffix.lower().lstrip(".")


def is_allowed_file(filename: str) -> bool:
    ext = get_file_extension(filename)
    return ext in settings.ALLOWED_EXTENSIONS


def calculate_file_hash(file_path: str) -> Optional[str]:
    try:
        md5 = hashlib.md5()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                md5.update(chunk)
        return md5.hexdigest()
    except Exception:
        return None
