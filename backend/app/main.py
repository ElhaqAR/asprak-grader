from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import DB_PATH, GEMINI_API_KEY, GEMINI_MODEL
from app.database import Base, engine
from app import models  # noqa: F401  (pastikan semua tabel terdaftar sebelum create_all)
from app.routers import assignments, courses, submissions
from app.routers import courses, assignments, submissions, sap


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="Asprak Grader API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health_check():
    return {
        "status": "ok",
        "db_exists": DB_PATH.exists(),
        "gemini_key_loaded": bool(GEMINI_API_KEY and GEMINI_API_KEY != "your_gemini_api_key_here"),
        "gemini_model": GEMINI_MODEL,
    }

app.include_router(courses.router)
app.include_router(assignments.router)
app.include_router(submissions.router)
app.include_router(sap.router)