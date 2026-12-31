from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from plimsoll_api.config import get_settings
from plimsoll_api.errors import register_error_handlers
from plimsoll_api.logging import configure_logging
from plimsoll_api.middleware import (
    DOCS_PATH,
    BodyLimitMiddleware,
    GeneratorDoor,
    request_id_middleware,
    security_headers_middleware,
)
from plimsoll_api.observability import measure
from plimsoll_api.security.secrets import get_key_provider
from plimsoll_api.services import security_events


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await security_events.finish()

    app = FastAPI(
        lifespan=lifespan,
        title="Plimsoll",
        version=settings.version,
        # A map of the whole surface, served where it is useful and nowhere else.
        openapi_url="/api/openapi.json" if settings.is_development else None,
        docs_url=DOCS_PATH if settings.is_development else None,
        redoc_url=None,
    )
    # A key that cannot open a credential should stop the process, rather than
    # the first request that needs one.
    get_key_provider()
    app.add_middleware(BodyLimitMiddleware)
    app.middleware("http")(security_headers_middleware(hsts=not settings.is_development))
    # The interface is a separate origin from the API on purpose: one place a
    # token lives, and no server-side copy of a credential that belongs to the
    # person holding the tab. That makes CORS load-bearing rather than
    # incidental, so the origins are listed rather than opened.
    origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        # The refresh cookie is httpOnly and has to travel on the one request
        # that trades it for an access token; without this the browser never
        # sends it back, and the rotation this system implements is
        # unreachable from the client that needs it.
        #
        # Safe only because the origins above are listed rather than opened --
        # a browser refuses credentials against a wildcard, and for good
        # reason. The cookie is SameSite=lax, so it does not ride a
        # cross-site request even from an origin that is allowed here.
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["authorization", "content-type", "idempotency-key", "x-request-id"],
        expose_headers=["x-request-id", "retry-after"],
    )
    app.middleware("http")(request_id_middleware)
    # After the request-id middleware so a slow request is countable and
    # traceable by the same identifier.
    app.middleware("http")(measure)
    # The last one added is the first to be asked.
    app.add_middleware(GeneratorDoor)
    register_error_handlers(app)

    from plimsoll_api.db.session import get_engine
    from plimsoll_api.readiness import ObjectStoreCheck, PostgresCheck, RedisCheck
    from plimsoll_api.routers import (
        agent,
        api_keys,
        audit,
        auth,
        credentials,
        destinations,
        health,
        identity,
        live,
        members,
        notifications,
        oidc,
        organization_groups,
        organization_settings,
        organizations,
        performance_tests,
        pools,
        project_groups,
        projects,
        runs,
        schedules,
        script_repos,
        target_policy,
        users,
        webhooks,
    )
    from plimsoll_api.routers.health import set_readiness_checks

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(audit.router)
    app.include_router(api_keys.router)
    app.include_router(identity.router)
    app.include_router(oidc.router)
    app.include_router(organizations.router)
    app.include_router(users.router)
    app.include_router(webhooks.router)
    app.include_router(destinations.router)
    app.include_router(notifications.router)
    app.include_router(organization_settings.router)
    app.include_router(projects.router)
    app.include_router(members.router)
    app.include_router(project_groups.router)
    app.include_router(organization_groups.router)
    app.include_router(credentials.router)
    app.include_router(pools.router)
    app.include_router(target_policy.router)
    app.include_router(script_repos.router)
    app.include_router(performance_tests.router)
    app.include_router(schedules.router)
    app.include_router(runs.router)
    app.include_router(agent.router)
    app.include_router(live.router)
    set_readiness_checks(
        app,
        [
            PostgresCheck(get_engine()),
            RedisCheck(settings.redis_url),
            ObjectStoreCheck(),
        ],
    )
    return app


app = create_app()
