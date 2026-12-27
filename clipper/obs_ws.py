"""Minimal obs-websocket v5 client (requests + events) over websocket-client."""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
import uuid

from .util import log

try:
    import websocket  # websocket-client
except Exception:  # pragma: no cover
    websocket = None


class ObsError(RuntimeError):
    pass


class ObsNotConnected(ObsError):
    pass


class EventWaiter:
    """A one-shot event subscription (see ObsClient.wait_event_async)."""

    def __init__(self, client: "ObsClient", types: set[str], pred=None):
        self.client = client
        self.types = types
        self.pred = pred
        self.done = threading.Event()
        self.result = None
        self.error = None

    def wait(self, timeout: float = 30.0):
        if not self.done.wait(timeout):
            return None
        return self.result

    def cancel(self):
        with self.client._lock:
            try:
                self.client._waiters.remove(self)
            except ValueError:
                pass


def _auth_string(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode("utf-8")).digest()).decode("ascii")
    return base64.b64encode(hashlib.sha256((secret + challenge).encode("utf-8")).digest()).decode("ascii")


class ObsClient:
    """Thread-safe obs-websocket v5 client.

    on_event(event_type: str, event_data: dict) is called from the reader thread.
    on_disconnect() is called once when the connection drops.
    """

    def __init__(self, host="127.0.0.1", port=4455, password="", on_event=None, on_disconnect=None):
        self.host = host
        self.port = int(port)
        self.password = password or ""
        self.on_event = on_event
        self.on_disconnect = on_disconnect
        self._ws = None
        self._thread: threading.Thread | None = None
        self._connected = False
        self._identified = False
        self._pending: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._waiters: list[dict] = []
        self._stop = threading.Event()
        self._last_error = ""

    # -- lifecycle ----------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self._connected and self._identified

    @property
    def last_error(self) -> str:
        return self._last_error

    def connect(self, timeout: float = 6.0) -> None:
        if websocket is None:
            raise ObsError("python package 'websocket-client' is not installed (pip install websocket-client)")
        self._stop.clear()
        self._identified = False
        self._connected = False
        try:
            ws = websocket.WebSocket()
            ws.connect(f"ws://{self.host}:{self.port}", timeout=timeout)
            hello = json.loads(ws.recv())
            if hello.get("op") != 0:
                raise ObsError(f"unexpected first message from OBS: {hello}")
            d = hello.get("d") or {}
            auth = None
            ident = d.get("authentication")
            if ident:
                if not self.password:
                    raise ObsError("OBS WebSocket requires a password but none was configured")
                auth = _auth_string(self.password, ident.get("salt", ""), ident.get("challenge", ""))
            identify = {"rpcVersion": 1, "eventSubscriptions": 2047}
            if auth:
                identify["authentication"] = auth
            ws.send(json.dumps({"op": 1, "d": identify}))
            # wait for Identified (op 2)
            deadline = time.time() + timeout
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise ObsError("timed out waiting for OBS Identified")
                ws.settimeout(remaining)
                msg = json.loads(ws.recv())
                if msg.get("op") == 2:
                    break
                if msg.get("op") == 7:
                    raise ObsError(f"OBS Identify failed: {msg.get('d')}")
            ws.settimeout(None)
            self._ws = ws
            self._connected = True
            self._identified = True
            self._thread = threading.Thread(target=self._reader, name="obs-ws-reader", daemon=True)
            self._thread.start()
            log.info("Connected to OBS WebSocket at %s:%s", self.host, self.port)
        except Exception as e:
            self._last_error = str(e)
            try:
                self._ws and self._ws.close()
            except Exception:
                pass
            self._ws = None
            self._connected = False
            self._identified = False
            raise ObsError(str(e)) from e

    def close(self) -> None:
        self._stop.set()
        ws = self._ws
        self._identified = False
        self._connected = False
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        self._ws = None
        self._fail_pending("connection closed")

    def ensure_threads(self):
        return self._thread

    # -- reader -------------------------------------------------------------
    def _reader(self):
        ws = self._ws
        try:
            while not self._stop.is_set() and ws is not None:
                try:
                    raw = ws.recv()
                except Exception as e:
                    if self._stop.is_set():
                        break
                    raise e
                if not raw:
                    break
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                op = msg.get("op")
                d = msg.get("d") or {}
                if op == 7:  # request response
                    rid = d.get("requestId")
                    with self._lock:
                        waiter = self._pending.get(rid)
                    if waiter is not None:
                        waiter["response"] = d
                        waiter["event"].set()
                elif op == 5:  # event
                    etype = d.get("eventType", "")
                    edata = d.get("eventData") or {}
                    self._dispatch(etype, edata)
        except Exception as e:
            if not self._stop.is_set():
                self._last_error = str(e)
                log.warning("OBS WebSocket reader stopped: %s", e)
        finally:
            was = self._connected
            self._connected = False
            self._identified = False
            self._fail_pending("OBS connection lost")
            if was and not self._stop.is_set() and self.on_disconnect:
                try:
                    self.on_disconnect()
                except Exception:
                    log.exception("on_disconnect")

    def _dispatch(self, etype: str, edata: dict):
        if self.on_event:
            try:
                self.on_event(etype, edata)
            except Exception:
                log.exception("OBS event handler")
        with self._lock:
            waiters = list(self._waiters)
        for w in waiters:
            if w.done.is_set():
                continue
            if etype in w.types and (w.pred is None or w.pred(edata)):
                w.result = (etype, edata)
                w.done.set()

    def _fail_pending(self, reason: str):
        with self._lock:
            pend = list(self._pending.values())
            self._pending.clear()
            waiters = list(self._waiters)
        for w in pend:
            w["error"] = reason
            w["event"].set()
        for w in waiters:
            if not w.done.is_set():
                w.error = reason
                w.done.set()

    # -- requests -----------------------------------------------------------
    def request(self, request_type: str, request_data: dict | None = None, timeout: float = 15.0) -> dict:
        if not self.connected:
            raise ObsNotConnected("OBS is not connected")
        rid = uuid.uuid4().hex
        waiter = {"event": threading.Event(), "response": None, "error": None}
        with self._lock:
            self._pending[rid] = waiter
        payload = {"op": 6, "d": {"requestType": request_type, "requestId": rid,
                                   "requestData": request_data or {}}}
        try:
            with self._send_lock:
                self._ws.send(json.dumps(payload))
            if not waiter["event"].wait(timeout):
                raise ObsError(f"OBS request '{request_type}' timed out")
            if waiter["error"]:
                raise ObsNotConnected(waiter["error"])
            d = waiter["response"] or {}
            status = d.get("requestStatus") or {}
            if not status.get("result", False):
                raise ObsError(f"OBS '{request_type}' failed: [{status.get('code')}] {status.get('comment')}")
            return d.get("responseData") or {}
        finally:
            with self._lock:
                self._pending.pop(rid, None)

    def wait_event_async(self, event_types, predicate=None) -> "EventWaiter":
        """Register a waiter BEFORE sending a request so fast events can't be missed."""
        types = {event_types} if isinstance(event_types, str) else set(event_types)
        w = EventWaiter(self, types, predicate)
        with self._lock:
            self._waiters.append(w)
        return w

    def wait_event(self, event_types, predicate=None, timeout: float = 30.0):
        """Wait for the next matching event. Returns (type, data) or None on timeout/disconnect."""
        w = self.wait_event_async(event_types, predicate)
        try:
            return w.wait(timeout)
        finally:
            w.cancel()

    # -- convenience --------------------------------------------------------
    def get_profile_name(self) -> str:
        return self.request("GetProfileList").get("currentProfileName", "")

    def get_record_status(self) -> dict:
        return self.request("GetRecordStatus")

    def start_record(self) -> None:
        self.request("StartRecord")

    def stop_record(self, timeout: float = 15.0) -> str:
        data = self.request("StopRecord", timeout=timeout)
        return data.get("outputPath") or ""
