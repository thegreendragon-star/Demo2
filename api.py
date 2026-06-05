"""
Marketing AI Copywriter — FastAPI backend for the Snapfire demo page.

Wraps the same generation + brand-safety-audit logic used by the Streamlit app
(app.py) as a JSON REST endpoint the website can call via fetch().

Run locally:   python api.py          (serves on http://localhost:8001)
Deploy (Render): uvicorn api:app --host 0.0.0.0 --port $PORT

The Anthropic API key is read from the ANTHROPIC_API_KEY environment variable
(set it in the Render dashboard) — visitors never enter a key.
"""

import io
import json
import os
import re
import time
from collections import defaultdict, deque

import anthropic
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

load_dotenv()

# ── Config ──────────────────────────────────────────────────────────────────
# Comma-separated list of allowed website origins, or "*" for any.
CORS_ORIGINS = os.environ.get("CORS_ORIGINS", "*").split(",")
# Per-IP rate limit: max requests per window (seconds).
RATE_LIMIT_MAX = int(os.environ.get("RATE_LIMIT_MAX", "10"))
RATE_LIMIT_WINDOW = int(os.environ.get("RATE_LIMIT_WINDOW", "60"))
# Reject oversized payloads to cap token spend.
MAX_INPUT_CHARS = int(os.environ.get("MAX_INPUT_CHARS", "20000"))
# Max uploaded file size for /extract (bytes).
MAX_FILE_BYTES = int(os.environ.get("MAX_FILE_BYTES", str(10 * 1024 * 1024)))  # 10 MB

ALLOWED_PLATFORMS = {"Facebook Ad", "Google Search Ad", "LinkedIn Post"}

app = FastAPI(title="Marketing AI Copywriter Microservice")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in CORS_ORIGINS],
    allow_methods=["POST", "GET", "OPTIONS"],
    allow_headers=["*"],
)

# ── Simple in-memory per-IP rate limiter ─────────────────────────────────────
_hits: dict[str, deque] = defaultdict(deque)


def _check_rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    bucket = _hits[ip]
    while bucket and now - bucket[0] > RATE_LIMIT_WINDOW:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit reached ({RATE_LIMIT_MAX} requests per {RATE_LIMIT_WINDOW}s). Please wait a moment.",
        )
    bucket.append(now)


SYSTEM_PROMPT = """You are a dual-role expert:

ROLE 1 — Growth Marketer & Copywriter:
You specialize in writing high-converting ad copy with proven hooks, emotional triggers, and platform-specific formatting. You know the best practices for Facebook Ads, Google Search Ads, and LinkedIn Posts inside out. You write copy that stops the scroll, addresses pain points, and drives action.

ROLE 2 — Brand Safety & Compliance Auditor:
You review ad copy for generic filler language, unsubstantiated superlatives (e.g., "best ever", "guaranteed"), false or misleading claims, platform policy violations, poor formatting, and anything that could be flagged or rejected by ad platforms.

OUTPUT FORMAT:
You must respond with a single valid JSON object and nothing else — no markdown fences, no commentary before or after. Use exactly this structure:

{
  "engagement_score": <integer from 1 to 100>,
  "engagement_reasoning": "<one concise sentence explaining the score>",
  "ad_copy": "<the full ad copy text, using \\n for line breaks>",
  "audit_flags": [
    {"severity": "HIGH" | "MEDIUM" | "LOW", "issue": "<short label>", "detail": "<explanation>"}
  ],
  "audit_summary": "<two to three sentence overall summary of brand safety findings>"
}

Rules:
- engagement_score must reflect the realistic likelihood of above-average engagement for the chosen platform.
- ad_copy must be tailored specifically to the chosen platform's format, character limits, and tone.
- audit_flags must contain at least one entry (even if LOW severity). Be honest and specific.
- Never include markdown code fences or any text outside the JSON object."""


class GenerateRequest(BaseModel):
    features: str = Field(..., description="Raw product features to turn into ad copy")
    platform: str = Field("Facebook Ad", description="Target ad platform")


@app.post("/generate")
async def generate(request: Request, body: GenerateRequest):
    _check_rate_limit(request)

    features = (body.features or "").strip()
    if not features:
        raise HTTPException(status_code=400, detail="features field is required and cannot be empty")
    if len(features) > MAX_INPUT_CHARS:
        raise HTTPException(status_code=413, detail=f"Input too long (max {MAX_INPUT_CHARS:,} characters).")

    platform = body.platform if body.platform in ALLOWED_PLATFORMS else "Facebook Ad"

    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(status_code=500, detail="Server is missing ANTHROPIC_API_KEY configuration.")

    user_message = (
        f"Platform: {platform}\n\n"
        f"Product Features:\n{features}\n\n"
        f"Write ad copy optimized for {platform} and audit it for brand safety. "
        f"Return only the JSON object."
    )

    try:
        client = anthropic.Anthropic()
        message = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1500,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message}],
        )
        raw = message.content[0].text
    except anthropic.AuthenticationError:
        raise HTTPException(status_code=502, detail="Anthropic rejected the server API key.")
    except anthropic.RateLimitError:
        raise HTTPException(status_code=429, detail="Anthropic rate limit reached. Please try again shortly.")
    except anthropic.APIError as e:
        raise HTTPException(status_code=502, detail=f"Anthropic API error: {e}")

    cleaned = re.sub(r"^```[a-z]*\n?", "", raw.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\n?```$", "", cleaned.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        raise HTTPException(status_code=502, detail="Model returned an unexpected format. Please try again.")

    return data


def _extract_text(filename: str, raw: bytes) -> str | None:
    """Extract plain text from .txt, .pdf, or .docx bytes. Returns None if unsupported."""
    name = (filename or "").lower()
    if name.endswith(".txt"):
        for enc in ("utf-8", "latin-1", "cp1252"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if name.endswith(".docx"):
        import docx

        doc = docx.Document(io.BytesIO(raw))
        return "\n".join(p.text for p in doc.paragraphs)
    return None


@app.post("/extract")
async def extract(request: Request, file: UploadFile = File(...)):
    """Parse an uploaded .txt/.pdf/.docx file and return its plain text."""
    _check_rate_limit(request)
    raw = await file.read()
    if len(raw) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"File too large (max {MAX_FILE_BYTES // (1024 * 1024)} MB).")
    text = _extract_text(file.filename, raw)
    if text is None:
        raise HTTPException(status_code=415, detail="Unsupported file type. Upload a .txt, .pdf, or .docx file.")
    return {"text": text}


class PdfRequest(BaseModel):
    platform: str = ""
    engagement_score: int = 0
    engagement_reasoning: str = ""
    ad_copy: str = ""
    audit_flags: list = []
    audit_summary: str = ""


@app.post("/pdf")
async def generate_pdf(request: Request, body: PdfRequest):
    """Generate and return a PDF report of the marketing results."""
    _check_rate_limit(request)
    from io import BytesIO
    from xml.sax.saxutils import escape as xml_escape

    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

    styles = getSampleStyleSheet()
    story = []

    def para(text, style="Normal"):
        return Paragraph(xml_escape(str(text)).replace("\n", "<br/>"), styles[style])

    severity_labels = {"HIGH": "[HIGH]", "MEDIUM": "[MEDIUM]", "LOW": "[LOW]"}
    story += [
        para("Snapfire — Marketing AI Report", "Title"),
        para(f"Platform: {body.platform}"),
        Spacer(1, 0.15 * inch),
        para(f"Estimated Engagement Score: {body.engagement_score}/100", "Heading2"),
        para(body.engagement_reasoning),
        Spacer(1, 0.15 * inch),
        para("Generated Ad Copy", "Heading2"),
        para(body.ad_copy),
        Spacer(1, 0.15 * inch),
        para("Brand Safety & Compliance Audit", "Heading2"),
        para("Flags", "Heading3"),
    ]
    if body.audit_flags:
        for f in body.audit_flags:
            sev = f.get("severity", "LOW") if isinstance(f, dict) else "LOW"
            issue = f.get("issue", "") if isinstance(f, dict) else ""
            detail = f.get("detail", "") if isinstance(f, dict) else ""
            story.append(para(f"{severity_labels.get(sev, '[?]')} {issue}: {detail}"))
    else:
        story.append(para("No issues flagged."))

    story += [
        Spacer(1, 0.1 * inch),
        para("Overall Assessment", "Heading3"),
        para(body.audit_summary or "—"),
    ]

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter,
                            rightMargin=inch, leftMargin=inch,
                            topMargin=inch, bottomMargin=inch)
    doc.build(story)
    return Response(content=buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=marketing_report.pdf"})


@app.get("/health")
async def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8001"))
    uvicorn.run("api:app", host="0.0.0.0", port=port, reload=True)
