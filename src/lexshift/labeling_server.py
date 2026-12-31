"""What the local labeling pages share: a guarded server, the clock, and the look.

Pages answer only on this computer. What a panel shows is always what was saved: a change
is written to disk first, and the panel is then drawn again from the saved answers.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lexshift.sec_labeling_inputs import Clause

IDLE_SECONDS = 120
_MAX_BODY = 100_000
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f]")

_STYLE = """
:root{color-scheme:light dark}*{box-sizing:border-box}
body{font:15px/1.45 system-ui,sans-serif;margin:0;height:100vh;display:grid;
grid-template:auto 1fr/minmax(0,1.25fr) minmax(400px,1fr)}
body.plain{display:block;padding:40px}
header{grid-column:1/3;border-bottom:1px solid #8886;padding:8px 16px;display:flex;
flex-wrap:wrap;gap:6px 14px;align-items:center}
header nav{display:flex;flex-wrap:wrap;gap:4px}
nav a{padding:1px 6px;border:1px solid #8886;border-radius:4px;text-decoration:none}
nav a[aria-current]{outline:2px solid Highlight}
#error{grid-column:1/3;background:#b00020;color:#fff;padding:8px 12px;border-radius:4px}
#contract,#side{overflow:auto;padding:12px 20px 80px}
#contract{font:17px/1.6 Georgia,serif;font-variant-numeric:lining-nums;overflow-wrap:anywhere}
#contract p{max-width:78ch;margin:0 auto 12px;white-space:pre-wrap}
#side{border-left:1px solid #8886}#panel{user-select:none}
section{border:1px solid #8886;border-radius:8px;padding:10px 14px;margin:0 0 14px}
h1{font-size:18px;margin:0}h2{font-size:16px;margin:0 0 6px}p,ul,ol{margin:4px 0}
.question{font-weight:600}.row{display:flex;flex-wrap:wrap;gap:6px 18px;margin:8px 0}
.unsure{margin-left:auto}.choices label{display:block}
.rules{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:4px 16px;
font-size:13.5px;border-top:1px solid #8884;margin-top:8px;padding-top:6px}
ul,ol{padding-left:18px}.item{padding-left:14px}
td{border:1px solid #8886;padding:4px 8px;vertical-align:top}table{border-collapse:collapse}
button{font:inherit;padding:4px 10px;cursor:pointer}label{cursor:pointer}
q{overflow-wrap:anywhere}[hidden]{display:none!important}
"""

COMMON_SCRIPT = """
const panel=document.getElementById('panel');
const error=document.getElementById('error'),clock=document.getElementById('clock');
const idle=Number(document.body.dataset.idle)*1000;
let saved=Number(document.body.dataset.seconds),finished=document.body.dataset.finished==='1';
let waiting=0,last=performance.now(),touched=last,queue=Promise.resolve();
// Some browsers report no focus on a page just opened, so wait for focus to be lost.
let behind=false;
function show(message){error.textContent=message;error.hidden=!message}
// Bring the time up to this moment, and say whether it is being counted.
function tick(){
  const now=performance.now(),gone=Math.min(2,(now-last)/1000);last=now;
  const active=!finished&&!document.hidden&&!behind&&now-touched<idle;
  if(active)waiting+=gone;
  return active;
}
function take(){const s=Math.min(60,Math.round(waiting*10)/10);waiting=Math.max(0,waiting-s);
return s}
function send(body,after){
  const change=body.action!=='reading';
  tick();
  if(change)panel.inert=true;
  queue=queue.then(async()=>{
    const seconds=take(),focus=document.activeElement&&document.activeElement.id;
    try{
      const reply=await fetch(location.pathname,{method:'POST',
        body:JSON.stringify({...body,seconds})});
      const text=await reply.text();
      if(!reply.ok)throw new Error(text);
      const data=JSON.parse(text);saved=data.seconds;finished=data.finished;show('');
      if(change){panel.innerHTML=data.panel;const old=focus&&document.getElementById(focus);
        if(old)old.focus({preventScroll:true})}
      if(after)after();
    }catch(problem){
      waiting+=seconds;
      if(change)panel.innerHTML=lastPanel;
      show('NOT SAVED. '+(problem instanceof TypeError?
        'The labeling program is not running. Start it again, then reload this page.':
        problem.message));
    }
    if(change){lastPanel=panel.innerHTML;panel.inert=false}
  });
}
let lastPanel=panel.innerHTML;
for(const name of ['mousemove','mousedown','keydown','wheel','touchmove'])
  addEventListener(name,()=>{touched=performance.now()},{passive:true,capture:true});
addEventListener('blur',()=>{tick();behind=true});
for(const name of ['focus','keydown','mousedown'])
  addEventListener(name,()=>{if(behind){tick();behind=false}},{capture:true});
function away(){
  if(!document.hidden)tick();
  if(finished||waiting<0.1)return;
  const seconds=take();
  if(navigator.sendBeacon(location.pathname,JSON.stringify({action:'reading',seconds})))
    saved+=seconds;
  else waiting+=seconds;
}
setInterval(()=>{
  const active=tick();
  if(waiting>=15&&!finished)send({action:'reading'});
  const total=Math.floor(saved+waiting);
  const part=String(total%60).padStart(2,'0');
  clock.textContent=`${clock.dataset.label} ${Math.floor(total/60)}:${part}`+
    (finished?' (finished)':active?'':' (paused)');
},1000);
addEventListener('pagehide',away);
document.addEventListener('visibilitychange',()=>{if(document.hidden)away()});
"""


def plain(text: str) -> str:
    """Escape private text, one shown character for each original one."""
    return escape(_CONTROL.sub("\ufffd", text))


def inline(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(text))
    return re.sub(r"\*(.+?)\*", r"<em>\1</em>", text)


def markdown(text: str) -> str:
    """Show the few kinds of formatting the guide uses."""
    parts = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip().splitlines()
        items = [re.fullmatch(r"(?:-|(\d+)\.) (.+)", line) for line in lines]
        if lines and lines[0].startswith("|"):
            rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
            parts.append("<table>" + "".join(
                "<tr>" + "".join(f"<td>{inline(cell)}</td>" for cell in row) + "</tr>"
                for row in rows if not all(re.fullmatch(r":?-+:?", cell) for cell in row)
            ) + "</table>")
            continue
        for line, item in zip(lines, items, strict=True):
            parts.append(f"<p>{inline(line)}</p>" if item is None else (
                f"<p class=item>{item[1] + '.' if item[1] else '&bull;'} {inline(item[2])}</p>"
            ))
    return "".join(parts)


def choice(
    group: str, value: str, label: str, checked: bool, off: str, kind: str = "radio"
) -> str:
    mark = " checked" if checked else ""
    return (
        f'<label><input type="{kind}" id="{escape(group)}-{escape(value)}" '
        f'name="{escape(group)}" value="{escape(value)}"{mark}{off}> {escape(label)}</label>'
    )


def clause_rules(clause: Clause) -> str:
    """Show the guide's short rules for one clause."""
    def rules(title: str, values: tuple[str, ...]) -> str:
        rows = "".join(f"<li>{inline(value)}</li>" for value in values)
        return f"<div><b>{title}</b><ul>{rows}</ul></div>"

    return (
        f"<div class=rules>{rules('Present', clause.present)}"
        f"{rules('Absent', clause.absent)}</div>{markdown(clause.note)}"
    )


def clock_attributes(seconds: float, finished: bool = False) -> str:
    """Give the shared script its starting values, as attributes of the body."""
    return (
        f'data-idle="{IDLE_SECONDS}" data-seconds="{seconds}" data-finished="{int(finished)}"'
    )


def document(title: str, attributes: str, body: str, script: str = "") -> str:
    return (
        '<!DOCTYPE html><html lang="en" translate="no"><meta charset="utf-8">'
        f"<title>{escape(title)}</title><style>{_STYLE}</style><body {attributes}>{body}"
        f"<script>{script}</script></body></html>"
    )


def typed(body: dict, key: str, kind: type, default: object = None) -> object:
    value = body.get(key, default)
    if value is not default and type(value) is not kind:
        raise ValueError(f"Unexpected value for {key}.")
    return value


@dataclass(frozen=True)
class Reply:
    status: int
    body: str = ""
    kind: str = "text/html"
    location: str | None = None


class LocalServer(ThreadingHTTPServer):
    """Serve one labeling page. Each handler returns ``None`` for an unknown address."""

    # On Windows, reuse would let two labeling pages share one port unnoticed.
    allow_reuse_address = False

    def __init__(
        self, port: int, get: Callable[[str], Reply | None],
        post: Callable[[str, object], dict | None],
    ) -> None:
        self.get, self.post = get, post
        super().__init__(("127.0.0.1", port), _Handler)

    def run(self) -> None:
        """Serve until Ctrl+C."""
        try:
            self.serve_forever()
        except KeyboardInterrupt:
            print("Stopped. Every answer is saved.")
        finally:
            self.server_close()


class _Handler(BaseHTTPRequestHandler):
    server: LocalServer

    def _reply(self, reply: Reply) -> None:
        data = reply.body.encode("utf-8")
        self.send_response(reply.status)
        if reply.location is not None:
            self.send_header("Location", reply.location)
        self.send_header("Content-Type", f"{reply.kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self, status: int, message: str) -> None:
        self._reply(Reply(status, message, "text/plain"))

    def _is_local(self) -> bool:
        # Refuse other sites that reach this server through the browser.
        local = f"127.0.0.1:{self.server.server_address[1]}"
        if self.command == "POST" and self.headers.get("Origin") != f"http://{local}":
            return False
        return self.headers.get("Host") == local

    def do_GET(self) -> None:
        if not self._is_local():
            return self._refuse(403, "Not allowed.")
        try:
            reply = self.server.get(self.path)
        except (OSError, ValueError) as error:
            return self._refuse(500, str(error))
        return self._refuse(404, "Not found.") if reply is None else self._reply(reply)

    def do_POST(self) -> None:
        length = self.headers.get("Content-Length") or ""
        if not length.isdecimal() or int(length) > _MAX_BODY:
            self.close_connection = True
            return self._refuse(413, "The request is too large.")
        raw = self.rfile.read(int(length))
        if not self._is_local():
            return self._refuse(403, "Not allowed.")
        try:
            result = self.server.post(self.path, json.loads(raw))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._refuse(400, "Unreadable request.")
        except ValueError as error:
            return self._refuse(400, str(error))
        except OSError:
            return self._refuse(500, "The label file could not be written.")
        if result is None:
            return self._refuse(404, "Not found.")
        return self._reply(Reply(200, json.dumps(result), "application/json"))

    def log_message(self, format: str, *args: object) -> None:
        return None
