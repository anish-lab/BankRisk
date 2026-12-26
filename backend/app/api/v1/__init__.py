"""Version 1 API router aggregation."""

from fastapi import APIRouter

from . import (
    advisory,
    analysis,
    auth,
    companies,
    credit_assessments,
    documents,
    forecasts,
    health,
    jobs,
    portfolios,
)

api_v1_router = APIRouter()
api_v1_router.include_router(health.router)
api_v1_router.include_router(auth.router)
api_v1_router.include_router(companies.router)
api_v1_router.include_router(documents.router)
api_v1_router.include_router(jobs.router)
api_v1_router.include_router(analysis.router)
api_v1_router.include_router(forecasts.router)
api_v1_router.include_router(credit_assessments.router)
api_v1_router.include_router(advisory.router)
api_v1_router.include_router(portfolios.router)
