"""Client for the WMS web API (Serenity, ASP.NET Kestrel).

Signs in with the WMS user's name and password, keeps the session cookie, and re-signs in once when the WMS says the
session has ended. The password is only ever passed in by the caller and is never logged, returned or put in an error.
"""

from __future__ import annotations

import threading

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


def _error_message(response: httpx.Response) -> str | None:
    """The Serenity error text of a response, or None when it carries none."""
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict) and isinstance(body.get("Error"), dict):
        error = body["Error"]
        message = error.get("Message") or error.get("Code")
        if message:
            return str(message)
    return None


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
                raise WmsError(503, f"WMS not reachable at {self._where()} ({type(exc).__name__})") from exc
            message = _error_message(response)
            if response.status_code >= 400 or message:
                raise WmsError(
                    401 if response.status_code in (400, 401, 403) else 502,
                    "The WMS did not accept the sign-in: " + (message or f"HTTP {response.status_code}"),
                )
            if not self._has_session():
                raise WmsError(502, "The WMS answered the sign-in but did not start a session")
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
                    raise WmsError(401, "The WMS refused the call even after signing in again")
        message = _error_message(response)
        if response.status_code >= 400 or message:
            raise WmsError(502, message or f"The WMS answered HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise WmsError(502, "The WMS answer was not JSON") from exc
        return data if isinstance(data, dict) else {"result": data}

    def _post(self, path: str, body: dict) -> httpx.Response:
        try:
            return self._client.post(path, json=body, headers=self._headers())
        except httpx.HTTPError as exc:
            raise WmsError(503, f"WMS not reachable at {self._where()} ({type(exc).__name__})") from exc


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
