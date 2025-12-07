import os
import logging
from typing import Optional, Tuple
from urllib.parse import urlparse, unquote
from supabase import create_client

logger = logging.getLogger(__name__)


def _get_supabase_config() -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (url, key, bucket) from environment or (None, None, None)."""
    return (
        os.getenv("SUPABASE_URL"),
        os.getenv("SUPABASE_SERVICE_ROLE_KEY"),
        os.getenv("SUPABASE_BUCKET_CSV"),
    )


def _extract_storage_path(uploaded_url: str, bucket: str) -> str:
    """
    Convert various uploaded_url forms into the storage object path
    expected by Supabase.remove([...]).
    Handles:
      - public supabase URL: /storage/v1/object/public/{bucket}/path/to/file
      - URL-encoded paths
      - fallback to last path segment
      - already-provided paths (not starting with "http")
    """
    if not uploaded_url:
        return ""

    # If it's not an HTTP URL, treat value as already a path (best-effort)
    if not isinstance(uploaded_url, str) or not uploaded_url.startswith("http"):
        return str(uploaded_url).strip().lstrip("/")

    parsed = urlparse(uploaded_url)
    raw_path = unquote(parsed.path)  # decode %20 etc and remove query part
    raw_path = raw_path.lstrip("/")

    marker = "storage/v1/object/public/"
    # If the well-known marker exists, take what's after it
    if marker in raw_path:
        tail = raw_path.split(marker, 1)[1]  # "{bucket}/path/to/file" or similar

        # If bucket prefix present, remove it
        bucket_prefix = f"{bucket}/"
        if tail.startswith(bucket_prefix):
            return tail[len(bucket_prefix) :].strip().lstrip("/")

        # fallback: strip first path segment (likely the bucket) and return the rest
        parts = tail.split("/", 1)
        return parts[1] if len(parts) > 1 else parts[0]

    # No marker: fallback to the last segment of the path
    return raw_path.split("/")[-1].strip()


def _get_error_from_response(res) -> Optional[str]:
    """Extract 'error' or 'message' from Supabase remove() response."""
    if isinstance(res, dict):
        return res.get("error") or res.get("message")
    # some clients may return an object with attributes
    return getattr(res, "error", None) or getattr(res, "message", None)


def delete_supabase_file(uploaded_url: Optional[str]) -> bool:
    """
    Delete a file from the Supabase storage bucket given the uploaded URL.

    Returns True if the delete was successfully attempted, False otherwise.
    """
    if not uploaded_url:
        return False

    SUPABASE_URL, SUPABASE_KEY, SUPABASE_BUCKET = _get_supabase_config()
    if not (SUPABASE_URL and SUPABASE_KEY and SUPABASE_BUCKET):
        logger.debug("Supabase credentials or bucket missing; skipping delete")
        return False

    # Determine storage path (best-effort)
    path = _extract_storage_path(uploaded_url, SUPABASE_BUCKET)
    path = path.strip().lstrip("/")
    if not path:
        logger.debug(
            "Could not determine storage path from uploaded_url=%r", uploaded_url
        )
        return False

    logger.debug("Attempting to delete from bucket=%s path=%s", SUPABASE_BUCKET, path)

    try:
        client = create_client(SUPABASE_URL, SUPABASE_KEY)
        res = client.storage.from_(SUPABASE_BUCKET).remove([path])
    except Exception:
        logger.exception("Error creating Supabase client or deleting file")
        return False

    logger.debug("Supabase remove response: %r", res)
    error = _get_error_from_response(res)
    if error:
        logger.error("Supabase remove failed: %r", error)
        return False

    return True
