import socket
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "Matrix Multiplication Cluster"
    DEBUG: bool = True
    INSTANCE_NAME: str = socket.gethostname()

    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_DB: str = "matrix_db"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    DATABASE_URL: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/matrix_db"

    JWT_SECRET_KEY: str = "super-secret-jwt-key-change-in-production-2026"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_TASK_SOFT_TIME_LIMIT: int = 30
    CELERY_TASK_HARD_TIME_LIMIT: int = 40
    CELERY_WORKER_CONCURRENCY: int = 2
    MAX_WORKER_CONCURRENCY: int = 6
    MIN_WORKER_CONCURRENCY: int = 1
    MAX_BACKEND_INSTANCES: int = 4
    MAX_MATRIX_DIMENSION: int = 1200
    MAX_ACTIVE_TASKS_PER_USER: int = 3
    MAX_TOTAL_TASKS_PER_USER: int = 50

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
