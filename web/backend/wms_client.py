"""Client for the WMS web API (Serenity, ASP.NET Kestrel).

Signs in with the WMS user's name and password, keeps the session cookie, and re-signs in once when the WMS says the
session has ended. The password is only ever passed in by the caller and is never logged, returned or put in an error.
"""

from __future__ import annotations

import logging
import threading

log = logging.getLogger("uvicorn.error")

import httpx

CREATE_PATH = "/Services/Material/MasterRecord/Create"
LOGIN_PATH = "/Account/Login"
UOM_IDS = {"EA": 1}
AUTH_COOKIE_PART = "AspNetAuth"
CSRF_COOKIE = "CSRF-TOKEN"


class WmsError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


BODY_CHARS = 300


def _clip(text: str) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= BODY_CHARS else text[:BODY_CHARS] + "…"


def _error_message(response: httpx.Response) -> str | None:
    """The error text a response carries, or None when it carries none.

    Serenity sends {"Error": {"Code", "Message"}}. ASP.NET model validation sends ProblemDetails with "errors".
    Anything else that is JSON is searched for a message field; a body that is not JSON is not read here.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    error = body.get("Error", body.get("error"))
    if isinstance(error, dict):
        message = error.get("Message") or error.get("message") or error.get("Code") or error.get("code")
        details = error.get("Details") or error.get("details")
        if message:
            text = str(message)
            if details and str(details) not in text:
                text += " (" + _clip(str(details)) + ")"
            return text
    if isinstance(error, str) and error:
        return error
    errors = body.get("errors")
    if isinstance(errors, dict) and errors:
        parts = []
        for field, items in errors.items():
            text = "; ".join(str(item) for item in items) if isinstance(items, list) else str(items)
            parts.append(f"{field}: {text}" if field else text)
        title = body.get("title")
        return (f"{title}: " if title else "") + " | ".join(parts)
    for key in ("Message", "message", "detail", "title"):
        if isinstance(body.get(key), str) and body[key]:
            return body[key]
    return None


def _body_text(response: httpx.Response) -> str:
    """What the WMS said, for showing to the user: its error message, else the start of the body."""
    message = _error_message(response)
    if message:
        return message
    text = _clip(response.text)
    return text or "empty answer"


DUPLICATE_WORDS = ("already exist", "duplicate", "unique", "already in use", "already taken", "already used")


def _is_duplicate(text: str) -> bool:
    lowered = (text or "").lower()
    return any(word in lowered for word in DUPLICATE_WORDS)


def _log_answer(step: str, response: httpx.Response, password: str) -> None:
    """Record the status and body of a WMS answer. The password is blanked out if the WMS ever echoed it."""
    body = _clip(response.text)
    if password:
        body = body.replace(password, "***")
    log.warning("WMS %s answered HTTP %s: %s", step, response.status_code, body or "(empty body)")


def _ended(response: httpx.Response) -> bool:
    """True when the WMS answered as it does for a call without a valid session."""
    if response.status_code in (401, 403):
        return True
    if 300 <= response.status_code < 400:
        return LOGIN_PATH.lower() in (response.headers.get("location") or "").lower()
    return False


class WmsSession:
    def __init__(self, base_url: str, username: str, password: str, timeout: float = 10.0) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.username = (username or "").strip()
        self._password = password or ""
        self._lock = threading.RLock()
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout, follow_redirects=False)
        self._signed_in = False

    def close(self) -> None:
        self._client.close()

    def _csrf(self) -> str:
        value = ""
        for cookie in self._client.cookies.jar:
            if cookie.name == CSRF_COOKIE and cookie.value:
                value = cookie.value
        return value

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-CSRF-TOKEN": self._csrf(),
            "X-Requested-With": "XMLHttpRequest",
        }

    def _has_session(self) -> bool:
        return any(AUTH_COOKIE_PART in cookie.name and cookie.value for cookie in self._client.cookies.jar)

    def _where(self) -> str:
        return self.base_url or "the WMS"

    def login(self) -> None:
        if not self.base_url:
            raise WmsError(400, "The WMS address is not set. Add it on Connect.")
        if not self.username or not self._password:
            raise WmsError(400, "The WMS user name and password are not set. Add them on Connect.")
        with self._lock:
            self._client.cookies.clear()
            self._signed_in = False
            try:
                # The first GET hands out the CSRF cookie that the sign-in and every later call send back.
                self._client.get(LOGIN_PATH, headers={"Accept": "text/html"}, follow_redirects=True)
                response = self._client.post(
                    LOGIN_PATH,
                    json={"Username": self.username, "Password": self._password},
                    headers=self._headers(),
                )
            except httpx.HTTPError as exc:
                log.warning("WMS sign-in could not connect to %s: %s", self._where(), type(exc).__name__)
                raise WmsError(503, f"Could not connect to the WMS at {self._where()} to sign in ({type(exc).__name__})") from exc
            message = _error_message(response)
            if response.status_code >= 400 or message:
                _log_answer("sign-in", response, self._password)
                said = _body_text(response)
                if response.status_code == 400 and not message and ("csrf" in said.lower() or "antiforgery" in said.lower() or not self._csrf()):
                    raise WmsError(502, f"The WMS refused the sign-in (HTTP 400), probably the CSRF token: {said}")
                raise WmsError(
                    401 if response.status_code in (400, 401, 403) else 502,
                    f"The WMS sign-in failed (HTTP {response.status_code}): {said}",
                )
            if 300 <= response.status_code < 400:
                _log_answer("sign-in", response, self._password)
                raise WmsError(502, f"The WMS sign-in was redirected (HTTP {response.status_code}) to {response.headers.get('location') or 'another page'}")
            if not self._has_session():
                _log_answer("sign-in", response, self._password)
                raise WmsError(502, f"The WMS answered the sign-in (HTTP {response.status_code}) but did not start a session (no .AspNetAuth cookie)")
            self._signed_in = True

    def call(self, path: str, body: dict) -> dict:
        """POST a service call. Signs in first if needed, and once more if the WMS says the session has ended."""
        with self._lock:
            if not self._signed_in:
                self.login()
            response = self._post(path, body)
            if _ended(response):
                self.login()
                response = self._post(path, body)
                if _ended(response):
                    _log_answer("create after signing in again", response, self._password)
                    raise WmsError(
                        401,
                        f"The WMS refused the create even after signing in again (HTTP {response.status_code}). "
                        "The session or the CSRF token was not accepted. Check the WMS user on Connect.",
                    )
        message = _error_message(response)
        if response.status_code >= 400 or message or 300 <= response.status_code < 400:
            _log_answer("create", response, self._password)
            said = _body_text(response)
            if 300 <= response.status_code < 400:
                said = "redirected to " + (response.headers.get("location") or "another page")
            text = f"The WMS refused the create (HTTP {response.status_code}): {said}"
            if response.status_code == 400 and not message and ("csrf" in said.lower() or "antiforgery" in said.lower()):
                text = f"The WMS refused the create (HTTP 400) because of the CSRF token: {said}"
            if _is_duplicate(said):
                text += ". An item with this material number, SKU code or barcode probably already exists in the WMS. Delete the old item in the WMS, or use a different code or barcode."
            raise WmsError(502, text)
        try:
            data = response.json()
        except ValueError as exc:
            _log_answer("create", response, self._password)
            raise WmsError(502, f"The WMS create answered HTTP {response.status_code}, but not with JSON: {_clip(response.text) or 'empty answer'}") from exc
        return data if isinstance(data, dict) else {"result": data}

    def _post(self, path: str, body: dict) -> httpx.Response:
        try:
            return self._client.post(path, json=body, headers=self._headers())
        except httpx.HTTPError as exc:
            log.warning("WMS create could not connect to %s: %s", self._where(), type(exc).__name__)
            raise WmsError(503, f"Could not connect to the WMS at {self._where()} to create the product ({type(exc).__name__})") from exc


_cache_lock = threading.Lock()
_cached: tuple[tuple[str, str, str], WmsSession] | None = None


def session_for(settings: dict) -> WmsSession:
    """One shared session per set of WMS settings, so the sign-in is reused between calls."""
    global _cached
    key = (str(settings.get("wms_base_url") or ""), str(settings.get("wms_username") or ""), str(settings.get("wms_password") or ""))
    with _cache_lock:
        if _cached is not None and _cached[0] == key:
            return _cached[1]
        if _cached is not None:
            _cached[1].close()
        session = WmsSession(*key)
        _cached = (key, session)
        return session


def test_login(base_url: str, username: str, password: str) -> dict:
    session = WmsSession(base_url, username, password)
    try:
        session.login()
    except WmsError as exc:
        return {"ok": False, "detail": exc.message}
    finally:
        session.close()
    return {"ok": True, "detail": f"Signed in to the WMS as {username.strip()}"}


def material_body(
    *,
    material_number: str,
    description: str,
    category_id: str,
    uom_code: str,
    uom_id: int,
    barcode: str,
    sku_code: str,
) -> dict:
    """The body of Material/MasterRecord/Create, in the shape the WMS web page sends."""
    return {
        "Entity": {
            "Picture": None,
            "MaterialNumber": material_number,
            "MaterialDescription": description,
            "MaterialTypeId": str(category_id),
            "UomId": "",
            "ExpiryControl": False,
            "ExpiryCriticalDays": None,
            "ExpiryWarningDays": None,
            "MinRemainingShelfLifeDays": None,
            "TotalShelfLifeDays": None,
            "MaterialSku": [
                {
                    "Sku": sku_code,
                    "Description": description,
                    "UomId": uom_id,
                    "UomCode": uom_code,
                    "QtyPerUom": 1,
                    "MaterialId": None,
                    "MaterialBarcode": [{"Barcode": barcode, "Description": ""}],
                }
            ],
        }
    }
