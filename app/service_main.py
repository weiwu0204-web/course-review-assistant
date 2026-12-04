"""Production-shaped API factory: uvicorn app.service_main:create_app --factory."""

from app.api.service_routes import create_service_app
from app.courses.service import ReviewService
from app.infrastructure.service_config import ServiceSettings
from app.infrastructure.service_runtime import (
    make_credentials,
    make_database,
    make_guard,
    make_objects,
)
from app.study.service import StudyService


def create_app():
    settings = ServiceSettings()
    model = settings.model_settings()
    if settings.generator == "model" and model is None:
        raise ValueError("Model mode requires service model configuration")
    if settings.generator == "byok" and not settings.credential_secret:
        raise ValueError("BYOK mode requires PPT_SERVICE_CREDENTIAL_SECRET")
    invite_code = settings.signup_invite_code.get_secret_value().strip() if settings.signup_invite_code else ""
    if settings.signup_mode == "invite" and not invite_code:
        raise ValueError("Invite signup mode requires PPT_SERVICE_SIGNUP_INVITE_CODE")
    db = make_database(settings)
    guard = make_guard(settings)
    creds = make_credentials(settings, db)
    review = ReviewService(
        db, make_objects(settings),
        upload_limit=settings.upload_limit, session_ttl=settings.session_ttl,
    )
    return create_service_app(
        review,
        study=StudyService(review, model, guard=guard, credentials=creds, generator_mode=settings.generator),
        guard=guard,
        credentials=creds,
        generator_mode=settings.generator,
        dispose_on_shutdown=True,
        repair_allowed=settings.repair_pricing() is not None,
        signup_mode=settings.signup_mode,
        signup_invite_code=invite_code or None,
        cookie_secure=settings.cookie_secure,
        public_origin=settings.public_origin,
        trusted_proxy_hops=settings.trusted_proxy_hops,
    )
