from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    APP_NAME: str = "保险理赔AI初审平台"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True

    DATABASE_URL: str = "sqlite:///./insurance_claims.db"

    UPLOAD_DIR: str = "./uploads"
    MAX_UPLOAD_SIZE: int = 50 * 1024 * 1024
    ALLOWED_EXTENSIONS: set = {"jpg", "jpeg", "png", "pdf", "bmp", "tiff"}

    OCR_LANG: str = "chi_sim+eng"
    CONFIDENCE_THRESHOLD: float = 0.7

    RISK_HIGH_THRESHOLD: float = 0.8
    RISK_MEDIUM_THRESHOLD: float = 0.5

    SECRET_KEY: str = "insurance-claim-platform-secret-key-2024"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24

    class Config:
        env_file = ".env"


settings = Settings()
