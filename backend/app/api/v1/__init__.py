"""Version 1 API router aggregation."""

from fastapi import APIRouter

from . import analysis, auth, companies, documents, health, jobs

api_v1_router = APIRouter()
api_v1_router.include_router(health.router)
api_v1_router.include_router(auth.router)
api_v1_router.include_router(companies.router)
api_v1_router.include_router(documents.router)
api_v1_router.include_router(jobs.router)
api_v1_router.include_router(analysis.router)
