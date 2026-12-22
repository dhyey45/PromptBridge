"""BriefReady: secure, local-first project request review server.

Core analysis is deterministic and works offline. Uploaded documents are parsed in memory.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote
from ipaddress import ip_address
from socket import getaddrinfo
from collections import defaultdict, deque
from threading import Lock, BoundedSemaphore
from datetime import datetime, timezone
import io, json, mimetypes, os, re, time, zipfile, xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
STATIC = (ROOT / "static").resolve()
MAX_UPLOAD = 12 * 1024 * 1024
MAX_SOURCE_CHARS = 180_000
MAX_BODY = 220_000
MAX_DOCX_MEMBERS = 300
MAX_DOCX_EXPANDED = 24 * 1024 * 1024
MAX_CONCURRENT = 24
TRUSTED_PROVIDER_HOSTS = {"api.openai.com", "openrouter.ai", "api.groq.com", "api.together.xyz", "api.deepseek.com", "api.mistral.ai"}
RATE_LOCK = Lock()
RATE = defaultdict(deque)
RATE_LIMIT = 45
RATE_WINDOW = 60

VAGUE_TERMS = {
    "modern": "Define the visual style, references, and measurable design expectations.",
    "simple": "Specify the exact user flow and what should be excluded.",
    "easy": "Define the user skill level and the steps that should be easy.",
    "user-friendly": "Specify accessibility, navigation, and usability expectations.",
    "intuitive": "Describe the expected user actions and success criteria.",
    "quickly": "Provide a target date or delivery timeline.",
    "asap": "Provide a specific deadline and priority.",
    "fast": "Define a measurable performance target or response time.",
    "secure": "Specify the security controls, threat model, and compliance needs.",
    "scalable": "Specify expected users, traffic, data volume, and growth targets.",
    "robust": "Define failure cases, reliability targets, and recovery expectations.",
    "high quality": "Define acceptance criteria and quality measures.",
    "cheap": "Set a budget range or cost ceiling.",
    "affordable": "Set a budget range and cost constraints.",
    "professional": "Provide brand guidelines, tone references, or examples.",
    "etc": "Replace the open-ended list with the complete required scope.",
    "and so on": "List the remaining expected items explicitly.",
}
FIELD_SPECS = [
    ("Deliverables", r"\b(website|web app|mobile app|application|dashboard|report|document|prototype|api|portal|system|platform|landing page|e-commerce|ecommerce)\b", "What exact outputs or artefacts must be delivered?"),
    ("Features", r"\b(login|sign.?up|search|filter|payment|checkout|upload|download|notification|chat|booking|analytics|admin|dashboard|integration|authentication|registration)\b", "Which features and user actions are in scope?"),
    ("Deadline", r"\b(by|before|deadline|due|within|week|month|day|date|asap|quickly)\b", "What is the target delivery date and are there milestone dates?"),
    ("Budget", r"\b(budget|cost|price|₹|\$|usd|inr|fee)\b", "What is the approved budget or cost range?"),
    ("Content & assets", r"\b(content|copy|text|image|photo|video|logo|asset|data|provided|supply)\b", "Who will provide the content, images, data, and brand assets?"),
    ("Platform & constraints", r"\b(ios|android|windows|linux|web|browser|mobile|desktop|wordpress|react|python|framework|technology|stack|host|hosting)\b", "Which platforms, browsers, technologies, or constraints are required?"),
    ("Acceptance criteria", r"\b(acceptance|success criteria|definition of done|complete when|approved|test case|performance|uptime)\b", "How will the client decide that the work is complete and acceptable?"),
    ("Ownership & responsibilities", r"\b(client|customer|team|developer|designer|owner|responsible|maintain|support|handover)\b", "Who is responsible for approvals, content, testing, hosting, and maintenance?"),
]


def extract_document(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".txt":
        return data.decode("utf-8-sig", errors="replace")
    if ext == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                if len(infos) > MAX_DOCX_MEMBERS or sum(x.file_size for x in infos) > MAX_DOCX_EXPANDED:
                    raise ValueError("DOCX contains too much expanded content.")
                if any(x.file_size > MAX_DOCX_EXPANDED for x in infos):
                    raise ValueError("DOCX contains an oversized component.")
                xml = z.read("word/document.xml")
            root = ET.fromstring(xml)
        except (zipfile.BadZipFile, KeyError, ET.ParseError):
            raise ValueError("The DOCX file is invalid or incomplete.")
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        paras = []
        for p in root.findall(".//w:p", ns):
            parts = []
            for node in p.iter():
                if node.tag == "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t": parts.append(node.text or "")
                elif node.tag == "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tab": parts.append("\t")
                elif node.tag.endswith(("}br", "}cr")): parts.append("\n")
            paras.append("".join(parts))
        return "\n".join(paras)
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ValueError("PDF extraction requires pypdf. Run install.bat first.") from exc
        try:
            reader = PdfReader(io.BytesIO(data), strict=True)
            if reader.is_encrypted: raise ValueError("Password-protected PDFs are not supported.")
            if len(reader.pages) > 150: raise ValueError("PDF exceeds the 150-page processing limit.")
            return "\n".join((page.extract_text() or "") for page in reader.pages)
        except ValueError: raise
        except Exception as exc: raise ValueError("Could not safely parse this PDF.") from exc
    raise ValueError("Choose a .txt, .pdf, or .docx file.")


def split_sentences(text: str) -> list[str]:
    # Preserve source sentence text so evidence can be checked exactly by the user.
    chunks = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [re.sub(r"\s+", " ", x).strip() for x in chunks if x.strip()]


def analyze_request(source: str) -> dict:
    source = source.strip()
    if len(source) < 12:
        raise ValueError("Please enter a project request with at least 12 characters.")
    sentences = split_sentences(source)
    findings, vague_hits = [], []
    for sentence in sentences:
        hits = []
        low = sentence.lower()
        for term, guidance in VAGUE_TERMS.items():
            if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", low):
                hits.append({"term": term, "guidance": guidance})
        if hits:
            vague_hits.extend([{"term": h["term"], "evidence": sentence, "guidance": h["guidance"]} for h in hits])
        # Statements with vague language or uncertainty are not promoted to confirmed.
        uncertain = bool(hits) or bool(re.search(r"\b(maybe|perhaps|possibly|might|could|probably|approximately|around|some|various|as needed|tbd|not sure)\b", low))
        action_or_constraint = bool(re.search(r"\b(need|needs|must|should|build|create|develop|include|provide|deliver|support|allow|enable|require|will|shall|using|with|without|by|before|after|exclude|avoid|never|not)\b", low))
        negative_constraint = bool(re.search(r"\b(not|without|exclude|excluding|avoid|never|mustn't|shouldn't|cannot|can't)\b", low))
        if action_or_constraint:
            category = "Exclusions & constraints" if negative_constraint else next((name for name, pattern, _ in FIELD_SPECS if re.search(pattern, sentence, re.I)), "General requirement")
            findings.append({
                "text": sentence,
                "status": "unclear" if uncertain else ("constraint" if negative_constraint else "confirmed"),
                "evidence": sentence,
                "reason": "Vague or qualified wording needs clarification." if uncertain else ("Explicit exclusion or constraint; preserve it as a requirement." if negative_constraint else "Explicitly stated in the request."),
                "category": category,
            })

    # De-duplicate identical sentence findings while retaining source evidence.
    unique = {}
    for item in findings: unique[item["text"].lower()] = item
    findings = list(unique.values())[:80]

    missing = []
    for name, pattern, question in FIELD_SPECS:
        mentioned = bool(re.search(pattern, source, re.I))
        if not mentioned:
            missing.append({"field": name, "status": "missing", "question": question})

    # A vague item is also surfaced as an explicit clarification need.
    questions = []
    for hit in vague_hits:
        q = f"What does ‘{hit['term']}’ mean for this project? {hit['guidance']}"
        if q not in questions: questions.append(q)
    for item in missing:
        questions.append(item["question"])
    questions = questions[:12]

    confirmed = [x for x in findings if x["status"] == "confirmed"]
    unclear = [x for x in findings if x["status"] == "unclear"]
    constraints_found = [x for x in findings if x["status"] == "constraint"]
    deliverables = [x["text"] for x in confirmed if x["category"] == "Deliverables"]
    features = [x["text"] for x in confirmed if x["category"] == "Features"]
    constraints = [x["text"] for x in confirmed if x["category"] not in ("Deliverables", "Features")]
    brief = {
        "project_overview": confirmed[0]["text"] if confirmed else "To be confirmed — no explicit project objective was identified.",
        "deliverables": deliverables or ["To be confirmed"],
        "features_and_requirements": features or ["To be confirmed"],
        "constraints_and_context": constraints or ["To be confirmed"],
        "timeline": "To be confirmed" if any(x["field"] == "Deadline" for x in missing) else "See confirmed requirements above.",
        "budget": "To be confirmed" if any(x["field"] == "Budget" for x in missing) else "See confirmed requirements above.",
        "acceptance_criteria": "To be confirmed" if any(x["field"] == "Acceptance criteria" for x in missing) else "See confirmed requirements above.",
        "open_decisions": [x["field"] for x in missing] + [f"Clarify: {x['term']}" for x in vague_hits],
    }
    return {
        "project_name": "Project brief (draft)",
        "summary": {"confirmed": len(confirmed), "unclear": len(unclear), "constraints": len(constraints_found), "missing": len(missing), "vague_terms": len(vague_hits)},
        "findings": findings,
        "vague_terms": vague_hits,
        "missing_fields": missing,
        "brief": brief,
        "checklist": [
            {"text": f["text"], "done": False, "source": f["evidence"]} for f in confirmed + constraints_found
        ] + [{"text": f"Confirm {m['field']}", "done": False, "source": "To be confirmed"} for m in missing],
        "questions": [{"priority": "High" if i < 4 else "Medium", "text": q} for i, q in enumerate(questions)],
        "notice": "Rule-based first-pass analysis. Review every finding and edit the brief before sharing; absence of a detected phrase does not prove a requirement is absent.",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def public_endpoint(url: str) -> bool:
    """Reject local/private/reserved destinations before optional model calls."""
    p = urlparse(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None, 443): return False
    host = p.hostname.lower().rstrip(".")
    if host not in TRUSTED_PROVIDER_HOSTS: return False
    try:
        addresses = {x[4][0] for x in getaddrinfo(host, 443, type=1)}
        return bool(addresses) and all(ip_address(a).is_global for a in addresses)
    except Exception: return False


def rate_allowed(ip: str) -> bool:
    now = time.monotonic()
    with RATE_LOCK:
        q = RATE[ip]
        while q and now - q[0] > RATE_WINDOW: q.popleft()
        if len(q) >= RATE_LIMIT: return False
        q.append(now)
        if len(RATE) > 256:
            for k in list(RATE)[:64]:
                if not RATE[k] or now - RATE[k][-1] > RATE_WINDOW: RATE.pop(k, None)
        return True


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        self._worker_slots = BoundedSemaphore(MAX_CONCURRENT)
        super().__init__(*args, **kwargs)

    def get_request(self):
        request, address = super().get_request()
        request.settimeout(20)
        return request, address

    def process_request(self, request, client_address):
        if not self._worker_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._worker_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "PromptBridge/2.0"
    sys_version = ""

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def local_request_allowed(self) -> bool:
        """Allow local development hosts and the configured Render public host."""
        host_header = self.headers.get("Host", "").strip().lower()
        if not host_header:
            return False

        port = int(os.environ.get("PORT", os.environ.get("BRIEFREADY_PORT", "8765")))
        local_hosts = {
            "localhost", "127.0.0.1", "localhost:8765", "127.0.0.1:8765",
            f"localhost:{port}", f"127.0.0.1:{port}",
        }

        allowed_hosts = set(local_hosts)
        render_hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip().lower()
        if render_hostname:
            allowed_hosts.add(render_hostname)

        # Optional comma-separated list for custom domains, e.g. example.com,www.example.com
        extra_hosts = os.environ.get("ALLOWED_HOSTS", "")
        for item in extra_hosts.split(","):
            item = item.strip().lower()
            if item:
                allowed_hosts.add(item)

        if host_header not in allowed_hosts:
            return False

        origin = self.headers.get("Origin")
        if origin:
            parsed = urlparse(origin)
            origin_host = (parsed.netloc or "").lower()
            is_local = host_header in local_hosts
            expected_scheme = "http" if is_local else "https"
            if parsed.scheme != expected_scheme or origin_host != host_header:
                return False

        return True

    def send_json(self, status: int, body: dict):
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try: self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError): pass

    def read_body(self, limit: int) -> bytes:
        if self.headers.get("Transfer-Encoding"):
            raise ValueError("Chunked request bodies are not supported by this local server.")
        try: length = int(self.headers.get("Content-Length", "0"))
        except ValueError: raise ValueError("Invalid Content-Length header.")
        if length < 1: raise ValueError("Request body is empty.")
        if length > limit: raise OverflowError("Request exceeds the allowed size limit.")
        data = self.rfile.read(length)
        if len(data) != length: raise ValueError("Incomplete request body.")
        return data

    def do_HEAD(self):
        if not self.local_request_allowed(): return self.send_json(403, {"error": "Localhost access only."})
        path = urlparse(self.path).path
        if path == "/api/health":
            raw = json.dumps({"status": "ok", "app": "PromptBridge"}).encode("utf-8")
            self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); return
        if path == "/": path = "/index.html"
        candidate = (STATIC / unquote(path.lstrip("/"))).resolve()
        if STATIC not in candidate.parents or not candidate.is_file():
            return self.send_json(404, {"error": "Not found"})
        raw = candidate.read_bytes(); mime = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if mime.startswith("text/") or mime == "application/javascript": mime += "; charset=utf-8"
        self.send_response(200); self.send_header("Content-Type", mime); self.send_header("Content-Length", str(len(raw))); self.end_headers()

    def do_GET(self):
        if not self.local_request_allowed(): return self.send_json(403, {"error": "Localhost access only."})
        path = urlparse(self.path).path
        if path == "/api/health": return self.send_json(200, {"status": "ok", "app": "PromptBridge", "analysis": "deterministic-local", "max_source_chars": MAX_SOURCE_CHARS})
        if path == "/": path = "/index.html"
        candidate = (STATIC / unquote(path.lstrip("/"))).resolve()
        if STATIC not in candidate.parents or not candidate.is_file():
            return self.send_json(404, {"error": "Not found"})
        try: raw = candidate.read_bytes()
        except OSError: return self.send_json(404, {"error": "Not found"})
        mime = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript",): mime += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try: self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError): pass

    def do_POST(self):
        if not self.local_request_allowed(): return self.send_json(403, {"error": "Localhost access only."})
        if not rate_allowed(self.client_address[0]): return self.send_json(429, {"error": "Too many requests. Wait a minute and try again."})
        endpoint = urlparse(self.path).path
        if endpoint == "/api/analyze": return self.analyze()
        if endpoint == "/api/extract": return self.extract()
        if endpoint == "/api/generate": return self.generate()
        return self.send_json(404, {"error": "Not found"})

    def analyze(self):
        try:
            data = json.loads(self.read_body(MAX_BODY).decode("utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("text"), str): return self.send_json(400, {"error": "Send a JSON object with a text field."})
            source = data["text"].replace("\x00", "").strip()
            if len(source) > MAX_SOURCE_CHARS: return self.send_json(413, {"error": "Project request exceeds 180,000 characters."})
            return self.send_json(200, analyze_request(source))
        except OverflowError as exc: return self.send_json(413, {"error": str(exc)})
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc: return self.send_json(400, {"error": str(exc) or "Invalid analysis request."})

    def extract(self):
        try:
            data = self.read_body(MAX_UPLOAD)
            filename = unquote(self.headers.get("X-File-Name", "upload.txt"))
            filename = os.path.basename(filename.replace("\\", "/"))[:180]
            text = re.sub(r"\x00", "", extract_document(filename, data)).strip()
            if not text: return self.send_json(422, {"error": "No selectable text found. Scanned PDFs need OCR before upload."})
            clipped = len(text) > MAX_SOURCE_CHARS
            text = text[:MAX_SOURCE_CHARS]
            return self.send_json(200, {"text": text, "filename": filename, "characters": len(text), "truncated": clipped})
        except OverflowError as exc: return self.send_json(413, {"error": str(exc)})
        except ValueError as exc: return self.send_json(400, {"error": str(exc)})
        except Exception: return self.send_json(400, {"error": "Could not safely read this file. Check that it is a valid supported document."})

    def generate(self):
        # Optional provider compatibility retained, with SSRF and redirect protections.
        try:
            data = json.loads(self.read_body(250_000).decode("utf-8"))
            if not isinstance(data, dict): return self.send_json(400, {"error": "Expected a JSON object."})
            key, model, prompt = (str(data.get(k, "")).strip() for k in ("api_key", "model", "prompt"))
            base = str(data.get("base_url", "https://api.openai.com/v1/chat/completions")).strip()
            if not key or not model or not prompt: return self.send_json(400, {"error": "API key, model, and prompt are required."})
            if len(key) > 500 or len(model) > 160 or len(prompt) > 200_000: return self.send_json(413, {"error": "A generation field exceeds its size limit."})
            if not public_endpoint(base): return self.send_json(400, {"error": "Endpoint must be a public HTTPS host on port 443. Local and private network destinations are blocked."})
            from urllib.request import Request, build_opener, HTTPRedirectHandler
            class NoRedirect(HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl): return None
            payload = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.3}).encode()
            req = Request(base, data=payload, headers={"Content-Type": "application/json", "Authorization": "Bearer " + key}, method="POST")
            opener = build_opener(NoRedirect)
            with opener.open(req, timeout=45) as response: raw = response.read(2_000_001)
            if len(raw) > 2_000_000: return self.send_json(502, {"error": "Provider response exceeded 2 MB."})
            result = json.loads(raw.decode("utf-8"))
            content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
            if not isinstance(content, str) or not content.strip(): return self.send_json(502, {"error": "Provider returned no text."})
            return self.send_json(200, {"text": content.strip()})
        except OverflowError as exc: return self.send_json(413, {"error": str(exc)})
        except Exception: return self.send_json(502, {"error": "Model request failed. Check provider settings and connectivity."})

    def log_message(self, fmt, *args):
        # Avoid logging request bodies, query strings, credentials, or source text.
        path = urlparse(self.path).path
        print(f"[BriefReady] {self.client_address[0]} {self.command} {path} - {args[1] if len(args)>1 else ''}")


def main():
    # Render provides PORT automatically. Keep BRIEFREADY_PORT as a local fallback.
    port = int(os.environ.get("PORT", os.environ.get("BRIEFREADY_PORT", "8765")))
    host = "0.0.0.0"  # Required so Render's reverse proxy can reach this service.
    server = Server((host, port), Handler)
    print(f"PromptBridge server listening on {host}:{port}")
    print("Document uploads are processed in memory; press Ctrl+C to stop locally.")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nShutting down PromptBridge...")
    finally:
        server.server_close()

if __name__ == "__main__": main()
