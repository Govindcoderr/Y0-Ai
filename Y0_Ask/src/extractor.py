
import logging
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".html"}


class ExtractionError(ValueError):
    """Raised when uploaded content cannot be converted to text."""


def _extract_pdf(content: bytes) -> str:
    try:
        import fitz
    except ImportError as exc:
        raise ExtractionError("PDF support requires PyMuPDF. Install pymupdf.") from exc

    try:
        with fitz.open(stream=content, filetype="pdf") as document:
            return "\n".join(page.get_text("text") for page in document)
    except Exception as exc:
        raise ExtractionError("Unable to extract text from PDF file.") from exc


def _extract_docx(content: bytes) -> str:
    try:
        import docx2txt
    except ImportError as exc:
        raise ExtractionError("DOCX support requires docx2txt.") from exc

    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as temp_file:
            temp_file.write(content)
            temp_path = temp_file.name
        return docx2txt.process(temp_path) or ""
    except Exception as exc:
        raise ExtractionError("Unable to extract text from DOCX file.") from exc
    finally:
        if temp_path:
            Path(temp_path).unlink(missing_ok=True)


def _decode_text(content: bytes, extension: str) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExtractionError(f"Unable to decode {extension} file as UTF-8.") from exc


def extract_text(filename: str, content: bytes) -> str:
    """Extract plain text from a supported uploaded file."""
    if not filename or not filename.strip():
        raise ExtractionError("Filename is required.")
    if not content:
        raise ExtractionError("Uploaded file is empty.")

    extension = Path(filename).suffix.lower()

    if extension == ".pdf":
        text = _extract_pdf(content)
    elif extension == ".docx":
        text = _extract_docx(content)
    elif extension in TEXT_EXTENSIONS:
        text = _decode_text(content, extension)
    else:
        supported = ", ".join(sorted({".pdf", ".docx", *TEXT_EXTENSIONS}))
        raise ExtractionError(
            f"Unsupported file type '{extension}'. Supported: {supported}."
        )

    cleaned = text.strip()
    if not cleaned:
        raise ExtractionError("No readable text found in the uploaded file.")

    logger.info("Extracted %d characters from '%s'", len(cleaned), filename)
    return cleaned