"""HTTP entrypoint for the service. Desktop settings and local file routes are separate."""

from contextlib import asynccontextmanager
import hashlib
import hmac
import logging
import mimetypes
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from botocore.exceptions import BotoCoreError
from fastapi import APIRouter, Depends, FastAPI, File, Form, Header, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.api import study_routes
from app.api.study_routes import MaterialsInput
from app.api.types import Id
from app.courses.service import ReviewService, ServiceError
from app.infrastructure.cache_store import GuardUnavailableError, RateLimitExceeded, ServiceGuard
from app.infrastructure.credentials import (
    CredentialInputError,
    CredentialNotConfiguredError,
    CredentialStore,
    CredentialUnavailableError,
)
from app.infrastructure.object_store import ObjectStoreError
from app.study.service import StudyService

logger = logging.getLogger(__name__)
Nonnegative = Annotated[int, Field(ge=0, lt=2**31 - 1)]
SERVICE_STATIC = Path(__file__).resolve().parents[1] / "static" / "service"
SERVICE_VENDOR = Path(__file__).resolve().parents[1] / "static" / "vendor"
_VENDOR_FILES = frozenset({"marked.min.js", "purify.min.js"})


class Login(BaseModel):
    username: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class Signup(BaseModel):
    username: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{3,64}$")]
    password: Annotated[str, Field(min_length=8, max_length=256)]
    invite_code: Annotated[str, Field(max_length=256)] = ""


class CourseInput(BaseModel):
    title: Annotated[str, Field(min_length=1, max_length=200)]


class ModelKeyInput(BaseModel):
    provider_id: Annotated[str, Field(min_length=1, max_length=32)]
    api_key: Annotated[str, Field(min_length=1, max_length=256)]
    tier: Annotated[str, Field(max_length=16)] = ""


class BatchInput(MaterialsInput):
    exam: Id | None = None
    exam_mode: Literal["direct", "predict"] = "direct"
    template: Literal["复习指南", "重点总结", "习题生成"] = "复习指南"
    style: Literal["精简", "详细", "表格化"] = "详细"
    use_vision: bool = False
    enable_repair: bool = False


_SENSITIVE_FIELDS = frozenset({"password", "invite_code", "api_key"})


def _normalize_origin(raw: str) -> str:
    parsed = urlsplit(raw.strip())
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError(f"Invalid origin: {raw!r}")
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port
    default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    return f"{scheme}://{host}" if (port is None or default_port) else f"{scheme}://{host}:{port}"


def _client_ip(request: Request, trusted_proxy_hops: int) -> str:
    if trusted_proxy_hops > 0:
        parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(parts) >= trusted_proxy_hops:
            return parts[-trusted_proxy_hops]
    return request.client.host if request.client and request.client.host else "unknown"


def create_service_app(service: ReviewService, *, study: StudyService | None = None,
                       guard: ServiceGuard | None = None,
                       credentials: CredentialStore | None = None,
                       generator_mode: str = "demo",
                       dispose_on_shutdown: bool = False, repair_allowed: bool = True,
                       signup_mode: Literal["closed", "invite", "open"] = "closed",
                       signup_invite_code: str | None = None,
                       cookie_secure: bool = False,
                       public_origin: str | None = None,
                       trusted_proxy_hops: int = 0) -> FastAPI:
    invite_code = (signup_invite_code or "").strip()
    if signup_mode == "invite" and not invite_code:
        raise ValueError("Invite signup mode requires signup_invite_code")
    if len(invite_code) > 256:
        raise ValueError("signup_invite_code must be at most 256 characters")
    invite_digest = hashlib.sha256(invite_code.encode("utf-8")).digest() if invite_code else b""
    cookie_name = "__Host-review_session" if cookie_secure else "review_session"
    allowed_origin = _normalize_origin(public_origin) if public_origin else None

    @asynccontextmanager
    async def lifespan(_):
        try:
            yield
        finally:
            if dispose_on_shutdown:
                service.db.close()
                if guard is not None:
                    guard.close()

    app = FastAPI(title="PPT 复习助手 · 服务版", lifespan=lifespan)
    api = APIRouter(prefix="/api/v1")
    bearer = HTTPBearer(auto_error=False)

    def verify_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        if not origin:
            raise ServiceError(403, "请求来源不受信任")
        try:
            got = _normalize_origin(origin)
            expected = allowed_origin or _normalize_origin(
                f"{request.url.scheme}://{request.headers.get('host') or request.url.netloc}"
            )
        except ValueError:
            raise ServiceError(403, "请求来源不受信任") from None
        if got != expected:
            raise ServiceError(403, "请求来源不受信任")

    @app.middleware("http")
    async def request_rules(request, call_next):
        # Uvicorn is also used directly during preview. A reverse proxy should enforce
        # its own request-size and transfer-time limits before a public rollout.
        if (request.method == "POST" and request.url.path == "/api/v1/sessions"
                and request.query_params.get("transport") == "cookie"):
            try:
                verify_origin(request)
            except ServiceError as exc:
                return JSONResponse({"detail": str(exc)}, status_code=exc.status)
        length = request.headers.get("content-length")
        content_type = request.headers.get("content-type", "").lower()
        if request.method == "POST" and content_type.startswith("multipart/form-data"):
            if length is None:
                return JSONResponse({"detail": "上传需要 Content-Length"}, status_code=411)
            if not length.isdecimal() or int(length) > service.upload_limit + 64 * 1024:
                return JSONResponse({"detail": "上传大小超限"}, status_code=413)
        response = await call_next(request)
        if request.url.path.startswith(("/api/v1/", "/assets/")):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path.startswith("/assets/"):
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    def validation_error(_, exc: RequestValidationError):
        safe = []
        for err in exc.errors():
            loc = err.get("loc", ())
            sensitive = any(str(part) in _SENSITIVE_FIELDS for part in loc)
            safe.append({
                "loc": loc,
                "msg": "输入格式不符合要求" if sensitive else err.get("msg", "Invalid input"),
                "type": err.get("type", "value_error"),
            })
        return JSONResponse({"detail": safe}, status_code=422)

    @app.exception_handler(ServiceError)
    def service_error(_, exc: ServiceError):
        headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
        return JSONResponse({"detail": str(exc)}, status_code=exc.status, headers=headers)

    @app.exception_handler(RateLimitExceeded)
    def rate_limited(_, exc: RateLimitExceeded):
        return JSONResponse({"detail": "请求过于频繁，请稍后再试"}, status_code=429,
                            headers={"Retry-After": str(exc.retry_after)})

    @app.exception_handler(GuardUnavailableError)
    def guard_unavailable(request, _):
        route = getattr(request.scope.get("route"), "path", "<unknown>")
        logger.warning("Rate limit backend unavailable: %s %s", request.method, route)
        return JSONResponse({"detail": "限流服务暂不可用，已暂停模型调用"}, status_code=503)

    @app.exception_handler(CredentialInputError)
    @app.exception_handler(CredentialNotConfiguredError)
    def credential_input_error(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(CredentialUnavailableError)
    def credential_unavailable(_, exc: CredentialUnavailableError):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    creds_store = credentials or CredentialStore(service.db, None)

    @app.exception_handler(SQLAlchemyError)
    @app.exception_handler(ObjectStoreError)
    @app.exception_handler(BotoCoreError)
    def dependency_error(request, exc):
        route = getattr(request.scope.get("route"), "path", "<unknown>")
        logger.warning("Dependency unavailable: %s %s (%s)", request.method, route, type(exc).__name__)
        return JSONResponse({"detail": "服务存储暂不可用"}, status_code=503)

    def current_session(
        request: Request,
        creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> tuple[str, dict, str]:
        if "authorization" in request.headers:
            if not creds or creds.scheme.lower() != "bearer":
                raise ServiceError(401, "请登录")
            return creds.credentials, service.session_info(creds.credentials), "bearer"
        token = request.cookies.get(cookie_name)
        if not token:
            raise ServiceError(401, "请登录")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            verify_origin(request)
        return token, service.session_info(token), "cookie"

    def current_owner(session_ctx: tuple[str, dict, str] = Depends(current_session)) -> str:
        return session_ctx[1]["owner_id"]

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready():
        if not service.db.ready() or not service.objects.ready():
            raise ServiceError(503, "服务存储尚未就绪")
        return {"status": "ready"}

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(
            SERVICE_STATIC / "favicon.ico",
            media_type="image/x-icon",
            headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/", include_in_schema=False)
    def workspace():
        return FileResponse(SERVICE_STATIC / "index.html", headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                                       "connect-src 'self'; img-src 'self'; form-action 'self'; "
                                       "base-uri 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        })

    @api.get("/auth-config")
    def auth_config(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"signup_mode": signup_mode}

    if signup_mode != "closed":
        @api.post("/accounts", status_code=201)
        def signup(body: Signup, request: Request, response: Response):
            if guard is None:
                raise GuardUnavailableError("rate limit backend unavailable")
            ip = _client_ip(request, trusted_proxy_hops)
            guard.check_rate("signup", ip, fail_closed=True)
            guard.check_rate("signup_global", "all", fail_closed=True)
            if signup_mode == "invite":
                got = hashlib.sha256(body.invite_code.encode("utf-8")).digest()
                if not hmac.compare_digest(got, invite_digest):
                    raise ServiceError(403, "邀请码无效")
            response.headers["Cache-Control"] = "no-store"
            return service.register(body.username, body.password)

    @api.post("/sessions", status_code=201)
    def login(body: Login, request: Request, response: Response,
              transport: Literal["bearer", "cookie"] = "bearer"):
        if transport == "cookie":
            verify_origin(request)
        if guard is not None:
            guard.check_rate("login", body.username.lower())
        token = service.login(body.username, body.password)
        response.headers["Cache-Control"] = "no-store"
        if transport == "cookie":
            response.set_cookie(
                key=cookie_name, value=token, max_age=service.session_ttl,
                httponly=True, secure=cookie_secure, samesite="lax", path="/",
            )
            return {"username": body.username.lower(), "expires_in": service.session_ttl, "token_type": "cookie"}
        return {"token": token, "expires_in": service.session_ttl, "token_type": "bearer"}

    @api.get("/sessions/current")
    def get_current_session(response: Response, session_ctx: tuple[str, dict, str] = Depends(current_session)):
        response.headers["Cache-Control"] = "no-store"
        info = session_ctx[1]
        return {"username": info["username"], "expires_at": info["expires_at"]}

    @api.delete("/sessions/current", status_code=204)
    def logout(response: Response, session_ctx: tuple[str, dict, str] = Depends(current_session)):
        token, _, transport = session_ctx
        service.logout(token)
        if transport == "cookie":
            response.delete_cookie(key=cookie_name, path="/", httponly=True, secure=cookie_secure, samesite="lax")
        response.status_code = 204
        return response

    @api.get("/capabilities")
    def capabilities(owner: str = Depends(current_owner)):
        user_has_key = creds_store.has_key(owner)
        return {"auto_repair": bool(repair_allowed or user_has_key)}

    @api.get("/model-providers")
    def model_providers(_owner: str = Depends(current_owner)):
        return {"providers": creds_store.providers()}

    @api.get("/model-settings")
    def get_model_settings(owner: str = Depends(current_owner)):
        return creds_store.status(owner, fallback_mode=generator_mode)

    @api.put("/model-settings")
    def save_model_settings(body: ModelKeyInput, owner: str = Depends(current_owner)):
        if guard is not None:
            guard.check_rate("batch", owner)
        return creds_store.save(owner, body.provider_id, body.api_key, body.tier)

    @api.delete("/model-settings", status_code=204)
    def delete_model_settings(owner: str = Depends(current_owner)):
        creds_store.clear(owner)
        return Response(status_code=204)

    @api.post("/courses", status_code=201)
    def create_course(body: CourseInput, owner: str = Depends(current_owner)):
        return service.create_course(owner, body.title)

    @api.get("/courses")
    def list_courses(owner: str = Depends(current_owner)):
        return service.list_courses(owner)

    @api.get("/courses/{course}/materials")
    def list_materials(course: Id, owner: str = Depends(current_owner)):
        return service.list_materials(owner, course)

    @api.post("/courses/{course}/materials", status_code=201)
    def upload_material(
        course: Id, file: Annotated[UploadFile, File()],
        base_revision: Annotated[Nonnegative, Form()] = 0,
        kind: Annotated[Literal["courseware", "exam"], Form()] = "courseware",
        owner: str = Depends(current_owner),
    ):
        return service.publish(owner, course, material=None, kind=kind, base=base_revision,
                               filename=file.filename or "", source=file.file, size=file.size or 0)

    @api.post("/courses/{course}/materials/{material}/revisions", status_code=201)
    def publish(
        course: Id, material: Id, file: Annotated[UploadFile, File()],
        base_revision: Annotated[Nonnegative, Form()],
        owner: str = Depends(current_owner),
    ):
        return service.publish(owner, course, material=material, kind=None, base=base_revision,
                               filename=file.filename or "", source=file.file, size=file.size or 0)

    @api.get("/courses/{course}/materials/{material}/revisions/{number}")
    def revision(course: Id, material: Id, number: Nonnegative, owner: str = Depends(current_owner)):
        data = service.revision(owner, course, material, number)
        return {k: data[k] for k in ("id", "material_id", "number", "name", "bytes")}

    @api.post("/courses/{course}/batches", status_code=202)
    def submit(
        course: Id, body: BatchInput,
        key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
        owner: str = Depends(current_owner),
    ):
        if guard is not None:
            guard.check_rate("batch", owner)
        user_has_key = creds_store.has_key(owner)
        if generator_mode == "byok" and not user_has_key:
            raise CredentialNotConfiguredError("请先在模型设置中填入个人 API Key")
        if body.enable_repair and not (repair_allowed or user_has_key):
            raise ServiceError(422, "当前服务未启用自动补漏")
        return service.submit(
            owner, course, key, body.materials, body.exam, body.model_dump(exclude={"materials", "exam"}),
        )

    @api.get("/courses/{course}/batches")
    def list_course_batches(
        course: Id,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        owner: str = Depends(current_owner),
    ):
        return service.list_course_batches(owner, course, limit)

    @api.get("/batches")
    def list_batches(limit: Annotated[int, Query(ge=1, le=100)] = 20, owner: str = Depends(current_owner)):
        return service.list_batches(owner, limit)

    @api.get("/batches/{batch_id}")
    def get_batch(batch_id: Id, owner: str = Depends(current_owner)):
        return service.batch(owner, batch_id)

    @api.post("/batches/{batch_id}/retry", status_code=202)
    def retry_batch(batch_id: Id, owner: str = Depends(current_owner)):
        if guard is not None:
            guard.check_rate("batch", owner)
        return service.retry(owner, batch_id)

    @api.post("/batches/{batch_id}/cancel")
    def cancel_batch(batch_id: Id, owner: str = Depends(current_owner)):
        return service.cancel(owner, batch_id)

    @api.get("/batches/{batch_id}/download")
    def download(batch_id: Id, owner: str = Depends(current_owner)):
        return Response(service.download(owner, batch_id), media_type="text/markdown",
                        headers={"Content-Disposition": 'attachment; filename="review.md"',
                                 "Cache-Control": "private, no-store"})

    study_svc = study or StudyService(service, guard=guard, credentials=creds_store, generator_mode=generator_mode)
    if guard is not None and study_svc.guard is None:
        study_svc.guard = guard
    if study_svc.credentials is None:
        study_svc.credentials = creds_store
    study_routes.register(api, study_svc, current_owner, guard=guard)
    app.include_router(api)
    # Windows registry often maps .js to text/plain, which browsers reject for ES modules.
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    mimetypes.add_type("image/svg+xml", ".svg")
    mimetypes.add_type("image/x-icon", ".ico")

    @app.get("/assets/vendor/{filename:path}", include_in_schema=False)
    def service_vendor(filename: str):
        if filename not in _VENDOR_FILES:
            raise ServiceError(404, "资源不存在")
        return FileResponse(
            SERVICE_VENDOR / filename,
            media_type="text/javascript",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    app.mount("/assets", StaticFiles(directory=SERVICE_STATIC), name="service-assets")
    return app
