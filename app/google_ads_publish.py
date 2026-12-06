"""Google Ads OAuth + video publish (no developer token; sunset 2026-09-09)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from app.config import settings

ADS_SCOPES = ["https://www.googleapis.com/auth/adwords"]


def _allow_localhost_http() -> None:
    """oauthlib blocks http:// unless this is set; required for local redirect URIs."""
    redirect = (settings.google_oauth_redirect_uri or "").lower()
    if redirect.startswith("http://localhost") or redirect.startswith("http://127.0.0.1"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"


@dataclass
class PublishResult:
    youtube_video_id: str
    youtube_url: str
    asset_resource_name: str
    upload_resource_name: str
    video_title: str
    customer_id: str
    published_at: str


class GoogleAdsConfigError(RuntimeError):
    pass


class GoogleAdsAuthError(RuntimeError):
    pass


class GoogleAdsPublishError(RuntimeError):
    pass


def _normalize_customer_id(raw: str) -> str:
    return "".join(ch for ch in (raw or "") if ch.isdigit())


def customer_id() -> str:
    cid = _normalize_customer_id(settings.google_ads_customer_id)
    if len(cid) != 10:
        raise GoogleAdsConfigError("GOOGLE_ADS_CUSTOMER_ID must be a 10-digit Ads customer id")
    return cid


def login_customer_id() -> Optional[str]:
    raw = _normalize_customer_id(settings.google_ads_login_customer_id)
    return raw or None


def _client_secrets_path() -> Path:
    path = Path(settings.google_oauth_client_secrets_file or "").expanduser()
    if not path.is_file():
        raise GoogleAdsConfigError(
            "GOOGLE_OAUTH_CLIENT_SECRETS_FILE is missing or not a file. "
            "Point it at your Google OAuth web client JSON."
        )
    return path


def _token_path() -> Path:
    path = Path(settings.google_oauth_token_file).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def load_oauth_client_config() -> dict[str, Any]:
    data = json.loads(_client_secrets_path().read_text())
    if "web" not in data and "installed" not in data:
        raise GoogleAdsConfigError("OAuth client JSON must contain a 'web' or 'installed' block")
    return data


def _oauth_session_path() -> Path:
    path = _token_path().parent / "oauth_session.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def build_oauth_flow(*, state: Optional[str] = None, code_verifier: Optional[str] = None) -> Flow:
    kwargs: dict[str, Any] = {"state": state} if state else {}
    if code_verifier:
        kwargs["code_verifier"] = code_verifier
        kwargs["autogenerate_code_verifier"] = False
    else:
        kwargs["autogenerate_code_verifier"] = True
    flow = Flow.from_client_secrets_file(
        str(_client_secrets_path()),
        scopes=ADS_SCOPES,
        **kwargs,
    )
    flow.redirect_uri = settings.google_oauth_redirect_uri
    return flow


def save_oauth_session(*, state: str, code_verifier: str) -> None:
    _oauth_session_path().write_text(
        json.dumps({"state": state, "code_verifier": code_verifier}, indent=2)
    )


def load_oauth_session() -> Optional[dict[str, str]]:
    path = _oauth_session_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    state = data.get("state")
    verifier = data.get("code_verifier")
    if not state or not verifier:
        return None
    return {"state": str(state), "code_verifier": str(verifier)}


def clear_oauth_session() -> None:
    path = _oauth_session_path()
    if path.is_file():
        path.unlink()
    # Legacy single-state file from earlier builds
    legacy = _token_path().parent / "oauth_state.txt"
    if legacy.is_file():
        legacy.unlink()


def authorization_url(state: str) -> str:
    """Start OAuth and persist PKCE code_verifier for the callback exchange."""
    _allow_localhost_http()
    flow = build_oauth_flow(state=state)
    url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
    )
    verifier = getattr(flow, "code_verifier", None)
    if not verifier:
        raise GoogleAdsAuthError("OAuth flow did not generate a PKCE code_verifier")
    save_oauth_session(state=state, code_verifier=verifier)
    return url


def exchange_code_for_token(
    code: str,
    state: Optional[str] = None,
    authorization_response: Optional[str] = None,
) -> Credentials:
    session = load_oauth_session()
    if not session:
        raise GoogleAdsAuthError(
            "Missing OAuth PKCE session. Click Connect Google Ads again from the start."
        )
    if state and session["state"] != state:
        raise GoogleAdsAuthError("Invalid OAuth state. Click Connect Google Ads again.")
    _allow_localhost_http()
    flow = build_oauth_flow(state=session["state"], code_verifier=session["code_verifier"])
    # Prefer full callback URL so PKCE + redirect_uri match exactly.
    if authorization_response:
        flow.fetch_token(authorization_response=authorization_response)
    else:
        flow.fetch_token(code=code)
    creds = flow.credentials
    save_credentials(creds)
    clear_oauth_session()
    return creds


def save_credentials(creds: Credentials) -> None:
    payload = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": list(creds.scopes or ADS_SCOPES),
        "expiry": creds.expiry.isoformat() if creds.expiry else None,
    }
    path = _token_path()
    path.write_text(json.dumps(payload, indent=2))
    path.chmod(0o600)


def load_credentials(*, refresh_if_needed: bool = True) -> Optional[Credentials]:
    path = _token_path()
    if not path.is_file():
        return None
    data = json.loads(path.read_text())
    creds = Credentials(
        token=data.get("token"),
        refresh_token=data.get("refresh_token"),
        token_uri=data.get("token_uri") or "https://oauth2.googleapis.com/token",
        client_id=data.get("client_id"),
        client_secret=data.get("client_secret"),
        scopes=data.get("scopes") or ADS_SCOPES,
    )
    if refresh_if_needed and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        save_credentials(creds)
    return creds


def is_connected() -> bool:
    try:
        creds = load_credentials(refresh_if_needed=False)
    except Exception:
        return False
    return bool(creds and creds.refresh_token)


def disconnect() -> bool:
    path = _token_path()
    if path.is_file():
        path.unlink()
        return True
    return False


def _google_ads_client():
    try:
        from google.ads.googleads.client import GoogleAdsClient
    except ImportError as exc:
        raise GoogleAdsConfigError(
            "google-ads package is not installed. Rebuild the API image / pip install google-ads."
        ) from exc

    creds = load_credentials(refresh_if_needed=True)
    if not creds or not creds.refresh_token:
        raise GoogleAdsAuthError("Google Ads is not connected. Complete OAuth first.")
    if not creds.valid:
        raise GoogleAdsAuthError("Google Ads OAuth token is invalid. Reconnect Google Ads.")

    config: dict[str, Any] = {
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "refresh_token": creds.refresh_token,
        "use_proto_plus": True,
    }
    login_id = login_customer_id()
    if login_id:
        config["login_customer_id"] = login_id
    # developer_token intentionally omitted (sunset 2026-09-09)
    return GoogleAdsClient.load_from_dict(config)


def _safe_title(brand: str, product: str, job_id: str) -> str:
    base = " · ".join(p for p in [brand.strip(), product.strip()] if p) or f"Remixer ad {job_id[:8]}"
    cleaned = base.replace("<", "").replace(">", "").strip()
    return cleaned[:100] or f"Remixer ad {job_id[:8]}"


def _poll_upload_until_ready(client, cid: str, upload_resource_name: str, *, timeout_sec: int = 300) -> str:
    ga_service = client.get_service("GoogleAdsService")
    query = (
        "SELECT you_tube_video_upload.resource_name, "
        "you_tube_video_upload.video_id, "
        "you_tube_video_upload.state "
        "FROM you_tube_video_upload "
        f"WHERE you_tube_video_upload.resource_name = '{upload_resource_name}'"
    )
    deadline = time.time() + timeout_sec
    last_state = "UNKNOWN"
    while time.time() < deadline:
        stream = ga_service.search_stream(customer_id=cid, query=query)
        for batch in stream:
            for row in batch.results:
                upload = row.you_tube_video_upload
                state_name = upload.state.name if hasattr(upload.state, "name") else str(upload.state)
                last_state = state_name
                if state_name == "PROCESSED" and upload.video_id:
                    return upload.video_id
                if state_name in {"FAILED", "REJECTED"}:
                    raise GoogleAdsPublishError(f"YouTube upload ended in state {state_name}")
        time.sleep(3)
    raise GoogleAdsPublishError(f"Timed out waiting for YouTube processing (last state={last_state})")


def _create_youtube_video_asset(client, cid: str, youtube_video_id: str, title: str) -> str:
    asset_service = client.get_service("AssetService")
    operation = client.get_type("AssetOperation")
    asset = operation.create
    asset.name = title[:100]
    asset.youtube_video_asset.youtube_video_id = youtube_video_id
    asset.youtube_video_asset.youtube_video_title = title[:100]
    response = asset_service.mutate_assets(customer_id=cid, operations=[operation])
    return response.results[0].resource_name


def publish_mp4_to_google_ads(
    *,
    video_path: Path,
    brand: str = "",
    product: str = "",
    job_id: str = "",
    description: str = "",
) -> PublishResult:
    if not video_path.is_file():
        raise GoogleAdsPublishError(f"Rendered MP4 not found: {video_path}")

    cid = customer_id()
    client = _google_ads_client()
    title = _safe_title(brand, product, job_id or "job")
    desc = (description or f"Agentic remix for {title}").replace("<", "").replace(">", "")[:5000]

    yt_service = client.get_service("YouTubeVideoUploadService")
    create_req = client.get_type("CreateYouTubeVideoUploadRequest")
    create_req.customer_id = cid
    create_req.you_tube_video_upload.video_title = title
    create_req.you_tube_video_upload.video_description = desc
    create_req.you_tube_video_upload.video_privacy = client.enums.YouTubeVideoPrivacyEnum.UNLISTED

    # AI-generated disclosure when the API version exposes it (v26+).
    try:
        meta = create_req.you_tube_video_upload.video_content_metadata
        meta.generative_content_disclosure = (
            client.enums.YouTubeVideoUploadGenerativeContentDisclosureEnum.GENERATIVE_CONTENT
        )
    except Exception:
        pass

    upload_session = yt_service.create_you_tube_video_upload(request=create_req)
    with open(video_path, "rb") as stream:
        response = upload_session.upload(stream)
    upload_resource_name = response.resource_name

    youtube_video_id = _poll_upload_until_ready(client, cid, upload_resource_name)
    asset_resource_name = _create_youtube_video_asset(client, cid, youtube_video_id, title)

    return PublishResult(
        youtube_video_id=youtube_video_id,
        youtube_url=f"https://www.youtube.com/watch?v={youtube_video_id}",
        asset_resource_name=asset_resource_name,
        upload_resource_name=upload_resource_name,
        video_title=title,
        customer_id=cid,
        published_at=datetime.now(timezone.utc).isoformat(),
    )


def auth_status() -> dict[str, Any]:
    connected = is_connected()
    secrets_ok = False
    try:
        secrets_ok = _client_secrets_path().is_file()
    except GoogleAdsConfigError:
        secrets_ok = False
    return {
        "connected": connected,
        "customer_id": _normalize_customer_id(settings.google_ads_customer_id) or None,
        "login_customer_id": login_customer_id(),
        "oauth_client_configured": secrets_ok,
        "redirect_uri": settings.google_oauth_redirect_uri,
        "developer_token_required": False,
    }
