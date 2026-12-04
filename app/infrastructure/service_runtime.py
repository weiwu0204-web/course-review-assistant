"""Build process-local database pools and private storage clients."""

from app.infrastructure.cache_store import (
    MemoryCacheBackend,
    RatePolicy,
    RedisCacheBackend,
    ServiceGuard,
)
from app.infrastructure.credentials import CredentialBox, CredentialStore
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects, S3Objects
from app.infrastructure.service_config import ServiceSettings


def make_database(settings: ServiceSettings) -> Database:
    return Database(settings.database_url.get_secret_value())


def make_credentials(settings: ServiceSettings, db: Database) -> CredentialStore:
    secret = settings.credential_secret.get_secret_value() if settings.credential_secret else ""
    box = CredentialBox(secret) if secret.strip() else None
    return CredentialStore(db, box)


def make_guard(settings: ServiceSettings) -> ServiceGuard:
    policy = RatePolicy(
        window_seconds=settings.rate_limit_window,
        login=settings.rate_limit_login,
        ask=settings.rate_limit_ask,
        batch=settings.rate_limit_batch,
        signup=settings.rate_limit_signup,
        signup_global=settings.rate_limit_signup_global,
    )
    if settings.cache_backend == "redis":
        if not settings.redis_url:
            raise ValueError("Redis cache backend requires PPT_SERVICE_REDIS_URL")
        import redis

        client = redis.Redis.from_url(
            settings.redis_url.get_secret_value(),
            decode_responses=False,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        backend = RedisCacheBackend(client)
    else:
        backend = MemoryCacheBackend()
    return ServiceGuard(
        backend,
        policy=policy,
        kb_ttl=settings.kb_cache_ttl,
        fail_closed=settings.generator == "model",
    )


def make_objects(settings: ServiceSettings):
    if settings.object_backend == "local":
        return LocalObjects(settings.local_objects)

    import boto3
    from botocore.config import Config

    options = {}
    if settings.s3_access_key and settings.s3_secret_key:
        options["aws_access_key_id"] = settings.s3_access_key.get_secret_value()
        options["aws_secret_access_key"] = settings.s3_secret_key.get_secret_value()
    if settings.s3_endpoint and not options:
        raise ValueError("Custom object storage endpoints require explicit service credentials")
    return S3Objects(boto3.client(
        "s3", endpoint_url=settings.s3_endpoint, region_name=settings.s3_region,
        config=Config(connect_timeout=5, read_timeout=30, retries={"total_max_attempts": 3},
                      s3={"addressing_style": "path"} if settings.s3_endpoint else {}),
        **options,
    ), settings.s3_bucket)
