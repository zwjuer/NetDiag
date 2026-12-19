import io
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from web import Api, ROOT
import replay

app = FastAPI(title="NetInsight")

class LocalApi(Api):
    def __init__(self, path, headers, body):
        from email.message import Message
        self.path = path
        self.headers = Message()
        for key, value in headers.items():
            self.headers[key] = value
        self.rfile = io.BytesIO(body)

    def send(self, code, data, mime="application/json"):
        self.result = (JSONResponse(data, status_code=code) if mime == "application/json"
                       else Response(data, status_code=code, media_type=mime))
        return self.result

@app.get("/api/replay")
def list_replay():
    return replay.catalog()

@app.get("/api/replay/{case_id}")
def replay_preview(case_id: str):
    case = replay.load().get(case_id)
    if case is None:
        return JSONResponse({"error":"回放案例不存在"}, status_code=404)
    return {key:case[key] for key in ("name","source","topology","observations","original_entry") if key in case}
@app.post("/api/replay/{case_id}")
def diagnose_replay(case_id: str, body: dict):
    try:
        return replay.diagnose_case(case_id, body)
    except KeyError:
        return JSONResponse({"error":"回放案例不存在"}, status_code=404)
    except (ValueError, RuntimeError) as error:
        return JSONResponse({"error":str(error)}, status_code=422)

@app.api_route("/api/{path:path}", methods=["GET","POST"])
async def lab_api(path: str, request: Request):
    body = await request.body()
    if len(body) > 6144:
        return JSONResponse({"error":"请求过长"}, status_code=413)
    handler = LocalApi("/api/"+path, request.headers, body)
    await run_in_threadpool(handler.do_GET if request.method=="GET" else handler.do_POST)
    return handler.result

@app.get("/")
def index():
    return Response((ROOT/"static"/"index.html").read_bytes(), media_type="text/html")

app.mount("/static", StaticFiles(directory=ROOT/"static"), name="static")

