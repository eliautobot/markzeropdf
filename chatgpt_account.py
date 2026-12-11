"""Local Sign in with ChatGPT. Only profile display information crosses the UI boundary."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from store import DATA, Problem

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN_URL = ISSUER + "/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = "openid profile email offline_access resource.invoke " + PLAN_SCOPE
DYNAMIC = "dynamic_agent_client"


def provider_problem(code, status):
    messages = {
        "invalid_grant": "Your ChatGPT session expired. Sign in again.",
        "subscription_sharing_user_not_eligible": "This ChatGPT account or workspace is ineligible for plan usage.",
        "subscription_sharing_usage_limit_exceeded": "Your ChatGPT usage limit was reached. Check Manage usage.",
        "subscription_sharing_usage_unavailable": "OpenAI could not check plan usage. Try again later.",
        "subscription_sharing_unsupported_capability": "The selected model or plan does not support this request.",
    }
    return Problem(messages.get(code, {
        401: "ChatGPT authorization expired. Sign in again.",
        403: "ChatGPT denied this request. Check plan permissions.",
        429: "ChatGPT is rate-limiting requests. Try again later.",
    }.get(status, f"OpenAI could not complete the request (HTTP {status}).")), 502)


def remote(url, *, form=None, body=None, token=None, stream=False):
    headers = {"Accept": "text/event-stream" if stream else "application/json"}
    data = None
    if token:
        headers["Authorization"] = "Bearer " + token
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(form).encode()
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    try:
        response = urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=90)
        if stream:
            return response
        with response:
            payload = response.read()
            return json.loads(payload) if payload else {}
    except urllib.error.HTTPError as exc:
        with exc:
            try:
                detail = json.loads(exc.read(65536)).get("error")
            except (ValueError, AttributeError):
                detail = None
        code = detail.get("code") if isinstance(detail, dict) else detail
        raise provider_problem(code, exc.code) from None
    except (OSError, ValueError):
        raise Problem("OpenAI is unreachable or returned an unreadable response.", 502) from None


def validate_identity(token, client_id, nonce):
    import jwt
    try:
        key = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json", timeout=15).get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=["RS256"], audience=client_id, issuer=ISSUER,
                            options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]})
        if not secrets.compare_digest(claims["nonce"], nonce) or claims.get("azp", client_id) != client_id:
            raise ValueError()
        return claims
    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        raise Problem("OpenAI sign-in identity could not be verified.", 403) from None


def data_protection():
    """Windows protection for saved sign-ins. A missing package gets a plain instruction instead of a crash."""
    try:
        import win32crypt
    except ImportError:
        raise Problem("Saving assistant connections on Windows needs the pywin32 package. Run python -m pip install -r requirements.txt", 422) from None
    return win32crypt


class Account:
    def __init__(self, path=None, host=None):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
        instance = hashlib.sha256(str(DATA).encode()).hexdigest()[:16]
        self.path = Path(path) if path else local / "MarkZeroPDF" / instance / "profiles.bin"
        self.host = host
        self.lock = threading.RLock()
        self.pending = {}
        self.generation = 0

    def read(self):
        if not self.path.exists():
            return {"profiles": {}, "selected": "", "host": self.host or "urn:uuid:" + str(uuid.uuid4())}
        data = self.path.read_bytes()
        if os.name == "nt":
            data = data_protection().CryptUnprotectData(data, None, None, None, 1)[1]
        return json.loads(data)

    def save(self, state):
        raw = json.dumps(state).encode()
        if os.name == "nt":
            raw = data_protection().CryptProtectData(raw, "MarkZeroPDF", None, None, None, 1)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            except BaseException:
                f.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def status(self):
        with self.lock:
            state = self.read()
            p = state["profiles"].get(state["selected"], {})
            return {"signed_in": bool(p.get("access_token")), "sharing": bool(p.get("access_token") and PLAN_SCOPE in p["scopes"]),
                    "selected": state["selected"], "accounts": [{"id": k, "label": v["label"]} for k, v in state["profiles"].items()]}

    def start(self, callback, profile):
        with self.lock:
            state = self.read()
            self.save(state)
            if profile and profile not in state["profiles"]:
                raise Problem("Unknown ChatGPT registration")
            nonce, verifier, csrf = (secrets.token_urlsafe(48) for _ in range(3))
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            self.pending = {csrf: (time.monotonic()+600, callback, profile, nonce, verifier)}
            params = dict(client_id=profile or DYNAMIC, ext_agent_host_id=state["host"], response_type="code",
                          redirect_uri=callback, scope=SCOPES, resource=RESOURCE, state=csrf, nonce=nonce,
                          code_challenge_method="S256", code_challenge=challenge)
            if profile:
                if PLAN_SCOPE not in state["profiles"][profile].get("scopes", []):
                    params["prompt"] = "consent"
            else:
                params["agent_name_hint"] = "MarkZeroPDF"
            return {"url": AUTHORIZE + "?" + urllib.parse.urlencode(params)}

    def awaits(self, state):
        """Whether a sign-in started here waits for the answer that carries this state."""
        if not isinstance(state, str) or not state:
            return False
        with self.lock:
            entry = self.pending.get(state)
            return bool(entry and time.monotonic() <= entry[0])

    def finish(self, query):
        with self.lock:
            entry = self.pending.pop(query.get("state", ""), None)
            if not entry or time.monotonic() > entry[0]:
                raise Problem("This sign-in attempt expired or was replaced. Start again.", 403)
            _, callback, profile, nonce, verifier = entry
            if query.get("error"):
                raise Problem("ChatGPT sign-in was declined or canceled.")
            client = query.get("client_id") or profile
            if not client or client == DYNAMIC or (profile and client != profile) or not query.get("code"):
                raise Problem("OpenAI returned an incomplete registration.", 403)
            tokens = remote(TOKEN_URL, form=dict(grant_type="authorization_code", client_id=client, code=query["code"],
                             code_verifier=verifier, redirect_uri=callback, resource=RESOURCE))
            claims = validate_identity(tokens.get("id_token", ""), client, nonce)
            state = self.read()
            prior = state["profiles"].get(client)
            if prior and claims["sub"] != prior["sub"]:
                raise Problem("The selected registration belongs to a different account.", 403)
            state["profiles"][client] = dict(sub=claims["sub"], label=claims.get("email") or claims.get("name") or claims["sub"],
                access_token=tokens["access_token"], refresh_token=tokens.get("refresh_token"), id_token=tokens["id_token"],
                scopes=tokens.get("scope", "").split(), expires=time.time()+int(tokens["expires_in"]))
            state["selected"] = client
            self.save(state)
            self.generation += 1

    def logout(self):
        with self.lock:
            self.pending.clear()
            state = self.read()
            client = state["selected"]
            p = state["profiles"].get(client, {})
            warning = ""
            if p.get("refresh_token"):
                try:
                    metadata = remote(ISSUER + "/.well-known/openid-configuration")
                    endpoint = metadata["revocation_endpoint"]
                    if urllib.parse.urlsplit(endpoint).scheme != "https" or urllib.parse.urlsplit(endpoint).netloc != "auth.openai.com":
                        raise Problem("Unrecognized revocation endpoint")
                    remote(endpoint, form=dict(token=p["refresh_token"], token_type_hint="refresh_token", client_id=client))
                except (Problem, KeyError):
                    warning = "Signed out locally. Disconnect MarkZeroPDF in ChatGPT settings to revoke remote access."
            for key in ("access_token", "refresh_token", "id_token"):
                p.pop(key, None)
            self.save(state)
            self.generation += 1
            return {"message": warning or "Signed out of ChatGPT."}

    def token(self, generation=None):
        with self.lock:
            state = self.read()
            client = state["selected"]
            p = state["profiles"].get(client, {})
            if generation is not None and self.generation != generation:
                raise Problem("Account changed during the run.", 409)
            if not p.get("access_token") or PLAN_SCOPE not in p["scopes"]:
                raise Problem("Connect ChatGPT and enable plan usage first.", 409)
            if p["expires"] <= time.time() + 60:
                if not p.get("refresh_token"):
                    raise Problem("Sign in to ChatGPT again.", 409)
                t = remote(TOKEN_URL, form=dict(grant_type="refresh_token", client_id=client, resource=RESOURCE,
                                                refresh_token=p["refresh_token"]))
                p.update(access_token=t["access_token"], refresh_token=t.get("refresh_token", p["refresh_token"]),
                         expires=time.time()+int(t["expires_in"]), scopes=t["scope"].split() if "scope" in t else p["scopes"])
                self.save(state)
                if PLAN_SCOPE not in p["scopes"]:
                    raise Problem("ChatGPT plan usage permission was withdrawn.", 409)
            return p["access_token"]

    def models(self):
        result = remote(RESOURCE + "/models", token=self.token())
        models=[]
        for m in result.get("models",[]):
            if m.get("visibility")!="list" or not m.get("slug"):continue
            levels=m.get("supported_reasoning_levels") or m.get("supported_reasoning_efforts") or []
            values=[v.get("effort") if isinstance(v,dict) else v for v in levels]
            models.append({"id":m["slug"],"label":m.get("display_name") or m["slug"],
                           "efforts":[v for v in values if isinstance(v,str)],"default_effort":m.get("default_reasoning_level")})
        return models

