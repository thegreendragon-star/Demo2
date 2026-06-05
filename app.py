import os
import streamlit as st
import anthropic
import json
import re
import io
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

# Optional file-reading imports — caught gracefully if not yet installed
try:
    from docx import Document as DocxDocument
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False

try:
    from pypdf import PdfReader
    PDF_AVAILABLE = True
except ImportError:
    PDF_AVAILABLE = False

from io import BytesIO
from xml.sax.saxutils import escape as xml_escape
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

# ── Page config ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Marketing AI Copywriter",
    page_icon="🚀",
    layout="wide",
)

# ── Session state initialisation ──────────────────────────────────────────────
if "history" not in st.session_state:
    st.session_state.history = []
if "last_result" not in st.session_state:
    st.session_state.last_result = None   # holds the most recent generation dict

# ── Custom CSS ────────────────────────────────────────────────────────────────
st.markdown(
    """
    <style>
    .metric-box {
        border-radius: 12px;
        padding: 24px 32px;
        color: white;
        text-align: center;
        margin-bottom: 24px;
        box-shadow: 0 4px 20px rgba(102,126,234,0.4);
    }
    .metric-score {
        font-size: 64px;
        font-weight: 900;
        line-height: 1;
        margin: 0;
    }
    .metric-label {
        font-size: 16px;
        opacity: 0.85;
        margin-top: 6px;
        letter-spacing: 1px;
        text-transform: uppercase;
    }
    .metric-sublabel {
        font-size: 13px;
        opacity: 0.65;
        margin-top: 4px;
    }
    .col-header {
        font-size: 15px;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        padding: 10px 0 6px 0;
        border-bottom: 3px solid;
        margin-bottom: 16px;
    }
    .ad-header   { color: #2e86de; border-color: #2e86de; }
    .audit-header{ color: #e84393; border-color: #e84393; }
    .section-divider {
        border: none;
        border-top: 2px solid #e0e0e0;
        margin: 32px 0;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ── Helper: extract text from uploaded file ───────────────────────────────────
def extract_text_from_file(uploaded_file) -> str:
    """Return plain text from a .txt, .docx, or .pdf upload."""
    filename = uploaded_file.name.lower()

    if filename.endswith(".txt"):
        raw_bytes = uploaded_file.read()
        for encoding in ("utf-8", "latin-1", "cp1252"):
            try:
                return raw_bytes.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw_bytes.decode("utf-8", errors="replace")

    if filename.endswith(".docx"):
        if not DOCX_AVAILABLE:
            st.error(
                "❌ **python-docx not installed.** Run `pip3 install python-docx` in your terminal, "
                "then restart the app."
            )
            return ""
        doc = DocxDocument(io.BytesIO(uploaded_file.read()))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip())

    if filename.endswith(".pdf"):
        if not PDF_AVAILABLE:
            st.error(
                "❌ **pypdf not installed.** Run `pip3 install pypdf` in your terminal, "
                "then restart the app."
            )
            return ""
        reader = PdfReader(io.BytesIO(uploaded_file.read()))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n".join(pages)

    st.error("❌ Unsupported file type. Please upload a `.txt`, `.docx`, or `.pdf` file.")
    return ""

# ── Helper: build downloadable PDF asset ──────────────────────────────────────
def build_download_content(platform: str, score: int, reasoning: str,
                            ad_copy: str, audit_flags: list, audit_summary: str) -> bytes:
    styles = getSampleStyleSheet()
    story = []

    def para(text, style="Normal"):
        return Paragraph(xml_escape(str(text)).replace("\n", "<br/>"), styles[style])

    story += [
        para("Marketing AI — Generated Assets", "Title"),
        para(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"),
        para(f"Platform: {platform}"),
        Spacer(1, 0.15 * inch),
        para(f"Estimated Engagement Score: {score}/100", "Heading2"),
        para(reasoning),
        Spacer(1, 0.15 * inch),
        para("Generated Ad Copy (Optimised for Hooks & Conversions)", "Heading2"),
        para(ad_copy),
        Spacer(1, 0.15 * inch),
        para("Brand Safety & Compliance Audit", "Heading2"),
        para("Flags", "Heading3"),
    ]

    if audit_flags:
        severity_labels = {"HIGH": "[HIGH]", "MEDIUM": "[MEDIUM]", "LOW": "[LOW]"}
        for f in audit_flags:
            sev = f.get("severity", "LOW")
            story.append(para(
                f"{severity_labels.get(sev, '[?]')} {f.get('issue','')}: {f.get('detail','')}"
            ))
    else:
        story.append(para("No issues flagged."))

    story += [
        Spacer(1, 0.1 * inch),
        para("Overall Assessment", "Heading3"),
        para(audit_summary),
    ]

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter,
                            rightMargin=inch, leftMargin=inch,
                            topMargin=inch, bottomMargin=inch)
    doc.build(story)
    return buffer.getvalue()

# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("⚙️ Configuration")
    st.markdown("---")

    api_key = st.text_input(
        "🔑 Anthropic API Key",
        value=os.environ.get("ANTHROPIC_API_KEY", ""),
        type="password",
        placeholder="sk-ant-...",
        help="Loaded from ANTHROPIC_API_KEY in your .env file, or paste it here.",
    )

    if api_key:
        if not api_key.startswith("sk-ant-"):
            st.warning("⚠️ That doesn't look like a valid Anthropic API key. It should start with `sk-ant-`.")
        else:
            st.success("✅ API key looks good!")
    else:
        st.info("ℹ️ Add `ANTHROPIC_API_KEY=sk-ant-...` to a `.env` file in the project folder, or paste it above.")

    st.markdown("---")
    st.markdown(
        """
        **How to use:**
        1. Paste your API key above
        2. Upload a file **or** type product features
        3. Choose your target platform
        4. Click **Generate Assets**
        5. Download your clean asset pack
        """
    )
    st.markdown("---")
    st.caption("Powered by Claude claude-sonnet-4-6 · Built with Streamlit")

# ── Main UI ───────────────────────────────────────────────────────────────────
st.title("🚀 Marketing AI Copywriter")
st.markdown(
    "Turn raw product features into high-converting ad copy — "
    "with a built-in brand safety audit and file upload."
)
st.markdown("---")

# ── Feature 1: File uploader ──────────────────────────────────────────────────
st.subheader("📂 Upload a Product Brief (optional)")
uploaded_file = st.file_uploader(
    "Upload a `.txt`, `.docx`, or `.pdf` file and its text will be used automatically.",
    type=["txt", "docx", "pdf"],
    help="The file contents will pre-fill the product features box below. You can still edit it after.",
)

prefilled_text = ""
if uploaded_file is not None:
    with st.spinner(f"Reading `{uploaded_file.name}`…"):
        prefilled_text = extract_text_from_file(uploaded_file)
    if prefilled_text:
        st.success(f"✅ File read successfully — {len(prefilled_text):,} characters extracted.")

st.markdown("<br>", unsafe_allow_html=True)

# ── Product features text area (pre-filled from file if available) ────────────
st.subheader("📝 Product Features")
product_features = st.text_area(
    "Paste or type your raw product features here, or upload a file above.",
    value=prefilled_text,
    placeholder='Example: "A new waterproof running shoe made with recycled foam. Lightweight, durable, and available in 8 colors."',
    height=160,
    help="The more detail you provide, the better the generated copy will be.",
)

platform = st.selectbox(
    "🎯 Target Platform",
    options=["Facebook Ad", "Google Search Ad", "LinkedIn Post"],
    help="Select where this ad will be published. Each platform has different best practices.",
)

generate_button = st.button("✨ Generate Assets", type="primary", use_container_width=True)

# ── Generation logic ──────────────────────────────────────────────────────────
if generate_button:

    if not api_key:
        st.error("❌ **Missing API Key** — Please paste your Anthropic API key in the sidebar on the left.")
        st.stop()

    if not api_key.startswith("sk-ant-"):
        st.error(
            "❌ **Invalid API Key Format** — Your key should start with `sk-ant-`. "
            "Please double-check what you pasted in the sidebar."
        )
        st.stop()

    if not product_features.strip():
        st.error(
            "❌ **Missing Product Features** — Please describe your product in the text area above, "
            "or upload a file before generating."
        )
        st.stop()

    if len(product_features.strip()) < 15:
        st.warning("⚠️ Your product description seems very short. For best results, add more detail.")

    system_prompt = """You are a dual-role expert:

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

    user_message = f"""Platform: {platform}

Product Features:
{product_features.strip()}

Write ad copy optimized for {platform} and audit it for brand safety. Return only the JSON object."""

    with st.spinner("🤖 Snapfire is writing your ad copy and running the brand safety audit…"):
        try:
            client = anthropic.Anthropic(api_key=api_key)
            message = client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=1500,
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}],
            )
            raw_response = message.content[0].text

        except anthropic.AuthenticationError:
            st.error(
                "❌ **Authentication Failed** — Your API key was rejected by Anthropic. "
                "Please check that you copied it correctly from your Anthropic Console account."
            )
            st.stop()
        except anthropic.RateLimitError:
            st.error("❌ **Rate Limit Reached** — Please wait a minute and try again.")
            st.stop()
        except anthropic.APIConnectionError:
            st.error("❌ **Connection Error** — Please check your internet connection and try again.")
            st.stop()
        except anthropic.APIStatusError as e:
            st.error(f"❌ **API Error (Status {e.status_code})** — {e.message}")
            st.stop()
        except Exception as e:
            st.error(f"❌ **Unexpected Error** — {str(e)}")
            st.stop()

    # Parse JSON
    try:
        cleaned = re.sub(r"^```[a-z]*\n?", "", raw_response.strip(), flags=re.IGNORECASE)
        cleaned = re.sub(r"\n?```$", "", cleaned.strip())
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        st.error("❌ **Parsing Error** — The AI returned an unexpected format. Please click Generate again.")
        with st.expander("🔍 Raw API response (for debugging)"):
            st.code(raw_response)
        st.stop()

    score         = int(data.get("engagement_score", 0))
    reasoning     = data.get("engagement_reasoning", "")
    ad_copy       = data.get("ad_copy", "No ad copy was returned.")
    audit_flags   = data.get("audit_flags", [])
    audit_summary = data.get("audit_summary", "")

    # ── Persist result so it survives download-button reruns ─────────────────
    st.session_state.last_result = {
        "platform":      platform,
        "score":         score,
        "reasoning":     reasoning,
        "ad_copy":       ad_copy,
        "audit_flags":   audit_flags,
        "audit_summary": audit_summary,
    }

    # ── Save to History ───────────────────────────────────────────────────────
    high_flags = sum(1 for f in audit_flags if f.get("severity") == "HIGH")
    med_flags  = sum(1 for f in audit_flags if f.get("severity") == "MEDIUM")
    low_flags  = sum(1 for f in audit_flags if f.get("severity") == "LOW")

    if high_flags:
        risk_label = f"🔴 HIGH ({high_flags} flag{'s' if high_flags > 1 else ''})"
    elif med_flags:
        risk_label = f"🟠 MEDIUM ({med_flags} flag{'s' if med_flags > 1 else ''})"
    else:
        risk_label = f"🟡 LOW ({low_flags} flag{'s' if low_flags > 1 else ''})"

    snippet = ad_copy.replace("\n", " ")[:120] + ("…" if len(ad_copy) > 120 else "")

    st.session_state.history.append(
        {
            "Timestamp":        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "Platform":         platform,
            "Engagement Score": f"{score}/100",
            "Risk Index":       risk_label,
            "Ad Copy Snippet":  snippet,
        }
    )

# ── Render results (reads from session_state — persists across all reruns) ────
if st.session_state.last_result:
    r             = st.session_state.last_result
    score         = r["score"]
    reasoning     = r["reasoning"]
    ad_copy       = r["ad_copy"]
    audit_flags   = r["audit_flags"]
    audit_summary = r["audit_summary"]
    platform      = r["platform"]

    # Engagement Score Metric Box
    if score >= 75:
        gradient = "linear-gradient(135deg, #11998e 0%, #38ef7d 100%)"
        shadow   = "rgba(17,153,142,0.4)"
    elif score >= 50:
        gradient = "linear-gradient(135deg, #f7971e 0%, #ffd200 100%)"
        shadow   = "rgba(247,151,30,0.4)"
    else:
        gradient = "linear-gradient(135deg, #cb2d3e 0%, #ef473a 100%)"
        shadow   = "rgba(203,45,62,0.4)"

    st.markdown(
        f"""
        <div class="metric-box" style="background:{gradient}; box-shadow: 0 4px 20px {shadow};">
            <p class="metric-score">{score}<span style="font-size:28px;">/100</span></p>
            <p class="metric-label">Estimated Engagement Score</p>
            <p class="metric-sublabel">{reasoning}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Two-column output
    col_ad, col_audit = st.columns(2, gap="large")

    with col_ad:
        st.markdown(
            '<p class="col-header ad-header">📣 Generated Ad Copy'
            '<br><span style="font-size:11px;font-weight:400;">Optimised for Hooks & Conversions</span></p>',
            unsafe_allow_html=True,
        )
        st.markdown(ad_copy.replace("\n", "  \n"))

    with col_audit:
        st.markdown(
            '<p class="col-header audit-header">🛡️ Brand Safety & Compliance Audit'
            '<br><span style="font-size:11px;font-weight:400;">Flagging generic text, false claims, or formatting issues</span></p>',
            unsafe_allow_html=True,
        )
        severity_colors = {"HIGH": "🔴", "MEDIUM": "🟠", "LOW": "🟡"}
        if audit_flags:
            for flag in audit_flags:
                severity = flag.get("severity", "LOW")
                icon     = severity_colors.get(severity, "🔵")
                issue    = flag.get("issue", "")
                detail   = flag.get("detail", "")
                with st.expander(f"{icon} **{severity}** — {issue}"):
                    st.write(detail)
        else:
            st.success("✅ No issues found.")

        if audit_summary:
            st.markdown("**Overall Assessment:**")
            st.info(audit_summary)

    # Download button
    st.markdown("<hr class='section-divider'>", unsafe_allow_html=True)
    st.subheader("⬇️ Download Clean Asset Pack")

    download_content = build_download_content(
        platform, score, reasoning, ad_copy, audit_flags, audit_summary
    )
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename      = f"marketing_assets_{platform.replace(' ', '_').lower()}_{timestamp_str}.pdf"

    st.download_button(
        label="📦 Download Full Asset Pack (.pdf)",
        data=download_content,
        file_name=filename,
        mime="application/pdf",
        use_container_width=True,
        help="Downloads a formatted PDF with your ad copy and full audit report.",
    )
    st.caption("The PDF contains your engagement score, ad copy, and the full compliance audit.")

# ── Session History Table (always rendered when rows exist) ───────────────────
if st.session_state.history:
    import pandas as pd
    st.markdown("<hr class='section-divider'>", unsafe_allow_html=True)
    st.subheader("📋 Session History")
    st.caption(
        f"{len(st.session_state.history)} generation{'s' if len(st.session_state.history) > 1 else ''} "
        "this session. History resets when you close or refresh the browser tab."
    )

    df = pd.DataFrame(st.session_state.history)
    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Timestamp":        st.column_config.TextColumn("🕐 Timestamp",        width="small"),
            "Platform":         st.column_config.TextColumn("🎯 Platform",         width="small"),
            "Engagement Score": st.column_config.TextColumn("📊 Engagement Score", width="small"),
            "Risk Index":       st.column_config.TextColumn("🛡️ Risk Index",       width="medium"),
            "Ad Copy Snippet":  st.column_config.TextColumn("📝 Ad Copy Snippet",  width="large"),
        },
    )

    if st.button("🗑️ Clear History", use_container_width=False):
        st.session_state.history = []
        st.session_state.last_result = None
        st.rerun()
